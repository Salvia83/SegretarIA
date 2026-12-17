#!/usr/bin/env python3
"""
SegretarIA - Motore Visione Computazionale, OCR, PDF, Testi Telegram & Retro-Matching (Episodio 10)

Gestisce in locale (su Dell LXC 100 o Mac/Windows desktop) tutti gli input NON audio:
  1. Immagini (.jpg, .png screenshot, Motion Photo *.MP.jpg, locandine, scaffali, etichette vino)
     -> Ridimensionamento anti-OOM (max 1600px), lettura EXIF (Data/Ora + GPS OpenStreetMap) e analisi Ollama Vision JSON Schema
  2. Documenti PDF (.pdf)
     -> Estrazione testo nativa (pdftotext / pypdf / fallback pure-Python) + fallback Vision OCR per PDF scansionati
  3. Note testuali e Link Web da Telegram (TG_TESTO_*.txt, ignorando TG_FOTO_*_nota.txt)
     -> Download testo pagina web e creazione diretta di trascrizione.txt (salta Whisper!)
  4. Fusione Retroattiva Audio + Foto (Retro-Matching)
     -> Abbina automaticamente foto scattate durante una registrazione audio anche se scaricate in giorni diversi!
"""

import os
import re
import sys
import math
import json
import html
import zlib
import time
import base64
import shutil
import argparse
import tempfile
import subprocess
import urllib.parse
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

try:
    from PIL import Image, ImageOps, ExifTags
    HAS_PIL = True
except ImportError:
    Image = None
    ImageOps = None
    ExifTags = None
    HAS_PIL = False

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    HAS_HEIF = True
except ImportError:
    pillow_heif = None
    HAS_HEIF = False

try:
    from pypdf import PdfReader
    HAS_PYPDF = True
except ImportError:
    PdfReader = None
    HAS_PYPDF = False

try:
    import segretaria_glossary as _glossary_mod
except ImportError:
    _glossary_mod = None


IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif")
PDF_EXTENSIONS = (".pdf",)
AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".opus", ".m4a", ".flac", ".aac", ".wma")
TEXT_PREFIX = "TG_TESTO_"

DEFAULT_TZ_NAME = os.environ.get("SEGRETARIA_TIMEZONE", "Europe/Paris")


def normalize_ollama_host(host_str):
    """Normalizza l'host Ollama (gestisce OLLAMA_HOST=0.0.0.0 tipico dei server Proxmox/Linux)."""
    if not host_str:
        return "http://127.0.0.1:11434"
    if "://" not in host_str:
        host_str = "http://" + host_str
    host_str = host_str.replace("://0.0.0.0", "://127.0.0.1")
    parsed = urllib.parse.urlsplit(host_str)
    if not parsed.port:
        host_str = f"{parsed.scheme}://{parsed.hostname}:11434"
    return host_str.rstrip("/")


def parse_keep_alive(value):
    """Converte OLLAMA_KEEP_ALIVE: '0' -> int 0 (scarica subito modello/cache dalla RAM)."""
    s = str(value).strip()
    if s == "0":
        return 0
    return s or 0


