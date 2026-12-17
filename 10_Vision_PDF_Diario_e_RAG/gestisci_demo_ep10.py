#!/usr/bin/env python3
"""
Gestore completo dei dati DEMO sicuri (100% sintetici, zero dati privati) per le riprese dell'Episodio 10.
Genera in locale (`copioni/demo_ep10_input/` e `copioni/demo_ep10_archivio/`):
  1. Locandina Sagra della Salamella (immagine JPG leggibile per Vision OCR + Calendar)
  2. Cartellino Prezzo Scaffale Caffe Lavazza Coop (immagine JPG per Price Tracker)
  3. Etichetta Vino Barolo Riserva 2019 (immagine JPG + dossier Audio+Foto fuso per Cantina)
  4. Preventivo Fotovoltaico SolarTech Italia (PDF 1.4 nativo reale)
  5. Nota testuale / link Telegram (TG_TESTO_20261218_101500.txt)
  6. 2 giornate Diario Giornaliero DEMO (`2026-12-18` e `2026-12-19`) marcate con `"_demo_ep10": true`

Permette di installare (`--installa`), verificare (`--stato`) e rimuovere (`--rimuovi`) i file demo
dall'archivio reale senza MAI toccare o sovrascrivere i diari e le note reali di Luca.
"""

import os
import sys
import json
import shutil
import argparse
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    Image = None
    ImageDraw = None
    ImageFont = None
    HAS_PIL = False


ROOT_DIR = Path(__file__).resolve().parent.parent
DEMO_ARCHIVE_ROOT = ROOT_DIR / "copioni" / "demo_ep10_archivio"
DEMO_INPUT_ROOT = ROOT_DIR / "copioni" / "demo_ep10_input"

DEMO_FOLDERS = [
    "2026-12-18_DEMO_LOCANDINA_SAGRA",
    "2026-12-18_DEMO_PREZZO_CAFFE",
    "2026-12-18_DEMO_R20261218_204500",
    "2026-12-18_DEMO_PREVENTIVO_PDF",
    "2026-12-18_DEMO_TG_TESTO_101500",
]

DEMO_JOURNAL_DATES = ["2026-12-18", "2026-12-19"]

DEMO_INPUT_FILENAMES = [
    "demo_locandina_sagra.jpg",
    "demo_prezzo_caffe.jpg",
    "demo_vino_barolo.jpg",
    "demo_preventivo_fotovoltaico.pdf",
    "TG_TESTO_20261218_101500.txt",
]


def resolve_archive_dir():
    env = os.environ.get("SEGRETARIA_ARCHIVE_DIR")
    if env:
        p = Path(env).expanduser()
        if p.exists():
            return p
    for p in (
        Path.home() / "SyncThing" / "SegretarIA - Archivio",
        Path.home() / "Syncthing" / "SegretarIA - Archivio",
        Path("/root/SegretarIA - Archivio"),
        Path("/root/SegretarIA/2_Archivio"),
        Path("E:/Syncthing/SegretarIA - Archivio"),
    ):
        if p.exists() and p.is_dir():
            return p
    raise FileNotFoundError("Cartella 'SegretarIA - Archivio' non trovata.")


def resolve_input_dir():
    env = os.environ.get("SEGRETARIA_INPUT_DIR")
    if env:
        p = Path(env).expanduser()
        if p.exists():
            return p
    for p in (
        Path.home() / "SyncThing" / "SegretarIA - Input",
        Path.home() / "Syncthing" / "SegretarIA - Input",
        Path("/root/SegretarIA - Input"),
        Path("/root/SegretarIA/1_Input"),
        Path("E:/Syncthing/SegretarIA - Input"),
    ):
        if p.exists() and p.is_dir():
            return p
    raise FileNotFoundError("Cartella 'SegretarIA - Input' non trovata.")