DEFAULT_OLLAMA_HOST = normalize_ollama_host(os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"))
DEFAULT_VISION_MODEL = os.environ.get("OLLAMA_VISION_MODEL", "qwen3.5:9b")
DEFAULT_KEEP_ALIVE = os.environ.get("OLLAMA_KEEP_ALIVE", "0")
DEFAULT_TIMEOUT = int(os.environ.get("OLLAMA_VISION_TIMEOUT", "1800"))

INPUT_DIR = Path(os.environ.get("SEGRETARIA_INPUT_DIR", "/root/SegretarIA/1_Input"))
ARCHIVE_DIR = Path(os.environ.get("SEGRETARIA_ARCHIVE_DIR", "/root/SegretarIA/2_Archivio"))

VISION_MODEL_PREFERENCE = [
    "qwen3.5:9b",
    "qwen2.5vl:7b",
    "qwen2.5vl",
    "gemma4:12b",
    "llama3.2-vision",
]

VISION_SCHEMA = {
    "type": "object",
    "properties": {
        "image_category": {
            "type": "string",
            "enum": [
                "LOCANDINA_EVENTO",
                "APPUNTI_DOCUMENTO",
                "PRODOTTO_SCAFFALE",
                "ETICHETTA_VINO",
                "SCREENSHOT_INFO",
                "CREDENZIALI_WIFI",
                "ALTRO",
            ],
        },
        "title": {"type": "string"},
        "description": {"type": "string"},
        "ocr_text": {"type": "string"},
        "price_entry": {
            "type": "object",
            "properties": {
                "product_name": {"type": "string"},
                "brand": {"type": "string"},
                "price_eur": {"type": "string"},
                "unit_price": {"type": "string"},
                "quantity_size": {"type": "string"},
                "store_name": {"type": "string"},
                "city": {"type": "string"},
                "notes": {"type": "string"},
            },
        },
        "wine_entry": {
            "type": "object",
            "properties": {
                "wine_name": {"type": "string"},
                "producer": {"type": "string"},
                "vintage": {"type": "string"},
                "appellation": {"type": "string"},
                "grape_variety": {"type": "string"},
                "region_country": {"type": "string"},
                "wine_type": {
                    "type": "string",
                    "enum": ["rosso", "bianco", "rosato", "bollicine", "dolce", "altro", ""],
                },
                "alcohol_pct": {"type": "string"},
                "price_eur": {"type": "string"},
                "notes": {"type": "string"},
            },
        },
    },
    "required": ["image_category", "title", "description", "ocr_text"],
}

VISION_SYSTEM_PROMPT = """Sei il modulo di Visione Computazionale e OCR di SegretarIA.
Analizza l'immagine con la massima precisione e compila ESCLUSIVAMENTE un oggetto JSON conforme allo schema richiesto.

REGOLE:
1. 'ocr_text': trascrivi fedelmente tutto il testo leggibile riga per riga (prezzi, date, orari, indirizzi, nomi aziende, cifre, etichette). Non inventare parole non visibili.
   IMPORTANTE SUGLI APPUNTI A MANO: trascrivi SEMPRE sia il testo stampato sia eventuali cifre, voti, spunte o note scritte a penna/matita accanto alle voci (es. 'ARIANA — 21,90 € [scritto a mano: 4]').
2. 'image_category':
   - LOCANDINA_EVENTO: manifesti, volantini, inviti con date/luoghi/eventi.
   - APPUNTI_DOCUMENTO: fogli scritti a mano, lavagne, preventivi, fatture, contratti, listini/ricevute.
   - PRODOTTO_SCAFFALE: foto al supermercato/negozio con cartellino prezzo esposto; compila 'price_entry' con product_name, brand, price_eur (cifra numerica esatta es. '17,95'), unit_price, quantity_size, store_name/city se presenti.
   - ETICHETTA_VINO: SOLO bottiglia o etichetta di vino, spumante o birra artigianale; compila 'wine_entry' con wine_name, producer, vintage (SOLO annata di vendemmia es. '2019' o '2024', MAI anno di fondazione della cantina come '1184' o '1850'), appellation, grape_variety, region_country, wine_type, alcohol_pct, price_eur.
   - SCREENSHOT_INFO: schermate di app, chat, mappe, preventivi digitali o siti web.
   - CREDENZIALI_WIFI: etichette router, password Wi-Fi, PIN, QR/codici accesso.
   - ALTRO: qualsiasi altra immagine utile da archiviare.
3. REGOLE STRETTE PER 'price_entry' E 'wine_entry':
   - MAI scrivere segnaposto come 'N/A', 'non specificato', 'non presente', 'non visibile': lascia stringa vuota "" o ometti l'oggetto.
   - Compila 'price_entry' SOLO per un singolo prodotto o ricevuta/voce concreta con un prezzo numerico reale (scrivendo sempre il numero esatto in 'price_eur'); MAI per fasce di prezzo generiche di ristoranti su Google Maps (es. '20-50 €') o listini multi-prodotto.
   - Compila 'wine_entry' SOLO se 'image_category' è 'ETICHETTA_VINO' (MAI per bibite analcoliche come ginger ale/tè, locandine di cocktail/spritz, listini multi-bottiglia o screenshot tecnologici)."""


def sanitize_stem(name):
    """Normalizza un nome file in uno slug sicuro per cartelle d'archivio."""
    clean = re.sub(r"[^\w\-.]+", "_", str(name).strip())
    clean = re.sub(r"_+", "_", clean).strip("._")
    return clean[:80] or "documento"


def is_ignored_input_file(path_obj):
    """Restituisce True per file nascosti, temporanei Syncthing o didascalie TG_FOTO_*_nota.txt."""
    name = path_obj.name
    if name.startswith(".") or ".syncthing" in name or name.endswith(".tmp"):
        return True
    if name.startswith("TG_FOTO_") and name.endswith("_nota.txt"):
        return True
    return False


def classify_input_file(path_obj):
    """Classifica un file in 'image', 'pdf', 'text' o None se non gestito da questo modulo."""
    if not path_obj.is_file() or is_ignored_input_file(path_obj):
        return None
    low = path_obj.name.lower()
    suf = path_obj.suffix.lower()
    if suf in IMAGE_EXTENSIONS:
        return "image"
    if suf in PDF_EXTENSIONS:
        return "pdf"
    if path_obj.name.startswith(TEXT_PREFIX) and low.endswith(".txt"):
        return "text"
    return None


def _local_tz():
    try:
        return ZoneInfo(DEFAULT_TZ_NAME)
    except Exception:
        return timezone.utc


def parse_datetime_from_filename(filename):
    """Estrae data/ora dal nome file (PXL UTC, Screenshot macOS/Android, TG_*, R*, date generiche)."""
    name = Path(filename).name

    # Pixel Motion Photo / Photo: PXL_20261113_160646606.MP.jpg (timestamp UTC -> locale)
    m = re.search(r"PXL_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})", name)
    if m:
        dt_utc = datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)),
            int(m.group(4)), int(m.group(5)), int(m.group(6)),
            tzinfo=timezone.utc,
        )
        return dt_utc.astimezone(_local_tz()).replace(tzinfo=None), "filename_pxl_utc"

    # Prefissi con ora locale gia' nel nome
    for pat, src in [
        (r"(?:IMG|VID|TG_FOTO|TG_DOC|TG_TESTO|TG_VOCALE|TG_AUDIO|R)_?(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})", "filename_ts"),
        (r"Screenshot[_ ](\d{4})-(\d{2})-(\d{2}) alle (\d{2})\.(\d{2})\.(\d{2})", "filename_macos_screenshot"),
        (r"Screenshot_(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})", "filename_android_screenshot"),
    ]:
        m = re.search(pat, name)
        if m:
            try:
                return datetime(*[int(g) for g in m.groups()]), src
            except ValueError:
                pass

    # Solo data YYYY-MM-DD o DD_MM_YYYY
    m_iso = re.search(r"(\d{4})[-_](\d{2})[-_](\d{2})", name)
    if m_iso:
        try:
            return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)), 12, 0, 0), "filename_date_iso"
        except ValueError:
            pass

    m_it = re.search(r"(\d{2})[-_](\d{2})[-_](\d{4})", name)
    if m_it:
        try:
            return datetime(int(m_it.group(3)), int(m_it.group(2)), int(m_it.group(1)), 12, 0, 0), "filename_date_it"
        except ValueError:
            pass

    return None, None


def _exif_ratio_to_float(val):
    if isinstance(val, (tuple, list)) and len(val) == 2:
        num, den = val
        return float(num) / float(den) if den else 0.0
    return float(val)


def _dms_to_deg(dms, ref):
    d = _exif_ratio_to_float(dms[0])
    m = _exif_ratio_to_float(dms[1])
    s = _exif_ratio_to_float(dms[2])
    deg = d + (m / 60.0) + (s / 3600.0)
    if str(ref).upper() in ("S", "W"):
        deg = -deg
    return round(deg, 6)


def extract_exif_metadata(image_path):
    """Legge data reale EXIF (DateTimeOriginal) e coordinate GPS se presenti."""
    exif_dt = None
    gps = None
    if not HAS_PIL:
        return exif_dt, gps

    try:
        with Image.open(image_path) as img:
            exif = img.getexif()
            if not exif:
                return exif_dt, gps

            # DateTimeOriginal (36867), DateTimeDigitized (36868), DateTime (306)
            sub_ifd = None
            try:
                sub_ifd = exif.get_ifd(0x8769)
            except Exception:
                sub_ifd = None

            for raw_val in (
                (sub_ifd or {}).get(36867),
                (sub_ifd or {}).get(36868),
                exif.get(36867),
                exif.get(36868),
                exif.get(306),
            ):
                if raw_val:
                    s = str(raw_val).strip().split("\x00")[0]
                    try:
                        exif_dt = datetime.strptime(s, "%Y:%m:%d %H:%M:%S")
                        break
                    except ValueError:
                        pass

            # GPSInfo IFD (0x8825 = 34853)
            gps_ifd = None
            try:
                gps_ifd = exif.get_ifd(0x8825)
            except Exception:
                gps_ifd = exif.get(34853)

            if isinstance(gps_ifd, dict) and 2 in gps_ifd and 4 in gps_ifd:
                lat_ref = gps_ifd.get(1, "N")
                lon_ref = gps_ifd.get(3, "E")
                lat = _dms_to_deg(gps_ifd[2], lat_ref)
                lon = _dms_to_deg(gps_ifd[4], lon_ref)
                if math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180 and (lat != 0 or lon != 0):
                    gps = {"lat": lat, "lon": lon}
    except Exception:
        pass

    return exif_dt, gps


def extract_capture_datetime(file_path, exif_dt=None):
    """Restituisce (datetime, source_label) con fallback EXIF -> nome file -> mtime."""
    if exif_dt is not None:
        return exif_dt, "exif"
    fn_dt, fn_src = parse_datetime_from_filename(file_path.name)
    if fn_dt is not None:
        return fn_dt, fn_src
    try:
        ts = Path(file_path).stat().st_mtime
        return datetime.fromtimestamp(ts), "mtime"
    except OSError:
        return datetime.now(), "now"