def _load_font(size, bold=False):
    if not HAS_PIL:
        return None
    candidates = [
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for c in candidates:
        if Path(c).exists():
            try:
                return ImageFont.truetype(c, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _create_poster_jpg(out_path):
    img = Image.new("RGB", (1000, 1280), (249, 241, 224))
    draw = ImageDraw.Draw(img)
    draw.rectangle([30, 30, 970, 1250], outline=(145, 38, 28), width=12)
    draw.rectangle([50, 50, 950, 260], fill=(145, 38, 28))
    f_big = _load_font(66, bold=True)
    f_med = _load_font(44, bold=True)
    f_txt = _load_font(36, bold=False)

    draw.text((100, 95), "SAGRA DELLA SALAMELLA", fill=(255, 246, 225), font=f_big)
    draw.text((220, 180), "& VINI D'OLTREPO'", fill=(252, 214, 140), font=f_med)
    draw.text((110, 340), "QUANDO:", fill=(145, 38, 28), font=f_med)
    draw.text((110, 405), "Sabato 19 Dicembre 2026", fill=(35, 35, 35), font=f_big)
    draw.text((110, 495), "Dalle ore 19:30 alle 23:30", fill=(35, 35, 35), font=f_med)

    draw.line([110, 590, 890, 590], fill=(190, 150, 110), width=4)
    draw.text((110, 640), "DOVE:", fill=(145, 38, 28), font=f_med)
    draw.text((110, 705), "Piazza Castello, Stradella (PV)", fill=(35, 35, 35), font=f_med)
    draw.text((110, 775), "Stand coperti e riscaldati", fill=(70, 70, 70), font=f_txt)

    draw.line([110, 870, 890, 870], fill=(190, 150, 110), width=4)
    draw.text((110, 920), "INGRESSO LIBERO", fill=(22, 115, 58), font=f_big)
    draw.text((110, 1020), "Degustazione vini locali, panini", fill=(55, 55, 55), font=f_txt)
    draw.text((110, 1075), "caldi e musica dal vivo.", fill=(55, 55, 55), font=f_txt)
    draw.text((110, 1155), "Info & Prenotazioni: Pro Loco Stradella", fill=(95, 70, 50), font=f_txt)
    img.save(out_path, format="JPEG", quality=92)


def _create_price_tag_jpg(out_path):
    img = Image.new("RGB", (1100, 760), (245, 245, 242))
    draw = ImageDraw.Draw(img)
    draw.rectangle([40, 40, 1060, 720], fill=(255, 255, 255), outline=(30, 30, 30), width=6)
    draw.rectangle([40, 40, 1060, 165], fill=(225, 36, 36))
    f_top = _load_font(48, bold=True)
    f_prod = _load_font(56, bold=True)
    f_price = _load_font(120, bold=True)
    f_small = _load_font(36, bold=False)

    draw.text((80, 75), "OFFERTA SUPERMERCATO COOP STRADELLA", fill=(255, 255, 255), font=f_top)
    draw.text((80, 210), "LAVAZZA Qualita Oro", fill=(20, 20, 20), font=f_prod)
    draw.text((80, 285), "Caffe macinato — Confezione 2 x 250g (500g)", fill=(65, 65, 65), font=f_small)
    draw.rectangle([80, 370, 1020, 585], fill=(255, 243, 176), outline=(210, 140, 20), width=4)
    draw.text((120, 405), "€ 6,49", fill=(185, 20, 20), font=f_price)
    draw.text((580, 455), "12,98 €/kg", fill=(30, 30, 30), font=f_prod)
    draw.text((80, 635), "Valido in negozio fino al 31/12/2026 — Reparto Colazione", fill=(80, 80, 80), font=f_small)
    img.save(out_path, format="JPEG", quality=92)


def _create_wine_label_jpg(out_path):
    img = Image.new("RGB", (900, 1200), (42, 16, 22))
    draw = ImageDraw.Draw(img)
    draw.rectangle([90, 110, 810, 1090], fill=(246, 239, 222), outline=(178, 142, 72), width=10)
    draw.rectangle([120, 140, 780, 1060], outline=(178, 142, 72), width=3)

    f_cantina = _load_font(38, bold=True)
    f_title = _load_font(86, bold=True)
    f_sub = _load_font(44, bold=True)
    f_info = _load_font(34, bold=False)

    draw.text((190, 210), "CANTINA BRICCO DELLE VIGNE", fill=(120, 82, 30), font=f_cantina)
    draw.line([180, 290, 720, 290], fill=(178, 142, 72), width=4)
    draw.text((240, 355), "BAROLO", fill=(98, 18, 28), font=f_title)
    draw.text((275, 470), "D.O.C.G.", fill=(55, 45, 40), font=f_sub)
    draw.text((235, 560), "RISERVA 2019", fill=(140, 30, 40), font=f_sub)
    draw.line([180, 650, 720, 650], fill=(178, 142, 72), width=4)
    draw.text((230, 710), "Vitigno: Nebbiolo 100%", fill=(45, 45, 45), font=f_info)
    draw.text((230, 775), "Piemonte — Italia", fill=(45, 45, 45), font=f_info)
    draw.text((230, 840), "750 ml  |  14,5% vol", fill=(45, 45, 45), font=f_info)
    draw.text((190, 945), "Imbottigliato all'origine a Serralunga d'Alba", fill=(90, 80, 70), font=_load_font(26, bold=False))
    img.save(out_path, format="JPEG", quality=92)


def _pdf_escape(text):
    clean = str(text).encode("latin-1", errors="replace").decode("latin-1")
    return clean.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _create_native_pdf(out_path, lines):
    """Genera un documento PDF 1.4 valido pure-Python leggibile da Anteprima, pdftotext e pypdf."""
    content_ops = ["BT", "/F1 12 Tf", "55 770 Td", "18 TL"]
    for idx, ln in enumerate(lines):
        esc = _pdf_escape(ln)
        if idx == 0:
            content_ops.append(f"({esc}) Tj")
        else:
            content_ops.append(f"T* ({esc}) Tj")
    content_ops.append("ET")
    stream_bytes = ("\n".join(content_ops)).encode("latin-1")

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii") + stream_bytes + b"\nendstream\nendobj\n",
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    Path(out_path).write_bytes(bytes(buf))


def _write_json(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_text(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text.rstrip() + "\n", encoding="utf-8")


def generate_demo_assets():
    """Rigenera in locale copioni/demo_ep10_input e copioni/demo_ep10_archivio."""
    if not HAS_PIL:
        raise RuntimeError("Pillow (PIL) necessario per generare le immagini demo.")

    DEMO_INPUT_ROOT.mkdir(parents=True, exist_ok=True)
    DEMO_ARCHIVE_ROOT.mkdir(parents=True, exist_ok=True)

    poster_in = DEMO_INPUT_ROOT / "demo_locandina_sagra.jpg"
    price_in = DEMO_INPUT_ROOT / "demo_prezzo_caffe.jpg"
    wine_in = DEMO_INPUT_ROOT / "demo_vino_barolo.jpg"
    pdf_in = DEMO_INPUT_ROOT / "demo_preventivo_fotovoltaico.pdf"
    txt_in = DEMO_INPUT_ROOT / "TG_TESTO_20261218_101500.txt"

    _create_poster_jpg(poster_in)
    _create_price_tag_jpg(price_in)
    _create_wine_label_jpg(wine_in)
    _create_native_pdf(
        pdf_in,
        [
            "PREVENTIVO IMPIANTO FOTOVOLTAICO 6 kWp + ACCUMULO 10 kWh",
            "Fornitore: SolarTech Italia Srl — Rif. OFF-2026-1218",
            "",
            "Componenti inclusi:",
            "- 14 moduli fotovoltaici monocristallini 435 Wp (6,09 kWp)",
            "- Inverter ibrido trifase con backup + Batteria accumulo 10 kWh",
            "- Pratiche connessione, collaudo e installazione chiavi in mano",
            "",
            "Totale chiavi in mano: EUR 11.400 IVA inclusa",
            "Garanzia inverter e batteria: 10 anni — Offerta valida fino al 31/12/2026",
            "Referente tecnico: Ing. Marco Rinaldi — Consegna prevista in 3 settimane.",
        ],
    )
    _write_text(
        txt_in,
        "Nota rapida Telegram Ep. 10:\n"
        "Ricordarsi di confrontare il preventivo fotovoltaico SolarTech Italia (11.400 euro) "
        "con le regole sul portale ufficiale Python:\n"
        "https://docs.python.org/3/",
    )

    # 1. Cartella DEMO Locandina Sagra
    f_sag = DEMO_ARCHIVE_ROOT / "2026-12-18_DEMO_LOCANDINA_SAGRA"
    f_sag.mkdir(parents=True, exist_ok=True)
    shutil.copy2(poster_in, f_sag / "demo_locandina_sagra.jpg")
    _write_json(
        f_sag / "media_meta.json",
        {
            "source_type": "image",
            "original_filename": "demo_locandina_sagra.jpg",
            "capture_datetime": "2026-12-18 11:20:00",
            "capture_source": "demo_ep10",
            "vision_model": "qwen3.5:9b",
            "vision_category": "LOCANDINA_EVENTO",
            "vision_title": "Sagra della Salamella & Vini d'Oltrepo'",
        },
    )
    _write_text(
        f_sag / "trascrizione.txt",
        "================================================================\n"
        "📸 CONTENUTO VISIVO ANALIZZATO (VISION + OCR — qwen3.5:9b)\n"
        "================================================================\n"
        "📁 File originale : demo_locandina_sagra.jpg\n"
        "🕒 Data acquisizione : 2026-12-18 11:20:00\n"
        "🏷️ Categoria visiva : LOCANDINA_EVENTO\n"
        "================================================================\n\n"
        "[DESCRIZIONE VISIVA]\n"
        "Locandina evento enogastronomico con titolo rosso e bordatura tradizionale.\n\n"
        "[TESTO ESTRATTO (OCR)]\n"
        "SAGRA DELLA SALAMELLA & VINI D'OLTREPO'\n"
        "QUANDO: Sabato 19 Dicembre 2026, dalle ore 19:30 alle 23:30\n"
        "DOVE: Piazza Castello, Stradella (PV)\n"
        "INGRESSO LIBERO - Stand coperti e riscaldati, degustazione vini locali e musica dal vivo.\n",
    )
    _write_json(
        f_sag / "analisi.json",
        {
            "context_type": "MEMO_PERSONALE",
            "title": "Locandina: Sagra della Salamella & Vini d'Oltrepo'",
            "executive_summary": "Locandina della Sagra della Salamella & Vini d'Oltrepo' in programma sabato 19 dicembre 2026 dalle 19:30 alle 23:30 in Piazza Castello a Stradella (PV), con ingresso libero e stand coperti.",
            "tone_and_mood": "Informativo / Festivo",
            "attendees": ["Luca"],
            "context_sections": {
                "riflessione": "Evento locale estratto direttamente da locandina fotografata e pronto per essere inviato a Google Calendar.",
                "punti_focali": "Sabato 19 dicembre 2026, ore 19:30, Piazza Castello a Stradella, ingresso libero.",
            },
            "mindmap_mermaid": "mindmap\n  root((Sagra della Salamella))\n    Quando\n      Sabato 19 Dicembre 2026\n      19:30 - 23:30\n    Dove\n      Piazza Castello, Stradella PV\n    Dettagli\n      Vini d'Oltrepo'\n      Ingresso libero",
            "promises": [],
            "tasks": [{"task": "Valutare di passare alla Sagra della Salamella sabato sera", "assignee": "Luca", "priority": "bassa", "due_date": "2026-12-19"}],
            "shopping_list": [],
            "location_triggers": [],
            "calendar_events": [
                {
                    "title": "Sagra della Salamella & Vini d'Oltrepo'",
                    "datetime_text": "2026-12-19 19:30",
                    "location": "Piazza Castello, Stradella (PV)",
                    "description": "Stand coperti e riscaldati, degustazione vini locali, ingresso libero.",
                }
            ],
            "credentials": [],
            "tags": ["#eventi", "#stradella", "#ocr"],
            "source_type": "image",
            "capture_datetime": "2026-12-18 11:20:00",
            "vision_category": "LOCANDINA_EVENTO",
        },
    )
    _write_text(f_sag / "appunto.md", "# 📝 Locandina: Sagra della Salamella & Vini d'Oltrepo'\n\nEvento rilevato: **19 dicembre 2026 alle 19:30** in *Piazza Castello, Stradella (PV)*.\n")

    # 2. Cartella DEMO Price Tracker
    f_pri = DEMO_ARCHIVE_ROOT / "2026-12-18_DEMO_PREZZO_CAFFE"
    f_pri.mkdir(parents=True, exist_ok=True)
    shutil.copy2(price_in, f_pri / "demo_prezzo_caffe.jpg")
    price_obj = {
        "product_name": "Lavazza Qualita Oro (Caffe macinato)",
        "brand": "Lavazza",
        "price_eur": "6,49",
        "unit_price": "12,98 €/kg",
        "quantity_size": "2 x 250g (500g)",
        "store_name": "Coop Stradella",
        "city": "Stradella",
        "notes": "Offerta reparto colazione valida fino al 31/12/2026",
    }
    _write_json(
        f_pri / "media_meta.json",
        {
            "source_type": "image",
            "original_filename": "demo_prezzo_caffe.jpg",
            "capture_datetime": "2026-12-18 16:40:00",
            "capture_source": "exif",
            "vision_model": "qwen3.5:9b",
            "vision_category": "PRODOTTO_SCAFFALE",
            "vision_title": "Lavazza Qualita Oro 2x250g - Coop Stradella",
            "price_entry": price_obj,
        },
    )
    _write_text(
        f_pri / "trascrizione.txt",
        "================================================================\n"
        "📸 CONTENUTO VISIVO ANALIZZATO (VISION + OCR — qwen3.5:9b)\n"
        "================================================================\n"
        "📁 File originale : demo_prezzo_caffe.jpg\n"
        "🕒 Data acquisizione : 2026-12-18 16:40:00 (exif)\n"
        "🏷️ Categoria visiva : PRODOTTO_SCAFFALE\n"
        "📍 Luogo da GPS EXIF: Coop Stradella, Stradella, Italia\n"
        "================================================================\n\n"
        "[TESTO ESTRATTO (OCR)]\n"
        "OFFERTA SUPERMERCATO COOP STRADELLA\n"
        "LAVAZZA Qualita Oro - Caffe macinato 2 x 250g (500g)\n"
        "Prezzo: € 6,49 | 12,98 €/kg | Valido fino al 31/12/2026\n",
    )
    _write_json(
        f_pri / "analisi.json",
        {
            "context_type": "MEMO_PERSONALE",
            "title": "Prezzo Scaffale: Caffe Lavazza Qualita Oro 2x250g (Coop)",
            "executive_summary": "Rilevazione prezzo sullo scaffale della Coop di Stradella: Lavazza Qualita Oro confezione 2x250g (500g) in offerta a 6,49 € (12,98 €/kg) fino al 31/12/2026.",
            "tone_and_mood": "Informativo",
            "attendees": ["Luca"],
            "context_sections": {
                "riflessione": "Promemoria storico prezzo al kg per confronti futuri.",
                "punti_focali": "6,49 € (12,98 €/kg) presso Coop Stradella.",
            },
            "mindmap_mermaid": "mindmap\n  root((Diario Prezzi))\n    Lavazza Qualita Oro\n      6,49 euro\n      12,98 euro/kg\n      2x250g\n    Negozio\n      Coop Stradella",
            "promises": [],
            "tasks": [],
            "shopping_list": [],
            "location_triggers": [],
            "calendar_events": [],
            "credentials": [],
            "tags": ["#prezzi", "#spesa", "#caffe"],
            "price_record": price_obj,
            "price_entry": price_obj,
            "source_type": "image",
            "capture_datetime": "2026-12-18 16:40:00",
            "vision_category": "PRODOTTO_SCAFFALE",
        },
    )
    _write_text(f_pri / "appunto.md", "# 🏷️ Prezzo Scaffale: Lavazza Qualita Oro (6,49 €)\n\nCoop Stradella — 12,98 €/kg.\n")

    # 3. Cartella DEMO Fusione Retroattiva Audio + Foto + Vino (Cantina)
    f_wine = DEMO_ARCHIVE_ROOT / "2026-12-18_DEMO_R20261218_204500"
    f_wine.mkdir(parents=True, exist_ok=True)
    shutil.copy2(wine_in, f_wine / "demo_vino_barolo.jpg")
    wine_obj = {
        "wine_name": "Barolo Riserva",
        "producer": "Cantina Bricco delle Vigne",
        "vintage": "2019",
        "appellation": "Barolo DOCG",
        "grape_variety": "Nebbiolo 100%",
        "region_country": "Piemonte — Italia",
        "wine_type": "rosso",
        "alcohol_pct": "14,5% vol",
        "price_eur": "28 €",
        "rating_10": "9/10",
        "pairing": "Brasato al Barolo e formaggi stagionati",
        "tasting_notes": "Sentori netti di viola appassita, ciliegia sotto spirito e liquirizia; tannino elegante e lunga persistenza.",
    }
    _write_json(
        f_wine / "media_meta.json",
        {
            "source_type": "audio_photo_fused",
            "capture_datetime": "2026-12-18 20:45:00",
            "fused_photos": [
                {
                    "filename": "demo_vino_barolo.jpg",
                    "capture_datetime": "2026-12-18 20:46:15",
                    "vision_category": "ETICHETTA_VINO",
                    "vision_title": "Barolo DOCG Riserva 2019 - Cantina Bricco delle Vigne",
                }
            ],
            "wine_entry": wine_obj,
        },
    )
    _write_text(
        f_wine / "trascrizione.txt",
        "================================================================\n"
        "🎙️ TRASCRIZIONE AUDIO SEGRETARIA (EP. 10 DEMO)\n"
        "================================================================\n"
        "📁 File originale : R20261218_204500.mp3\n"
        "⏱️ Durata totale  : 01:45\n"
        "🗣️ Ripartizione parlato:\n"
        "   • Luca : 01:45 (100.0%)\n"
        "================================================================\n\n"
        "[00:02 -> 00:40] Luca: Nota degustazione cena del 18 dicembre: sto assaggiando questo rosso piemontese preso a 28 euro in enoteca.\n"
        "[00:41 -> 01:18] Luca: Al naso spiccano viola appassita, ciliegia matura e una punta di liquirizia. In bocca ha un tannino elegante e morbidissimo, abbinato benissimo con il brasato.\n"
        "[01:19 -> 01:42] Luca: Voto pieno 9 su 10, da ricomprare assolutamente due bottiglie per le feste di Natale.\n\n"
        "================================================================\n"
        "[📸 ALLEGATO VISIVO FUSO AUTOMATICAMENTE — demo_vino_barolo.jpg | Scattata il 2026-12-18 20:46:15]\n"
        "================================================================\n"
        "Categoria: ETICHETTA_VINO\n"
        "Titolo visivo: Barolo DOCG Riserva 2019 - Cantina Bricco delle Vigne\n"
        "Testo OCR:\n"
        "CANTINA BRICCO DELLE VIGNE — BAROLO D.O.C.G. RISERVA 2019\n"
        "Vitigno: Nebbiolo 100% | Piemonte - Italia | 750 ml | 14,5% vol\n",
    )
    _write_json(
        f_wine / "analisi.json",
        {
            "context_type": "MEMO_PERSONALE",
            "title": "Degustazione Barolo Riserva 2019 — Bricco delle Vigne (Voto 9/10)",
            "executive_summary": "Fusione automatica tra la foto dell'etichetta e la nota vocale di degustazione: Barolo DOCG Riserva 2019 di Cantina Bricco delle Vigne (Nebbiolo 100%, 14,5% vol, 28 €), valutato 9/10 in abbinamento al brasato.",
            "tone_and_mood": "Entusiasta / Conviviale",
            "attendees": ["Luca"],
            "context_sections": {
                "riflessione": "Vino eccellente da tenere fisso in cantina per le occasioni speciali.",
                "punti_focali": "Barolo 2019 (28 €), voto 9/10, ricomprare 2 bottiglie.",
            },
            "mindmap_mermaid": "mindmap\n  root((Barolo Riserva 2019))\n    Cantina\n      Bricco delle Vigne\n      Nebbiolo 100%\n    Degustazione\n      Voto 9/10\n      Viola e ciliegia\n      Brasato\n    Azione\n      Ricomprare 2 bottiglie",
            "promises": [],
            "tasks": [{"task": "Ricomprare 2 bottiglie di Barolo Riserva 2019 Bricco delle Vigne", "assignee": "Luca", "priority": "media", "due_date": ""}],
            "shopping_list": [{"item": "Barolo Riserva 2019 Bricco delle Vigne", "quantity": "2 bottiglie", "category": "cantina"}],
            "location_triggers": [],
            "calendar_events": [],
            "credentials": [],
            "tags": ["#vino", "#cantina", "#barolo", "#fusion"],
            "wine_tasting": wine_obj,
            "wine_entry": wine_obj,
            "source_type": "audio_photo_fused",
            "fused_photos": [
                {
                    "filename": "demo_vino_barolo.jpg",
                    "capture_datetime": "2026-12-18 20:46:15",
                    "vision_category": "ETICHETTA_VINO",
                    "vision_title": "Barolo DOCG Riserva 2019",
                }
            ],
        },
    )
    _write_text(f_wine / "appunto.md", "# 🍷 Degustazione Barolo Riserva 2019 (9/10)\n\nFuso automaticamente audio degustazione + foto etichetta.\n")

    # 4. Cartella DEMO Preventivo PDF
    f_pdf = DEMO_ARCHIVE_ROOT / "2026-12-18_DEMO_PREVENTIVO_PDF"
    f_pdf.mkdir(parents=True, exist_ok=True)
    shutil.copy2(pdf_in, f_pdf / "demo_preventivo_fotovoltaico.pdf")
    _write_json(
        f_pdf / "media_meta.json",
        {
            "source_type": "pdf",
            "original_filename": "demo_preventivo_fotovoltaico.pdf",
            "capture_datetime": "2026-12-18 14:15:00",
            "pdf_mode": "native",
            "page_count": 1,
        },
    )
    _write_text(
        f_pdf / "trascrizione.txt",
        "================================================================\n"
        "📄 DOCUMENTO PDF ESTRATTO (Modalità: native | Pagine: 1)\n"
        "================================================================\n"
        "📁 File originale : demo_preventivo_fotovoltaico.pdf\n"
        "🕒 Data documento : 2026-12-18 14:15:00\n"
        "================================================================\n\n"
        "PREVENTIVO IMPIANTO FOTOVOLTAICO 6 kWp + ACCUMULO 10 kWh\n"
        "Fornitore: SolarTech Italia Srl — Rif. OFF-2026-1218\n"
        "- 14 moduli fotovoltaici monocristallini 435 Wp (6,09 kWp)\n"
        "- Inverter ibrido trifase con backup + Batteria accumulo 10 kWh\n"
        "Totale chiavi in mano: EUR 11.400 IVA inclusa\n"
        "Garanzia inverter e batteria: 10 anni — Offerta valida fino al 31/12/2026\n"
        "Referente tecnico: Ing. Marco Rinaldi — Consegna prevista in 3 settimane.\n",
    )
    _write_json(
        f_pdf / "analisi.json",
        {
            "context_type": "MEETING_LAVORO",
            "title": "Preventivo Fotovoltaico 6 kWp + 10 kWh — SolarTech Italia (11.400 €)",
            "executive_summary": "Preventivo SolarTech Italia Srl (rif. OFF-2026-1218) da 11.400 € IVA inclusa chiavi in mano per impianto fotovoltaico 6,09 kWp con batteria 10 kWh e garanzia 10 anni; offerta valida fino al 31 dicembre 2026.",
            "tone_and_mood": "Professionale / Commerciale",
            "attendees": ["Luca", "Ing. Marco Rinaldi"],
            "context_sections": {
                "decisioni_prese": "Valutare il preventivo entro la scadenza del 31/12/2026.",
                "problemi_aperti": "Confrontare il rendimento atteso e i tempi di allaccio (3 settimane).",
                "prossimi_passi": "Sentire l'Ing. Marco Rinaldi per conferma eventuale sopralluogo.",
            },
            "mindmap_mermaid": "mindmap\n  root((Preventivo SolarTech Italia))\n    Specifiche\n      6,09 kWp (14 pannelli)\n      Batteria 10 kWh\n    Costi e Scadenza\n      11.400 euro IVA incl.\n      Valido fino al 31/12/2026\n    Contatto\n      Ing. Marco Rinaldi",
            "promises": [],
            "tasks": [{"task": "Valutare e confermare preventivo fotovoltaico SolarTech Italia (11.400 €)", "assignee": "Luca", "priority": "alta", "due_date": "2026-12-31"}],
            "shopping_list": [],
            "location_triggers": [],
            "calendar_events": [],
            "credentials": [],
            "tags": ["#fotovoltaico", "#preventivi", "#pdf"],
            "source_type": "pdf",
        },
    )
    _write_text(f_pdf / "appunto.md", "# 📄 Preventivo Fotovoltaico SolarTech Italia — € 11.400\n\nEstratto da `demo_preventivo_fotovoltaico.pdf`.\n")

    # 5. Cartella DEMO Testo/Link Telegram
    f_txt = DEMO_ARCHIVE_ROOT / "2026-12-18_DEMO_TG_TESTO_101500"
    f_txt.mkdir(parents=True, exist_ok=True)
    shutil.copy2(txt_in, f_txt / "testo_originale.txt")
    _write_json(
        f_txt / "media_meta.json",
        {
            "source_type": "text_link",
            "original_filename": "TG_TESTO_20261218_101500.txt",
            "capture_datetime": "2026-12-18 10:15:00",
            "urls": ["https://docs.python.org/3/"],
        },
    )
    _write_text(
        f_txt / "trascrizione.txt",
        "================================================================\n"
        "📝 NOTA TESTUALE / LINK WEB TELEGRAM (WHISPER SALTATO)\n"
        "================================================================\n"
        "📁 File originale : TG_TESTO_20261218_101500.txt\n"
        "🕒 Data invio     : 2026-12-18 10:15:00\n"
        "================================================================\n\n"
        "[MESSAGGIO ORIGINALE]\n"
        "Ricordarsi di confrontare il preventivo fotovoltaico SolarTech Italia (11.400 euro) e consultare la documentazione Python.\n",
    )
    _write_json(
        f_txt / "analisi.json",
        {
            "context_type": "MEMO_PERSONALE",
            "title": "Appunto Telegram: Confronto SolarTech & Documentazione Python",
            "executive_summary": "Nota testuale rapida inviata al Bot Telegram (elaborata direttamente da Ollama saltando Whisper) con promemoria sul preventivo fotovoltaico e link alla documentazione Python.",
            "tone_and_mood": "Operativo / Veloce",
            "attendees": ["Luca"],
            "context_sections": {
                "riflessione": "Ingestione testuale istantanea da Telegram senza passare dalla coda audio.",
                "punti_focali": "Confronto preventivo SolarTech 11.400 € e docs Python.",
            },
            "mindmap_mermaid": "mindmap\n  root((Nota Telegram))\n    Whisper Saltato\n      Ingestione Testo\n    Riferimenti\n      SolarTech 11.400\n      Python 3 Docs",
            "promises": [],
            "tasks": [{"task": "Verificare requisiti impianto SolarTech prima della scadenza", "assignee": "Luca", "priority": "media", "due_date": "2026-12-28"}],
            "shopping_list": [],
            "location_triggers": [],
            "calendar_events": [],
            "credentials": [],
            "tags": ["#telegram", "#appunti"],
            "source_type": "text_link",
        },
    )
    _write_text(f_txt / "appunto.md", "# 📝 Appunto Telegram: Confronto SolarTech\n\nElaborato saltando Whisper.\n")

    # 6. Due giornate Diario Giornaliero DEMO (18 e 19 dicembre — zero collisioni reali!)
    j_dir = DEMO_ARCHIVE_ROOT / "_diario_giornaliero"
    j_dir.mkdir(parents=True, exist_ok=True)
    day_18 = {
        "_demo_ep10": True,
        "date": "2026-12-18",
        "timezone": "Europe/Rome",
        "updated_at": "2026-12-18T23:50:12+01:00",
        "calendars_checked": ["Principale (DEMO)", "Famiglia (DEMO)"],
        "google_calendar": [
            {
                "calendar": "Principale (DEMO)",
                "summary": "Sopralluogo preventivo fotovoltaico SolarTech",
                "all_day": False,
                "start": "2026-12-18 14:30",
                "end": "2026-12-18 15:30",
                "location": "Piazza Duomo, Pavia (DEMO)",
                "description": "",
            },
            {
                "calendar": "Famiglia (DEMO)",
                "summary": "Spesa natalizia & cantina",
                "all_day": False,
                "start": "2026-12-18 16:30",
                "end": "2026-12-18 17:30",
                "location": "Coop Stradella",
                "description": "",
            },
        ],
        "home_assistant": {
            "presence": [
                {"state": "home", "from": "00:00", "to": "08:40", "minutes": 520},
                {"state": "not_home", "from": "08:40", "to": "18:15", "minutes": 575},
                {"state": "home", "from": "18:15", "to": "23:59", "minutes": 344},
            ],
            "cities_visited": ["Stradella", "Pavia", "Milano"],
            "stops": [
                {"from": "09:30", "to": "12:15", "minutes": 165, "city": "Milano", "address": "Zona Tortona (Indirizzo Demo)"},
                {"from": "14:20", "to": "15:40", "minutes": 80, "city": "Pavia", "address": "Piazza della Vittoria (Indirizzo Demo)"},
                {"from": "16:30", "to": "17:15", "minutes": 45, "city": "Stradella", "address": "Centro Commerciale Coop (Indirizzo Demo)"},
            ],
            "garmin": {
                "sleep_score": 81,
                "sleep_total_min": 458,
                "sleep_deep_min": 84,
                "sleep_rem_min": 96,
                "sleep_light_min": 278,
                "body_battery_high": 86,
                "body_battery_low": 29,
                "training_readiness": 78,
                "hrv_avg_ms": 48,
                "hrv_status": "balanced",
                "resting_hr_bpm": 53,
                "stress_avg": 26,
                "steps": 11420,
                "distance_km": 8.95,
                "active_kcal": 510,
            },
            "activities": [{"name": "Stradella Camminata Veloce 45 min"}],
            "weather": {"conditions": ["Parzialmente nuvoloso"], "temp_min_c": 3.0, "temp_max_c": 9.0},
        },
        "location_weather": [
            {
                "city": "Milano",
                "country_code": "IT",
                "lat": 45.4642,
                "lon": 9.19,
                "minutes_spent": 165,
                "condition": "Pioggia debole",
                "temp_min_c": 4.2,
                "temp_max_c": 8.6,
                "precipitation_mm": 3.4,
                "wind_max_kmh": 14.5,
                "source": "open-meteo-demo",
            },
            {
                "city": "Stradella",
                "country_code": "IT",
                "lat": 45.0785,
                "lon": 9.3025,
                "minutes_spent": 145,
                "condition": "Prevalentemente sereno",
                "temp_min_c": 2.8,
                "temp_max_c": 9.4,
                "precipitation_mm": 0.0,
                "wind_max_kmh": 9.2,
                "source": "open-meteo-demo",
            },
        ],
    }
    day_19 = {
        "_demo_ep10": True,
        "date": "2026-12-19",
        "timezone": "Europe/Rome",
        "updated_at": "2026-12-19T23:50:10+01:00",
        "calendars_checked": ["Principale (DEMO)", "Famiglia (DEMO)"],
        "google_calendar": [
            {
                "calendar": "Famiglia (DEMO)",
                "summary": "Sagra della Salamella & Vini d'Oltrepo'",
                "all_day": False,
                "start": "2026-12-19 19:30",
                "end": "2026-12-19 23:00",
                "location": "Piazza Castello, Stradella (PV)",
                "description": "",
            }
        ],
        "home_assistant": {
            "presence": [
                {"state": "home", "from": "00:00", "to": "18:55", "minutes": 1135},
                {"state": "not_home", "from": "18:55", "to": "23:20", "minutes": 265},
                {"state": "home", "from": "23:20", "to": "23:59", "minutes": 39},
            ],
            "cities_visited": ["Stradella"],
            "stops": [
                {"from": "19:15", "to": "22:55", "minutes": 220, "city": "Stradella", "address": "Piazza Castello (Indirizzo Demo)"}
            ],
            "garmin": {
                "sleep_score": 84,
                "sleep_total_min": 475,
                "body_battery_high": 91,
                "body_battery_low": 35,
                "training_readiness": 82,
                "hrv_avg_ms": 52,
                "hrv_status": "balanced",
                "resting_hr_bpm": 52,
                "stress_avg": 22,
                "steps": 14850,
                "distance_km": 11.4,
                "active_kcal": 620,
            },
            "activities": [{"name": "Corsa Mattutina Lungo Po 8 km"}],
            "weather": {"conditions": ["Sereno"], "temp_min_c": 1.5, "temp_max_c": 10.2},
        },
        "location_weather": [
            {
                "city": "Stradella",
                "country_code": "IT",
                "lat": 45.0785,
                "lon": 9.3025,
                "minutes_spent": 220,
                "condition": "Sereno",
                "temp_min_c": 1.5,
                "temp_max_c": 10.2,
                "precipitation_mm": 0.0,
                "wind_max_kmh": 7.5,
                "source": "open-meteo-demo",
            }
        ],
    }

    _write_json(j_dir / "2026-12-18.json", day_18)
    _write_text(j_dir / "2026-12-18.md", "# 📅 Diario Giornaliero (DEMO) — 2026-12-18\n\n- Citta: Milano, Pavia, Stradella\n- Meteo Milano: Pioggia debole (4.2..8.6°C, 3.4 mm) | Stradella: Sereno\n- Garmin: 11.420 passi, 8.95 km, sonno 7h38m (score 81)\n")
    _write_json(j_dir / "2026-12-19.json", day_19)
    _write_text(j_dir / "2026-12-19.md", "# 📅 Diario Giornaliero (DEMO) — 2026-12-19\n\n- Evento Famiglia: Sagra della Salamella & Vini d'Oltrepo'\n- Garmin: Corsa 8 km, 14.850 passi, sonno 7h55m (score 84)\n")
    print(f"[+] Asset DEMO Ep. 10 generati in:\n    - {DEMO_INPUT_ROOT}\n    - {DEMO_ARCHIVE_ROOT}")


def is_demo_journal(path_obj):
    if not path_obj.exists():
        return False
    if path_obj.suffix == ".json":
        try:
            data = json.loads(path_obj.read_text(encoding="utf-8"))
            return bool(isinstance(data, dict) and data.get("_demo_ep10") is True)
        except Exception:
            return False
    # Per .md controlliamo il corrispondente .json
    json_twin = path_obj.with_suffix(".json")
    return is_demo_journal(json_twin)


def main():
    parser = argparse.ArgumentParser(description="Installa, genera o rimuove i dati DEMO sicuri per l'Episodio 10.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--genera", action="store_true", help="Rigenera in locale gli asset DEMO dentro copioni/")
    group.add_argument("--installa", action="store_true", help="Copia le 5 cartelle DEMO e i 2 diari DEMO in SegretarIA - Archivio")
    group.add_argument("--installa-input", action="store_true", help="Copia i 5 file grezzi DEMO in SegretarIA - Input per test live")
    group.add_argument("--rimuovi", action="store_true", help="Rimuove SOLO i dati DEMO (mai i dati reali) da Archivio/Input")
    group.add_argument("--stato", action="store_true", help="Verifica lo stato di installazione dei dati DEMO")
    parser.add_argument("--con-rag", action="store_true", help="Con --installa/--rimuovi, aggiorna anche l'indice RAG")
    args = parser.parse_args()

    if args.genera:
        generate_demo_assets()
        return

    arch = resolve_archive_dir()
    print(f"[*] Archivio individuato: {arch}")

    if args.stato:
        for name in DEMO_FOLDERS:
            print(f"  - {name}: {'PRESENTE' if (arch / name).exists() else 'assente'}")
        for d in DEMO_JOURNAL_DATES:
            jf = arch / "_diario_giornaliero" / f"{d}.json"
            tag = "PRESENTE (DEMO)" if is_demo_journal(jf) else ("PRESENTE (REALE — protetto)" if jf.exists() else "assente")
            print(f"  - _diario_giornaliero/{d}.json: {tag}")
        return

    if args.installa_input:
        inp = resolve_input_dir()
        for fn in DEMO_INPUT_FILENAMES:
            src = DEMO_INPUT_ROOT / fn
            if src.exists():
                shutil.copy2(src, inp / fn)
                print(f"[+] Copiato in Input: {fn}")
        return

    if args.installa:
        if not DEMO_ARCHIVE_ROOT.exists():
            generate_demo_assets()
        for name in DEMO_FOLDERS:
            src = DEMO_ARCHIVE_ROOT / name
            dst = arch / name
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
            print(f"[+] Installata cartella demo: {name}")

        j_dst_dir = arch / "_diario_giornaliero"
        j_dst_dir.mkdir(parents=True, exist_ok=True)
        for d in DEMO_JOURNAL_DATES:
            src_j = DEMO_ARCHIVE_ROOT / "_diario_giornaliero" / f"{d}.json"
            src_m = DEMO_ARCHIVE_ROOT / "_diario_giornaliero" / f"{d}.md"
            dst_j = j_dst_dir / f"{d}.json"
            dst_m = j_dst_dir / f"{d}.md"
            if dst_j.exists() and not is_demo_journal(dst_j):
                print(f"[!] PROTETTO: {dst_j.name} contiene dati reali, non sovrascritto!")
                continue
            shutil.copy2(src_j, dst_j)
            shutil.copy2(src_m, dst_m)
            print(f"[+] Installato diario demo: {d}")

    if args.rimuovi:
        for name in DEMO_FOLDERS:
            dst = arch / name
            if dst.exists():
                shutil.rmtree(dst)
                print(f"[-] Rimossa cartella demo: {name}")
        j_dst_dir = arch / "_diario_giornaliero"
        for d in DEMO_JOURNAL_DATES:
            dst_j = j_dst_dir / f"{d}.json"
            dst_m = j_dst_dir / f"{d}.md"
            if is_demo_journal(dst_j):
                dst_j.unlink(missing_ok=True)
                dst_m.unlink(missing_ok=True)
                print(f"[-] Rimosso diario demo: {d}")
            elif dst_j.exists():
                print(f"[=] Diario {d} e' reale: lasciato intatto!")

        try:
            inp = resolve_input_dir()
            for fn in DEMO_INPUT_FILENAMES:
                fp = inp / fn
                if fp.exists():
                    fp.unlink()
                    print(f"[-] Rimosso da Input: {fn}")
        except FileNotFoundError:
            pass

    if args.con_rag:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import segretaria_rag as srag
            rep = srag.build_rag_index(archive_dir=arch)
            print(f"[+] Indice RAG riallineato ({rep['doc_count']} chunk).")
        except Exception as exc:
            print(f"[!] Impossibile aggiornare indice RAG: {exc}")


if __name__ == "__main__":
    main()