def reverse_geocode_gps(lat, lon, cache_path=None):
    """Converte coordinate GPS EXIF in negozio/via/citta' via OpenStreetMap Nominatim (best-effort)."""
    key = f"{round(float(lat), 4)},{round(float(lon), 4)}"
    cache = {}
    if cache_path and Path(cache_path).exists():
        try:
            cache = json.loads(Path(cache_path).read_text(encoding="utf-8"))
        except Exception:
            cache = {}
    if key in cache:
        return cache[key]

    url = (
        f"https://nominatim.openstreetmap.org/reverse?format=jsonv2"
        f"&lat={urllib.parse.quote(str(lat))}&lon={urllib.parse.quote(str(lon))}"
        f"&zoom=18&addressdetails=1&accept-language=it"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "SegretarIA-Local/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        addr = raw.get("address") or {}
        place = (
            raw.get("name")
            or addr.get("shop")
            or addr.get("supermarket")
            or addr.get("amenity")
            or addr.get("building")
            or ""
        )
        city = (
            addr.get("city")
            or addr.get("town")
            or addr.get("village")
            or addr.get("municipality")
            or ""
        )
        res = {
            "place": str(place).strip(),
            "road": str(addr.get("road", "")).strip(),
            "city": str(city).strip(),
            "country": str(addr.get("country", "")).strip(),
            "display_name": str(raw.get("display_name", "")).strip(),
        }
        if cache_path:
            Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
            cache[key] = res
            Path(cache_path).write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        return res
    except Exception:
        return None


def prepare_image_base64(image_path, max_side=1600, quality=85):
    """Applica exif_transpose, ridimensiona proporzionalmente (max 1600px) e codifica JPEG base64."""
    image_path = Path(image_path)
    if image_path.suffix.lower() in (".heic", ".heif") and not HAS_HEIF:
        raise RuntimeError(
            f"Immagine HEIC/HEIF ({image_path.name}) rilevata ma `pillow-heif` non e' installato. "
            "Installa con: pip install pillow-heif"
        )
    if not HAS_PIL:
        raw = image_path.read_bytes()
        return base64.b64encode(raw).decode("ascii")

    with Image.open(image_path) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        elif img.mode == "L":
            img = img.convert("RGB")
        w, h = img.size
        if max(w, h) > max_side:
            scale = max_side / float(max(w, h))
            new_size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
            img = img.resize(new_size, Image.Resampling.LANCZOS)
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def check_ollama_vision_models(host=DEFAULT_OLLAMA_HOST):
    """Restituisce (ok, lista_modelli) dal server Ollama."""
    try:
        req = urllib.request.Request(f"{host}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return True, [m.get("name") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return False, []


def pick_vision_model(preferred, available_models):
    """Sceglie il miglior modello Vision disponibile su Ollama."""
    if not available_models:
        return preferred
    if preferred in available_models:
        return preferred
    for cand in VISION_MODEL_PREFERENCE:
        if cand in available_models:
            return cand
        for avail in available_models:
            if avail.startswith(cand.split(":")[0]):
                return avail
    for avail in available_models:
        low = avail.lower()
        if any(tok in low for tok in ("vl", "vision", "gemma4", "qwen3.5", "llava", "minicpm")):
            return avail
    return available_models[0]


def _post_ollama_chat(host, payload, timeout):
    req = urllib.request.Request(
        f"{host}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-AI-Client": "SegretarIA"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def call_ollama_vision(
    image_path,
    model=DEFAULT_VISION_MODEL,
    host=DEFAULT_OLLAMA_HOST,
    keep_alive=DEFAULT_KEEP_ALIVE,
    timeout=DEFAULT_TIMEOUT,
    caption_text="",
    geo_info=None,
    page_hint="",
    glossary_block="",
):
    """Esegue OCR e analisi semantica strutturata di una singola immagine via Ollama Vision."""
    b64 = prepare_image_base64(image_path)
    user_parts = ["Analizza questa immagine ed estrai testo OCR e informazioni strutturate."]
    if page_hint:
        user_parts.append(f"Contesto pagina: {page_hint}")
    if caption_text:
        user_parts.append(f"[DIDASCALIA UTENTE TELEGRAM]\n{caption_text.strip()}")
    if geo_info:
        loc_bits = [b for b in (geo_info.get("place"), geo_info.get("road"), geo_info.get("city"), geo_info.get("country")) if b]
        if loc_bits:
            user_parts.append(f"[POSIZIONE GPS EXIF DELLA FOTO]\n{', '.join(loc_bits)}")
    if glossary_block:
        user_parts.append(glossary_block.strip())

    base_payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": VISION_SYSTEM_PROMPT},
            {"role": "user", "content": "\n\n".join(user_parts), "images": [b64]},
        ],
        "format": VISION_SCHEMA,
        "stream": False,
        "keep_alive": parse_keep_alive(keep_alive),
        "think": False,
        "options": {"temperature": 0.1, "num_ctx": 8192},
    }

    try:
        raw = _post_ollama_chat(host, base_payload, timeout)
    except urllib.error.HTTPError as err:
        if err.code == 400:
            # Alcune build Ollama non supportano "think": riprova senza campo think
            retry_payload = dict(base_payload)
            retry_payload.pop("think", None)
            raw = _post_ollama_chat(host, retry_payload, timeout)
        else:
            raise

    content = (raw.get("message") or {}).get("content", "").strip()
    if not content:
        raise ValueError("Ollama Vision ha restituito contenuto vuoto.")
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", content, re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise


def _decode_pdf_literal_bytes(raw_bytes):
    """Decodifica stringhe PDF (...) gestendo escape di base."""
    out = bytearray()
    i = 0
    n = len(raw_bytes)
    while i < n:
        ch = raw_bytes[i]
        if ch == 0x5C and i + 1 < n:  # backslash
            nxt = raw_bytes[i + 1]
            esc_map = {
                ord("n"): 10, ord("r"): 13, ord("t"): 9,
                ord("b"): 8, ord("f"): 12, ord("("): 40,
                ord(")"): 41, ord("\\"): 92,
            }
            if nxt in esc_map:
                out.append(esc_map[nxt])
                i += 2
                continue
            if 0x30 <= nxt <= 0x37:
                oct_digits = raw_bytes[i + 1:i + 4]
                m_oct = re.match(rb"[0-7]{1,3}", oct_digits)
                if m_oct:
                    out.append(int(m_oct.group(0), 8) & 0xFF)
                    i += 1 + len(m_oct.group(0))
                    continue
        out.append(ch)
        i += 1
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        return out.decode("latin-1", errors="replace")


def _extract_pdf_text_pure_python(pdf_path):
    """Fallback pure-Python leggero per PDF nativi (stream non compressi o FlateDecode)."""
    data = Path(pdf_path).read_bytes()
    streams = re.findall(rb"stream\r?\n(.*?)\r?\n?endstream", data, re.DOTALL)
    extracted_chunks = []
    for st_bytes in streams:
        candidate = st_bytes
        try:
            candidate = zlib.decompress(st_bytes)
        except Exception:
            pass
        for bt_block in re.findall(rb"BT\b(.*?)ET\b", candidate, re.DOTALL):
            tokens = re.findall(rb"\((?:\\.|[^\\)])*\)\s*(?=Tj|['\"])|\[(?:.*?)\]\s*TJ", bt_block, re.DOTALL)
            line_parts = []
            for tok in tokens:
                for lit in re.findall(rb"\(((?:\\.|[^\\)])*)\)", tok, re.DOTALL):
                    txt = _decode_pdf_literal_bytes(lit)
                    if txt:
                        line_parts.append(txt)
            if line_parts:
                extracted_chunks.append("".join(line_parts))
    return "\n".join(extracted_chunks).strip(), len(re.findall(rb"/Type\s*/Page\b", data)) or 1


def _render_pdf_pages(pdf_path, out_dir, max_pages=5):
    """Renderizza le prime N pagine del PDF in immagini JPEG (pdftoppm o PyMuPDF)."""
    pdftoppm_bin = shutil.which("pdftoppm")
    if pdftoppm_bin:
        prefix = str(Path(out_dir) / "page")
        subprocess.run(
            [pdftoppm_bin, "-jpeg", "-r", "150", "-f", "1", "-l", str(max_pages), str(pdf_path), prefix],
            check=False,
            capture_output=True,
        )
        return sorted(Path(out_dir).glob("page-*.jpg"))
    try:
        import fitz  # PyMuPDF opzionale
        doc = fitz.open(str(pdf_path))
        imgs = []
        for idx, page in enumerate(doc):
            if idx >= max_pages:
                break
            pix = page.get_pixmap(dpi=150)
            p_out = Path(out_dir) / f"page-{idx + 1}.jpg"
            pix.save(str(p_out))
            imgs.append(p_out)
        return imgs
    except Exception:
        return []


def extract_pdf_content(pdf_path, host=DEFAULT_OLLAMA_HOST, vision_model=DEFAULT_VISION_MODEL, keep_alive=DEFAULT_KEEP_ALIVE, timeout=DEFAULT_TIMEOUT, max_pages=5):
    """Estrae testo da PDF (pdftotext -> pypdf -> pure-Python), con fallback OCR Vision se scansionato."""
    pdf_path = Path(pdf_path)
    text = ""
    page_count = 1
    mode = "native"

    pdftotext_bin = shutil.which("pdftotext")
    if pdftotext_bin:
        try:
            proc = subprocess.run([pdftotext_bin, "-layout", str(pdf_path), "-"], capture_output=True, text=True, timeout=30)
            if proc.returncode == 0 and proc.stdout.strip():
                text = proc.stdout.strip()
        except Exception:
            pass

    if HAS_PYPDF:
        try:
            reader = PdfReader(str(pdf_path))
            page_count = len(reader.pages)
            if len(text) < 80:
                pages_txt = []
                for idx, page in enumerate(reader.pages):
                    pt = (page.extract_text() or "").strip()
                    if pt:
                        pages_txt.append(f"[Pagina {idx + 1}]\n{pt}")
                if pages_txt:
                    text = "\n\n".join(pages_txt)
        except Exception:
            pass

    if len(text) < 80:
        pure_txt, pure_pages = _extract_pdf_text_pure_python(pdf_path)
        if pure_pages:
            page_count = max(page_count, pure_pages)
        if len(pure_txt) > len(text):
            text = pure_txt

    if len(text) >= 80:
        return text, "native", page_count

    # Fallback PDF scansionato via Vision OCR
    ok, avail = check_ollama_vision_models(host)
    if not ok:
        return text or "[PDF senza testo selezionabile e server Ollama Vision non raggiungibile]", "native_empty", page_count

    chosen = pick_vision_model(vision_model, avail)
    with tempfile.TemporaryDirectory(prefix="segretaria_pdf_") as tmpdir:
        page_imgs = _render_pdf_pages(pdf_path, tmpdir, max_pages=max_pages)
        if not page_imgs:
            return (
                text or "[PDF scansionato: installa 'poppler-utils' (pdftoppm) sul Dell per OCR automatico delle pagine]",
                "ocr_unavailable",
                page_count,
            )
        ocr_pages = []
        for idx, img_p in enumerate(page_imgs, 1):
            vis = call_ollama_vision(
                img_p,
                model=chosen,
                host=host,
                keep_alive=keep_alive,
                timeout=timeout,
                page_hint=f"Pagina {idx} del documento PDF {pdf_path.name}",
            )
            page_txt = vis.get("ocr_text") or vis.get("description") or ""
            ocr_pages.append(f"[Pagina {idx} — OCR Vision]\n{page_txt.strip()}")
        mode = "ocr"
        text = "\n\n".join(ocr_pages).strip()
        page_count = max(page_count, len(page_imgs))
    return text, mode, page_count


def fetch_url_text(url, max_chars=10000, timeout=10):
    """Scarica in sicurezza il testo leggibile da un URL web citato in TG_TESTO_*.txt."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; SegretarIA-Local/1.0)",
            "Accept": "text/html,text/plain;q=0.9,*/*;q=0.5",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            raw_bytes = resp.read(1024 * 1024)
            if "text" not in ctype and "html" not in ctype and "json" not in ctype:
                return "", f"Contenuto non testuale ({ctype})"
            charset = resp.headers.get_content_charset() or "utf-8"
            raw_html = raw_bytes.decode(charset, errors="replace")
    except Exception as exc:
        return "", f"Download URL non riuscito: {exc}"

    title = ""
    m_title = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.IGNORECASE | re.DOTALL)
    if m_title:
        title = html.unescape(re.sub(r"\s+", " ", m_title.group(1))).strip()

    cleaned = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"</?(?:p|div|li|br|h[1-6]|tr|section|article)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    body = "\n".join(ln for ln in lines if ln)
    if len(body) > max_chars:
        body = body[:max_chars].rsplit(" ", 1)[0] + "\n[... contenuto troncato ...]"
    return title, body


def _make_unique_archive_folder(archive_dir, capture_dt, stem):
    base_name = f"{capture_dt.strftime('%Y-%m-%d')}_{sanitize_stem(stem)}"
    target = Path(archive_dir) / base_name
    if not target.exists():
        return target
    suffix = 2
    while (Path(archive_dir) / f"{base_name}_{suffix}").exists():
        suffix += 1
    return Path(archive_dir) / f"{base_name}_{suffix}"


def _move_or_copy(src, dst, keep_input=False):
    if keep_input:
        shutil.copy2(src, dst)
    else:
        shutil.move(str(src), str(dst))


_PLACEHOLDER_VALUES = {
    "", "n/a", "n/d", "nd", "none", "null", "-", "--",
    "non presente", "non specificato", "non visibile", "non disponibile",
    "sconosciuto", "unknown",
}

_NON_WINE_KEYWORDS = (
    "ginger ale", "boisson gaz", "spritz", "cocktail", "soda",
    "coca", "cola", "succo", "acqua", "tè ", "thé ",
    "geforce", "rtx", "ssd", "mini-pc",
)


def _clean_placeholder(val):
    s = str(val or "").strip()
    return "" if s.lower() in _PLACEHOLDER_VALUES else s


def _extract_price_fallback(ocr_text, description, image_category):
    combined = "\n".join(p for p in (ocr_text, description) if p)
    if not combined:
        return ""
    m_tot = re.search(r"\bTOTAL[E]?\s*[:\s]*€?\s*(\d{1,5}[.,]\d{2})", combined, re.IGNORECASE)
    if m_tot:
        return m_tot.group(1)
    currency_hits = []
    for pat in (
        r"€\s*(\d{1,5}[.,]\d{2})",
        r"(\d{1,5}[.,]\d{2})\s*€",
        r"(?:prezzo|da)\s*(\d{1,5}[.,]\d{2})\s*€?",
    ):
        currency_hits.extend(re.findall(pat, combined, re.IGNORECASE))
    currency_hits = list(dict.fromkeys(currency_hits))
    if len(currency_hits) == 1:
        return currency_hits[0]
    if image_category == "PRODOTTO_SCAFFALE":
        standalone = re.findall(r"^\s*(\d{1,4}[.,]\d{2})\s*$", combined, re.MULTILINE)
        if standalone:
            return standalone[0]
        if currency_hits:
            return currency_hits[0]
    return ""


def sanitize_price_entry(raw, image_category, ocr_text="", description="", geo_info=None):
    """Pulisce price_entry eliminando segnaposto, fasce Google Maps e prezzi mancanti."""
    if not isinstance(raw, dict):
        return None
    cleaned = {k: _clean_placeholder(v) for k, v in raw.items()}
    if not any(cleaned.values()):
        return None

    price_eur = cleaned.get("price_eur", "")
    # Rifiuta intervalli/fasce di prezzo (es. "20-50 €" su Google Maps o listini "18,50 - 141,20")
    if re.match(r"^\s*\d+(?:[.,]\d+)?\s*[-–]\s*\d+", price_eur):
        return None

    if not price_eur and image_category in ("PRODOTTO_SCAFFALE", "APPUNTI_DOCUMENTO", "SCREENSHOT_INFO", "LOCANDINA_EVENTO"):
        price_eur = _extract_price_fallback(ocr_text, description, image_category)
        if price_eur:
            cleaned["price_eur"] = price_eur

    if not cleaned.get("product_name") or not re.search(r"\d", cleaned.get("price_eur", "")):
        return None

    if geo_info:
        if not cleaned.get("city") and geo_info.get("city"):
            cleaned["city"] = geo_info["city"]
        if not cleaned.get("store_name") and geo_info.get("place"):
            cleaned["store_name"] = geo_info["place"]
    return cleaned


def sanitize_wine_entry(raw, image_category, ocr_text="", title=""):
    """Accetta wine_entry solo per ETICHETTA_VINO reali, filtrando bibite/cocktail/N/A/annate storiche."""
    if image_category != "ETICHETTA_VINO" or not isinstance(raw, dict):
        return None
    cleaned = {k: _clean_placeholder(v) for k, v in raw.items()}
    if not cleaned.get("wine_name"):
        return None

    haystack = " ".join([
        cleaned.get("wine_name", ""),
        cleaned.get("producer", ""),
        cleaned.get("appellation", ""),
        str(title or ""),
    ]).lower()
    if any(kw in haystack for kw in _NON_WINE_KEYWORDS):
        return None

    raw_vintage = cleaned.get("vintage", "")
    m_yr = re.search(r"\b(\d{4})\b", raw_vintage)
    if m_yr:
        yr = int(m_yr.group(1))
        cleaned["vintage"] = str(yr) if 1900 <= yr <= (datetime.now().year + 1) else ""
    else:
        cleaned["vintage"] = ""
    return cleaned


def _load_glossary_context(archive_dir):
    if _glossary_mod is None:
        return {}, ""
    try:
        glossary = _glossary_mod.load_glossary(archive_dir=archive_dir)
        block = _glossary_mod.build_ollama_glossary_block(glossary)
        return glossary, block
    except Exception:
        return {}, ""


def _apply_glossary_replacements(text, glossary):
    if not text or _glossary_mod is None or not glossary:
        return text
    reps = glossary.get("replacements") or {}
    if not reps:
        return text
    updated, _counts = _glossary_mod.apply_replacements_to_text(text, reps)
    return updated


def ingest_image_file(
    image_path,
    archive_dir=ARCHIVE_DIR,
    host=DEFAULT_OLLAMA_HOST,
    vision_model=DEFAULT_VISION_MODEL,
    keep_alive=DEFAULT_KEEP_ALIVE,
    timeout=DEFAULT_TIMEOUT,
    use_geocode=True,
    dry_run=False,
    keep_input=False,
):
    """Analizza una singola immagine, legge EXIF/GPS e crea la cartella in 2_Archivio."""
    image_path = Path(image_path)
    exif_dt, gps = extract_exif_metadata(image_path)
    cap_dt, cap_src = extract_capture_datetime(image_path, exif_dt=exif_dt)

    caption_path = None
    caption_text = ""
    if image_path.name.startswith("TG_FOTO_"):
        cand_caption = image_path.with_name(f"{image_path.stem}_nota.txt")
        if cand_caption.exists():
            caption_path = cand_caption
            caption_text = cand_caption.read_text(encoding="utf-8", errors="replace").strip()

    geo_info = None
    if gps and use_geocode:
        cache_file = Path(archive_dir) / "_rag_index" / ".exif_geo_cache.json"
        geo_info = reverse_geocode_gps(gps["lat"], gps["lon"], cache_path=cache_file)

    if dry_run:
        print(f"    [DRY-RUN] Immagine {image_path.name} -> data={cap_dt.isoformat()} ({cap_src}), gps={gps}, nota={'sì' if caption_text else 'no'}")
        return None

    ok, avail = check_ollama_vision_models(host)
    if not ok:
        raise RuntimeError(f"Ollama Vision non raggiungibile su {host}")
    chosen = pick_vision_model(vision_model, avail)

    glossary, glossary_block = _load_glossary_context(archive_dir)

    print(f"[>] Vision OCR ({chosen}) su: {image_path.name} ...")
    vis = call_ollama_vision(
        image_path,
        model=chosen,
        host=host,
        keep_alive=keep_alive,
        timeout=timeout,
        caption_text=caption_text,
        geo_info=geo_info,
        glossary_block=glossary_block,
    )

    folder = _make_unique_archive_folder(archive_dir, cap_dt, image_path.stem)
    folder.mkdir(parents=True, exist_ok=True)
    dst_img = folder / image_path.name
    _move_or_copy(image_path, dst_img, keep_input=keep_input)
    if caption_path and caption_path.exists():
        _move_or_copy(caption_path, folder / caption_path.name, keep_input=keep_input)

    image_category = vis.get("image_category", "ALTRO")
    vision_title = _apply_glossary_replacements(vis.get("title", ""), glossary)
    vision_description = _apply_glossary_replacements(vis.get("description", ""), glossary)
    ocr_text = _apply_glossary_replacements(vis.get("ocr_text", ""), glossary)

    price_entry = sanitize_price_entry(
        vis.get("price_entry"),
        image_category,
        ocr_text=ocr_text,
        description=vision_description,
        geo_info=geo_info,
    )
    wine_entry = sanitize_wine_entry(
        vis.get("wine_entry"),
        image_category,
        ocr_text=ocr_text,
        title=vision_title,
    )

    meta = {
        "source_type": "image",
        "original_filename": image_path.name,
        "capture_datetime": cap_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "capture_source": cap_src,
        "vision_model": chosen,
        "vision_category": image_category,
        "vision_title": vision_title,
        "vision_description": vision_description,
        "ocr_text": ocr_text,
        "gps": gps,
        "geo_info": geo_info,
        "caption_text": caption_text,
        "price_entry": price_entry,
        "wine_entry": wine_entry,
    }
    (folder / "media_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "================================================================",
        f"📸 CONTENUTO VISIVO ANALIZZATO (VISION + OCR — {chosen})",
        "================================================================",
        f"📁 File originale : {image_path.name}",
        f"🕒 Data acquisizione : {cap_dt.strftime('%Y-%m-%d %H:%M:%S')} ({cap_src})",
        f"🏷️ Categoria visiva : {meta['vision_category']}",
        f"📌 Titolo rilevato  : {meta['vision_title']}",
    ]
    if geo_info:
        loc_str = ", ".join(b for b in (geo_info.get("place"), geo_info.get("road"), geo_info.get("city"), geo_info.get("country")) if b)
        if loc_str:
            lines.append(f"📍 Luogo da GPS EXIF: {loc_str}")
    if caption_text:
        lines.append(f"💬 Didascalia Telegram: {caption_text}")
    lines.extend([
        "================================================================",
        "",
        "[DESCRIZIONE VISIVA]",
        meta["vision_description"] or "(nessuna descrizione)",
        "",
        "[TESTO ESTRATTO (OCR)]",
        meta["ocr_text"] or "(nessun testo leggibile)",
    ])
    if price_entry:
        lines.extend(["", "[DATI PREZZO RILEVATI]", json.dumps(price_entry, ensure_ascii=False)])
    if wine_entry:
        lines.extend(["", "[DATI ETICHETTA VINO RILEVATI]", json.dumps(wine_entry, ensure_ascii=False)])

    (folder / "trascrizione.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[+] Immagine archiviata in: {folder}")
    return folder


def ingest_pdf_file(
    pdf_path,
    archive_dir=ARCHIVE_DIR,
    host=DEFAULT_OLLAMA_HOST,
    vision_model=DEFAULT_VISION_MODEL,
    keep_alive=DEFAULT_KEEP_ALIVE,
    timeout=DEFAULT_TIMEOUT,
    dry_run=False,
    keep_input=False,
):
    """Estrae testo da un PDF (nativo o OCR Vision) e salva nella cartella in 2_Archivio."""
    pdf_path = Path(pdf_path)
    cap_dt, cap_src = extract_capture_datetime(pdf_path)
    if dry_run:
        print(f"    [DRY-RUN] PDF {pdf_path.name} -> data={cap_dt.isoformat()} ({cap_src})")
        return None

    print(f"[>] Estrazione PDF: {pdf_path.name} ...")
    text, pdf_mode, page_count = extract_pdf_content(
        pdf_path,
        host=host,
        vision_model=vision_model,
        keep_alive=keep_alive,
        timeout=timeout,
    )

    folder = _make_unique_archive_folder(archive_dir, cap_dt, pdf_path.stem)
    folder.mkdir(parents=True, exist_ok=True)
    _move_or_copy(pdf_path, folder / pdf_path.name, keep_input=keep_input)

    meta = {
        "source_type": "pdf",
        "original_filename": pdf_path.name,
        "capture_datetime": cap_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "capture_source": cap_src,
        "pdf_mode": pdf_mode,
        "page_count": page_count,
    }
    (folder / "media_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "================================================================",
        f"📄 DOCUMENTO PDF ESTRATTO (Modalità: {pdf_mode} | Pagine: {page_count})",
        "================================================================",
        f"📁 File originale : {pdf_path.name}",
        f"🕒 Data documento : {cap_dt.strftime('%Y-%m-%d %H:%M:%S')} ({cap_src})",
        "================================================================",
        "",
        text or "(PDF vuoto)",
    ]
    (folder / "trascrizione.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[+] PDF archiviato in: {folder} (mode={pdf_mode}, chars={len(text)})")
    return folder


def ingest_text_file(text_path, archive_dir=ARCHIVE_DIR, dry_run=False, keep_input=False):
    """Ingerisce TG_TESTO_*.txt e scarica eventuale pagina linkata saltando Whisper."""
    text_path = Path(text_path)
    cap_dt, cap_src = extract_capture_datetime(text_path)
    raw_text = text_path.read_text(encoding="utf-8", errors="replace").strip()
    urls = re.findall(r"https?://[^\s<>\"'\)\]]+", raw_text)

    if dry_run:
        print(f"    [DRY-RUN] Testo/Link {text_path.name} -> data={cap_dt.isoformat()}, urls={len(urls)}")
        return None

    web_sections = []
    for url in urls[:2]:
        title, body = fetch_url_text(url)
        if title or body:
            web_sections.append(f"[CONTENUTO PAGINA WEB: {url}]\nTitolo: {title or 'N/D'}\n{body}")

    folder = _make_unique_archive_folder(archive_dir, cap_dt, text_path.stem)
    folder.mkdir(parents=True, exist_ok=True)
    _move_or_copy(text_path, folder / "testo_originale.txt", keep_input=keep_input)

    meta = {
        "source_type": "text_link",
        "original_filename": text_path.name,
        "capture_datetime": cap_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "capture_source": cap_src,
        "urls": urls,
    }
    (folder / "media_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "================================================================",
        "📝 NOTA TESTUALE / LINK WEB TELEGRAM (WHISPER SALTATO)",
        "================================================================",
        f"📁 File originale : {text_path.name}",
        f"🕒 Data invio     : {cap_dt.strftime('%Y-%m-%d %H:%M:%S')} ({cap_src})",
        "================================================================",
        "",
        "[MESSAGGIO ORIGINALE]",
        raw_text or "(vuoto)",
    ]
    if web_sections:
        lines.append("")
        lines.extend(web_sections)

    (folder / "trascrizione.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[+] Testo/Link Telegram archiviato in: {folder}")
    return folder


def _parse_audio_folder_interval(folder):
    """Restituisce (start_dt, end_dt) di una cartella audio in 2_Archivio."""
    audio_file = None
    for f in folder.iterdir():
        if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS:
            audio_file = f
            break
    txt_path = folder / "trascrizione.txt"
    if not audio_file or not txt_path.exists():
        return None, None

    start_dt, _ = parse_datetime_from_filename(audio_file.name)
    if start_dt is None:
        start_dt, _ = parse_datetime_from_filename(folder.name)
    if start_dt is None:
        return None, None

    dur_sec = 0
    try:
        content = txt_path.read_text(encoding="utf-8", errors="replace")
        m_dur = re.search(r"Durata totale\s*:\s*(\d+:\d+(?::\d+)?)", content)
        if m_dur:
            parts = [int(p) for p in m_dur.group(1).split(":")]
            dur_sec = parts[0] * 60 + parts[1] if len(parts) == 2 else parts[0] * 3600 + parts[1] * 60 + parts[2]
        else:
            last_end = 0
            for m_seg in re.finditer(r"^\[(\d+:\d+(?::\d+)?)\s*->\s*(\d+:\d+(?::\d+)?)\]", content, re.MULTILINE):
                parts = [int(p) for p in m_seg.group(2).split(":")]
                last_end = parts[0] * 60 + parts[1] if len(parts) == 2 else parts[0] * 3600 + parts[1] * 60 + parts[2]
            dur_sec = last_end
    except OSError:
        dur_sec = 0

    if dur_sec <= 0:
        dur_sec = 60  # fallback per vocali Telegram brevi
    return start_dt, start_dt + timedelta(seconds=dur_sec)


def _merge_dict_non_empty(base, extra):
    merged = dict(base or {})
    for k, v in (extra or {}).items():
        if str(v or "").strip() and not str(merged.get(k) or "").strip():
            merged[k] = v
    return merged


def fuse_audio_and_photos(archive_dir=ARCHIVE_DIR, window_before_min=5, window_after_min=10, dry_run=False):
    """Fonde retroattivamente foto standalone in 2_Archivio dentro l'audio dello stesso intervallo temporale."""
    archive_dir = Path(archive_dir)
    if not archive_dir.exists():
        return {"matched": 0, "details": []}

    audio_entries = []
    photo_entries = []

    for folder in sorted(archive_dir.iterdir()):
        if not folder.is_dir() or folder.name.startswith((".", "_")):
            continue
        has_audio = any(f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS for f in folder.iterdir())
        if has_audio and (folder / "trascrizione.txt").exists():
            st_dt, en_dt = _parse_audio_folder_interval(folder)
            if st_dt and en_dt:
                audio_entries.append((folder, st_dt, en_dt))
            continue

        meta_path = folder / "media_meta.json"
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
            if meta.get("source_type") == "image" and meta.get("capture_datetime"):
                try:
                    cap_dt = datetime.strptime(meta["capture_datetime"], "%Y-%m-%d %H:%M:%S")
                    photo_entries.append((folder, meta, cap_dt))
                except ValueError:
                    pass

    matched = 0
    details = []
    for p_folder, p_meta, cap_dt in photo_entries:
        best_audio = None
        best_dist = None
        for a_folder, st_dt, en_dt in audio_entries:
            win_start = st_dt - timedelta(minutes=window_before_min)
            win_end = en_dt + timedelta(minutes=window_after_min)
            if win_start <= cap_dt <= win_end:
                if cap_dt < st_dt:
                    dist = (st_dt - cap_dt).total_seconds()
                elif cap_dt > en_dt:
                    dist = (cap_dt - en_dt).total_seconds()
                else:
                    dist = 0.0
                if best_dist is None or dist < best_dist:
                    best_dist = dist
                    best_audio = (a_folder, st_dt, en_dt)

        if not best_audio:
            continue

        a_folder, st_dt, en_dt = best_audio
        img_name = p_meta.get("original_filename", "")
        matched += 1
        details.append({"photo_folder": p_folder.name, "audio_folder": a_folder.name, "photo": img_name})

        if dry_run:
            print(f"    [DRY-RUN] Fonderei foto '{p_folder.name}' ({img_name}) -> audio '{a_folder.name}'")
            continue

        # 1. Sposta immagine ed eventuale didascalia *_nota.txt nella cartella audio
        for item in list(p_folder.iterdir()):
            if item.is_file() and (item.suffix.lower() in IMAGE_EXTENSIONS or item.name.endswith("_nota.txt")):
                dst = a_folder / item.name
                if dst.exists() and dst.name != item.name:
                    dst = a_folder / f"foto_{item.name}"
                shutil.move(str(item), str(dst))

        # 2. Appende il blocco allegato visivo in trascrizione.txt (idempotente)
        a_txt_path = a_folder / "trascrizione.txt"
        a_txt = a_txt_path.read_text(encoding="utf-8", errors="replace")
        marker = f"[📸 ALLEGATO VISIVO FUSO AUTOMATICAMENTE — {img_name}"
        if marker not in a_txt:
            geo_info = p_meta.get("geo_info") or {}
            loc_str = ", ".join(b for b in (geo_info.get("place"), geo_info.get("road"), geo_info.get("city"), geo_info.get("country")) if b)
            block = [
                "",
                "================================================================",
                f"{marker} | Scattata il {p_meta.get('capture_datetime')}]",
                "================================================================",
                f"Categoria: {p_meta.get('vision_category', 'ALTRO')}",
                f"Titolo visivo: {p_meta.get('vision_title', '')}",
            ]
            if loc_str:
                block.append(f"Luogo GPS EXIF: {loc_str}")
            if p_meta.get("caption_text"):
                block.append(f"Didascalia utente: {p_meta['caption_text']}")
            if p_meta.get("vision_description"):
                block.append(f"Descrizione: {p_meta['vision_description']}")
            if p_meta.get("ocr_text"):
                block.append(f"Testo OCR:\n{p_meta['ocr_text']}")
            if p_meta.get("wine_entry"):
                block.append(f"Dati etichetta vino: {json.dumps(p_meta['wine_entry'], ensure_ascii=False)}")
            if p_meta.get("price_entry"):
                block.append(f"Dati prezzo rilevati: {json.dumps(p_meta['price_entry'], ensure_ascii=False)}")
            a_txt_path.write_text(a_txt.rstrip() + "\n" + "\n".join(block) + "\n", encoding="utf-8")

        # 3. Aggiorna media_meta.json nella cartella audio
        a_meta_path = a_folder / "media_meta.json"
        if a_meta_path.exists():
            try:
                a_meta = json.loads(a_meta_path.read_text(encoding="utf-8"))
            except Exception:
                a_meta = {}
        else:
            a_meta = {}
        fused_list = list(a_meta.get("fused_photos") or [])
        if img_name and not any(fp.get("filename") == img_name for fp in fused_list if isinstance(fp, dict)):
            fused_list.append({
                "filename": img_name,
                "capture_datetime": p_meta.get("capture_datetime"),
                "vision_category": p_meta.get("vision_category"),
                "vision_title": p_meta.get("vision_title"),
            })
        a_meta["source_type"] = "audio_photo_fused"
        a_meta["fused_photos"] = fused_list
        if p_meta.get("gps") and not a_meta.get("gps"):
            a_meta["gps"] = p_meta["gps"]
        if p_meta.get("geo_info") and not a_meta.get("geo_info"):
            a_meta["geo_info"] = p_meta["geo_info"]
        if p_meta.get("wine_entry"):
            a_meta["wine_entry"] = _merge_dict_non_empty(a_meta.get("wine_entry"), p_meta["wine_entry"])
        if p_meta.get("price_entry"):
            a_meta["price_entry"] = _merge_dict_non_empty(a_meta.get("price_entry"), p_meta["price_entry"])
        a_meta_path.write_text(json.dumps(a_meta, ensure_ascii=False, indent=2), encoding="utf-8")

        # 4. Rimette in coda Ollama la cartella audio fusa ed elimina la vecchia cartella foto standalone
        for out_name in ("analisi.json", "appunto.md"):
            target = a_folder / out_name
            if target.exists():
                target.unlink()
        shutil.rmtree(p_folder)
        print(f"[+] Retro-Matching completato: '{p_folder.name}' fusa dentro '{a_folder.name}' (ri-analisi Ollama accodata).")

    return {"matched": matched, "details": details}


def find_pending_non_audio_inputs(input_dir=INPUT_DIR):
    """Elenca in ordine temporale immagini, PDF e TG_TESTO_*.txt presenti in 1_Input."""
    input_dir = Path(input_dir)
    if not input_dir.exists():
        return []
    found = []
    for p in sorted(input_dir.iterdir()):
        kind = classify_input_file(p)
        if kind:
            found.append((kind, p))
    return found


def process_single_file(
    file_path,
    archive_dir=ARCHIVE_DIR,
    host=DEFAULT_OLLAMA_HOST,
    vision_model=DEFAULT_VISION_MODEL,
    keep_alive=DEFAULT_KEEP_ALIVE,
    timeout=DEFAULT_TIMEOUT,
    use_geocode=True,
    dry_run=False,
    keep_input=False,
):
    """Smista ed elabora un singolo file non-audio."""
    p = Path(file_path)
    kind = classify_input_file(p)
    if kind == "image":
        return ingest_image_file(
            p, archive_dir=archive_dir, host=host, vision_model=vision_model,
            keep_alive=keep_alive, timeout=timeout, use_geocode=use_geocode,
            dry_run=dry_run, keep_input=keep_input,
        )
    if kind == "pdf":
        return ingest_pdf_file(
            p, archive_dir=archive_dir, host=host, vision_model=vision_model,
            keep_alive=keep_alive, timeout=timeout, dry_run=dry_run, keep_input=keep_input,
        )
    if kind == "text":
        return ingest_text_file(p, archive_dir=archive_dir, dry_run=dry_run, keep_input=keep_input)
    print(f"[=] File ignorato o non supportato da Vision/PDF/Testo: {p}")
    return None


def main():
    parser = argparse.ArgumentParser(description="SegretarIA Ep. 10 - Vision, OCR, PDF, Testi Telegram & Retro-Matching")
    parser.add_argument("--input-dir", default=str(INPUT_DIR), help="Cartella 1_Input")
    parser.add_argument("--archive-dir", default=str(ARCHIVE_DIR), help="Cartella 2_Archivio")
    parser.add_argument("--host", default=DEFAULT_OLLAMA_HOST, help="Endpoint Ollama Vision")
    parser.add_argument("--vision-model", default=DEFAULT_VISION_MODEL, help="Modello Vision su Ollama (es. qwen3.5:9b)")
    parser.add_argument("--keep-alive", default=DEFAULT_KEEP_ALIVE, help="keep_alive Ollama (default 0 per liberare RAM)")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="Timeout HTTP Ollama Vision in secondi")
    parser.add_argument("--file", default="", help="Elabora un singolo file specifico (es. foto, PDF o TG_TESTO_*.txt)")
    parser.add_argument("--fuse-archive", action="store_true", help="Esegui solo (o anche) la fusione retroattiva Audio+Foto su 2_Archivio")
    parser.add_argument("--no-geocode", action="store_true", help="Disabilita reverse geocoding OpenStreetMap per GPS EXIF")
    parser.add_argument("--keep-input", action="store_true", help="Copia invece di spostare i file sorgente (utile per test)")
    parser.add_argument("--dry-run", action="store_true", help="Simula senza spostare file né chiamare Ollama")
    parser.add_argument("--check", action="store_true", help="Verifica dipendenze locali (PIL, pypdf, poppler) e modelli Ollama Vision")
    args = parser.parse_args()

    host = normalize_ollama_host(args.host)
    arch = Path(args.archive_dir)
    inp = Path(args.input_dir)

    if args.check:
        ok, models = check_ollama_vision_models(host)
        chosen = pick_vision_model(args.vision_model, models) if ok else args.vision_model
        print(f"[*] Pillow (PIL): {'OK' if HAS_PIL else 'MANCANTE'}")
        print(f"[*] pillow-heif (HEIC/HEIF): {'OK' if HAS_HEIF else 'Assente (opzionale: pip install pillow-heif)'}")
        print(f"[*] pypdf: {'OK' if HAS_PYPDF else 'Assente (attivo fallback pure-Python)'}")
        print(f"[*] pdftotext: {shutil.which('pdftotext') or 'Assente'}")
        print(f"[*] pdftoppm: {shutil.which('pdftoppm') or 'Assente'}")
        print(f"[*] Ollama ({host}): {'ONLINE -> ' + ', '.join(models) if ok else 'OFFLINE'}")
        if ok:
            print(f"[*] Modello Vision selezionato: {chosen}")
        return

    arch.mkdir(parents=True, exist_ok=True)
    processed = 0

    if args.file:
        res = process_single_file(
            args.file,
            archive_dir=arch,
            host=host,
            vision_model=args.vision_model,
            keep_alive=args.keep_alive,
            timeout=args.timeout,
            use_geocode=not args.no_geocode,
            dry_run=args.dry_run,
            keep_input=args.keep_input,
        )
        if res is not None:
            processed += 1
    elif not args.fuse_archive:
        pending = find_pending_non_audio_inputs(inp)
        print(f"[*] File non-audio trovati in {inp}: {len(pending)}")
        for kind, fpath in pending:
            try:
                res = process_single_file(
                    fpath,
                    archive_dir=arch,
                    host=host,
                    vision_model=args.vision_model,
                    keep_alive=args.keep_alive,
                    timeout=args.timeout,
                    use_geocode=not args.no_geocode,
                    dry_run=args.dry_run,
                    keep_input=args.keep_input,
                )
                if res is not None:
                    processed += 1
            except Exception as exc:
                print(f"[-] Errore su {fpath.name} ({kind}): {exc}")

    # Fusione retroattiva Audio + Foto: sempre eseguita con --fuse-archive o alla fine di un batch completo
    if args.fuse_archive or not args.file:
        rep = fuse_audio_and_photos(archive_dir=arch, dry_run=args.dry_run)
        print(f"[*] Retro-Matching Audio+Foto: {rep['matched']} collegamenti effettuati.")


if __name__ == "__main__":
    main()
