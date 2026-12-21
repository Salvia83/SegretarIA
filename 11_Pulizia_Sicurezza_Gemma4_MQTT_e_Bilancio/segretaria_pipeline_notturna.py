#!/usr/bin/env python3
"""
SegretarIA - Orchestratore Notturno Unificato (Episodio 7)
Esegue in sequenza dentro LXC 100 (segretaria-worker):
  1. Attende che Syncthing riceva eventuali file in ingresso in 1_Input.
  2. Trascrive e diarizza tutti gli audio in coda in 1_Input tramite WhisperX (segretaria_env).
  3. Analizza con Ollama (qwen2.5:7b) ogni trascrizione in 2_Archivio priva di analisi.json / appunto.md.
  4. Attende il completamento al 100% della sincronizzazione Syncthing verso i nodi attivi
     + un margine di sicurezza (default: 300 secondi / 5 minuti) prima dello spegnimento dell'host.
"""

import os
import re
import sys
import time
import json
import shutil
import argparse
import subprocess
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime

try:
    import segretaria_ollama_router as ollama_router
except ImportError:
    ollama_router = None

try:
    import segretaria_context_linker as context_linker
except ImportError:
    context_linker = None

_REC_TS_RE = re.compile(r"(?:^|_)R(\d{8})_(\d{6})(?:$|[._])")

INPUT_DIR = Path("/root/SegretarIA/1_Input")
ARCHIVE_DIR = Path("/root/SegretarIA/2_Archivio")
WHISPER_PYTHON = Path("/root/segretaria_env/bin/python3")
WHISPER_SCRIPT = Path("/root/SegretarIA/scripts/segretaria_transcribe_diarize.py")
VISION_SCRIPT = Path("/root/SegretarIA/scripts/segretaria_vision_ingest.py")
OLLAMA_SCRIPT = Path("/root/SegretarIA/scripts/segretaria_extract_ollama.py")
RAG_SCRIPT = Path("/root/SegretarIA/scripts/segretaria_rag.py")
SYNCTHING_CONFIG = Path("/root/.config/syncthing/config.xml")
SYNCTHING_URL = "http://127.0.0.1:8384"
LOG_FILE = Path("/var/log/segretaria_notte.log")

AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".opus", ".m4a", ".flac", ".aac", ".wma")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif")
PDF_EXTENSIONS = (".pdf",)


def log(msg):
    """Stampa a video e salva nel file di log con timestamp locale."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load_syncthing_config(config_path=SYNCTHING_CONFIG):
    """Legge API key e ID cartelle da config.xml di Syncthing."""
    if not config_path.exists():
        return None, {}
    tree = ET.parse(config_path)
    root = tree.getroot()
    apikey = root.findtext("./gui/apikey")
    folders = {}
    for elem in root.findall("./folder"):
        fid = elem.attrib.get("id", "").strip()
        label = elem.attrib.get("label", fid).strip()
        if fid:
            folders[fid] = label or fid
    return apikey, folders


def syncthing_get(endpoint, apikey, timeout=5):
    """Esegue una richiesta GET autenticata alle REST API locali di Syncthing."""
    req = urllib.request.Request(
        f"{SYNCTHING_URL}{endpoint}",
        headers={"X-API-Key": apikey},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def has_syncthing_temp_files(*dirs):
    """Controlla se ci sono file temporanei di trasferimento Syncthing in corso."""
    for base in dirs:
        if not base.exists():
            continue
        for p in base.rglob("*.tmp"):
            if ".syncthing" in p.name or "~syncthing~" in p.name:
                return True
    return False


def wait_for_syncthing(phase_label, max_wait_sec=900, grace_sec=300):
    """Attende che Syncthing completi il trasferimento verso i peer connessi e poi aspetta il margine."""
    apikey, folders = load_syncthing_config()
    if not apikey or not folders:
        log(f"[!] ({phase_label}) Configurazione Syncthing non trovata: attendo {grace_sec}s fissi.")
        if grace_sec > 0:
            time.sleep(grace_sec)
        return

    log(f"[*] ({phase_label}) Verifica sincronizzazione Syncthing ({len(folders)} cartelle)...")
    start = time.time()
    while True:
        elapsed = time.time() - start
        if elapsed > max_wait_sec:
            log(f"[!] ({phase_label}) Timeout attesa Syncthing dopo {max_wait_sec}s, procedo comunque.")
            break

        try:
            if has_syncthing_temp_files(INPUT_DIR, ARCHIVE_DIR):
                log(f"[*] ({phase_label}) Trasferimento temporaneo Syncthing in corso, attendo 10s...")
                time.sleep(10)
                continue

            status_data = syncthing_get("/rest/system/status", apikey)
            my_id = status_data.get("myID", "")
            conns_data = syncthing_get("/rest/system/connections", apikey).get("connections", {})
            connected_peers = [
                dev_id for dev_id, info in conns_data.items()
                if dev_id != my_id and info.get("connected")
            ]

            all_synced = True
            pending_notes = []

            for fid, label in folders.items():
                db_stat = syncthing_get(f"/rest/db/status?folder={urllib.parse.quote(fid)}", apikey)
                state = db_stat.get("state", "unknown")
                need_bytes = db_stat.get("needBytes", 0)
                if state != "idle" or need_bytes > 0:
                    all_synced = False
                    pending_notes.append(f"{label}: state={state}, need={need_bytes}B")
                    continue

                for peer in connected_peers:
                    comp = syncthing_get(
                        f"/rest/db/completion?folder={urllib.parse.quote(fid)}&device={urllib.parse.quote(peer)}",
                        apikey,
                    )
                    pct = comp.get("completion", 100)
                    p_need = comp.get("needBytes", 0)
                    if pct < 100 or p_need > 0:
                        all_synced = False
                        pending_notes.append(f"{label}->{peer[:7]}: {pct}% ({p_need}B)")

            if all_synced:
                log(
                    f"[+] ({phase_label}) Syncthing allineato (peer online: {len(connected_peers)}). "
                    f"Attesa di sicurezza: {grace_sec}s..."
                )
                break

            log(f"[*] ({phase_label}) Sync ancora in corso ({'; '.join(pending_notes)}). Attendo 10s...")
        except Exception as exc:
            log(f"[!] ({phase_label}) Syncthing API non ancora pronta ({exc}), riprovo tra 10s...")

        time.sleep(10)

    if grace_sec > 0:
        time.sleep(grace_sec)
        log(f"[+] ({phase_label}) Attesa di sicurezza ({grace_sec}s) completata.")


def find_pending_inputs(input_dir=INPUT_DIR):
    """Trova tutti i file audio reali in attesa in 1_Input (esclusi voci_note e file nascosti/temp)."""
    if not input_dir.exists():
        return []
    files = []
    for p in sorted(input_dir.iterdir()):
        if not p.is_file():
            continue
        if p.name.startswith(".") or ".syncthing" in p.name or p.name.endswith(".tmp"):
            continue
        if p.suffix.lower() in AUDIO_EXTENSIONS:
            files.append(p)
    return files


def quarantine_corrupt_audio_inputs(input_dir=INPUT_DIR, dry_run=False):
    """Sposta file audio vuoti (0 byte) o troncati/corrotti (< 1 KB e ffprobe KO) in 1_Input/_scarti."""
    quarantined = []
    pending = find_pending_inputs(input_dir=input_dir)
    if not pending:
        return quarantined

    scarti_dir = Path(input_dir) / "_scarti"
    ffprobe_bin = shutil.which("ffprobe")

    for audio in pending:
        reason = ""
        try:
            sz = audio.stat().st_size
        except OSError:
            continue

        if sz == 0:
            reason = "File audio vuoto (0 byte)"
        elif sz < 1024 and ffprobe_bin:
            proc = subprocess.run(
                [ffprobe_bin, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1", str(audio)],
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                reason = f"File audio corrotto/troncato ({sz} byte, ffprobe exit={proc.returncode})"

        if not reason:
            continue

        quarantined.append({"file": audio.name, "size": sz, "reason": reason})
        if dry_run:
            log(f"    [DRY-RUN] Metterei in quarantena in _scarti/: {audio.name} ({reason})")
            continue

        scarti_dir.mkdir(parents=True, exist_ok=True)
        dst = scarti_dir / audio.name
        if dst.exists():
            dst = scarti_dir / f"{audio.stem}_{int(time.time())}{audio.suffix}"
        shutil.move(str(audio), str(dst))
        reason_file = dst.with_name(f"{dst.name}.motivo.txt")
        reason_file.write_text(
            f"Data quarantena: {datetime.now().isoformat(timespec='seconds')}\n"
            f"File originale : {audio.name}\n"
            f"Dimensione     : {sz} byte\n"
            f"Motivo         : {reason}\n",
            encoding="utf-8",
        )
        log(f"[!] Quarantena in _scarti/: {audio.name} -> {dst.name} ({reason})")

    return quarantined


def find_pending_non_audio_inputs(input_dir=INPUT_DIR):
    """Trova immagini, PDF e TG_TESTO_*.txt in attesa in 1_Input (esclusi TG_FOTO_*_nota.txt e temp)."""
    if not input_dir.exists():
        return []
    files = []
    for p in sorted(input_dir.iterdir()):
        if not p.is_file():
            continue
        if p.name.startswith(".") or ".syncthing" in p.name or p.name.endswith(".tmp"):
            continue
        if p.name.startswith("TG_FOTO_") and p.name.endswith("_nota.txt"):
            continue
        low_ext = p.suffix.lower()
        if low_ext in IMAGE_EXTENSIONS or low_ext in PDF_EXTENSIONS or (p.name.startswith("TG_TESTO_") and low_ext == ".txt"):
            files.append(p)
    return files


def _recording_sort_key(txt_path):
    """Ordina le trascrizioni per data/ora reale di registrazione (per continuità tra spezzoni)."""
    folder_name = txt_path.parent.name
    m = _REC_TS_RE.search(folder_name)
    if m:
        try:
            return (datetime.strptime(f"{m.group(1)}{m.group(2)}", "%Y%m%d%H%M%S"), folder_name)
        except ValueError:
            pass
    return (datetime.max, folder_name)


def find_pending_extractions(archive_dir=ARCHIVE_DIR):
    """Trova ogni trascrizione.txt in 2_Archivio che non ha ancora analisi.json o appunto.md."""
    if not archive_dir.exists():
        return []
    pending = []
    for txt in archive_dir.glob("*/trascrizione.txt"):
        folder = txt.parent
        if folder.name.startswith((".", "_")):
            continue
        if not (folder / "analisi.json").exists() or not (folder / "appunto.md").exists():
            pending.append(txt)
    pending.sort(key=_recording_sort_key)
    return pending


def run_step(cmd, label):
    """Esegue uno step della pipeline trasmettendo l'output in tempo reale."""
    log(f"[>] Avvio {label}: {' '.join(cmd)}")
    t0 = time.time()
    proc = subprocess.run(cmd)
    elapsed = time.time() - t0
    if proc.returncode != 0:
        log(f"[-] ERRORE in {label} (exit code {proc.returncode}) dopo {elapsed:.1f}s")
        return False
    log(f"[+] Completato {label} in {elapsed:.1f}s")
    return True


def main():
    parser = argparse.ArgumentParser(description="SegretarIA - Pipeline Notturna Unificata LXC 100")
    parser.add_argument("--dry-run", action="store_true", help="Mostra cosa verrebbe elaborato senza eseguire")
    parser.add_argument("--pre-wait", type=int, default=300, help="Secondi di attesa iniziale sync in ingresso (default: 300s = 5 min)")
    parser.add_argument("--step-pause", type=int, default=15, help="Secondi di pausa tra uno step/file e il successivo (default: 15s)")
    parser.add_argument("--grace-seconds", type=int, default=300, help="Secondi extra di attesa prima dello spegnimento (default: 300s = 5 min)")
    parser.add_argument("--skip-sync-wait", action="store_true", help="Salta l'attesa Syncthing")
    parser.add_argument("--ignore-ha-pause", action="store_true", help="Ignora l'interruttore di pausa notturna su Home Assistant")
    parser.add_argument("--use-router", dest="use_router", action="store_true", help="Usa il router Ollama a scalare (Trooper -> Dell)")
    parser.add_argument("--no-router", dest="use_router", action="store_false", help="Disabilita il router remoto e usa Ollama locale")
    parser.set_defaults(use_router=True)
    args = parser.parse_args()

    router_active = bool(args.use_router and ollama_router is not None)
    used_remote_endpoints = set()

    def _pick_endpoint():
        if not router_active:
            return {
                "name": "Dell",
                "host": os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
                "model": os.environ.get("OLLAMA_MODEL", "gemma4:26b"),
                "role": "local",
                "keep_alive": os.environ.get("OLLAMA_KEEP_ALIVE", "0"),
            }
        return ollama_router.select_best_endpoint()

    log("=================================================================")
    log("🌙 SEGRETARIA - AVVIO PIPELINE NOTTURNA AUTOMATICA (LXC 100)")
    log("=================================================================")
    if router_active:
        log("[*] Router Ollama a scalare attivo (priorita' qualita': Trooper -> Dell).")

    # Controllo interruttore permanente Pausa Elaborazione Notturna su Home Assistant
    if not args.ignore_ha_pause and ollama_router is not None:
        paused, pause_entity, pause_reason = ollama_router.is_ha_night_pause_enabled()
        if paused:
            pause_wait = max(0, int(args.grace_seconds))
            if args.dry_run:
                log(
                    f"[DRY-RUN] ⏸️ Pausa notturna attiva ({pause_reason}): "
                    f"salterei tutte le elaborazioni e attenderei {pause_wait}s prima dello spegnimento."
                )
            else:
                log(f"⏸️ Pausa Elaborazione Notturna ATTIVA su Home Assistant ({pause_entity}=on).")
                log(
                    f"[*] Nessuna elaborazione verra' avviata. "
                    f"Attesa di sicurezza di {pause_wait}s prima dello spegnimento automatico..."
                )
                remaining = pause_wait
                while remaining > 0:
                    step = min(10, remaining)
                    time.sleep(step)
                    remaining -= step
                log("🏁 PAUSA NOTTURNA COMPLETATA (nessun file elaborato).")
                return
        else:
            log(f"[*] Controllo Pausa Notturna HA: non attiva ({pause_reason}).")

    if not args.skip_sync_wait and not args.dry_run:
        wait_for_syncthing("INGRESSO", max_wait_sec=600, grace_sec=args.pre_wait)

    # 0. Quarantena preventiva file audio a 0 byte o corrotti (Episodio 11)
    q_res = quarantine_corrupt_audio_inputs(input_dir=INPUT_DIR, dry_run=args.dry_run)
    if q_res:
        log(f"[*] Quarantena audio corrotti: {len(q_res)} file spostati/rilevati in _scarti.")

    # 1. Coda Audio -> Whisper CUDA su Trooper (se disponibile) con fallback su Dell CPU (Episodio 6+)
    pending_audio = find_pending_inputs()
    log(f"[*] Audio nuovi trovati in 1_Input: {len(pending_audio)}")
    for audio in pending_audio:
        if args.dry_run:
            log(f"    [DRY-RUN] Trascriverei: {audio}")
            continue
        if not WHISPER_SCRIPT.exists():
            log(f"[-] Script Whisper mancante ({WHISPER_SCRIPT})")
            break
        ep = _pick_endpoint() if router_active else {"role": "local", "whisper_available": False}
        used_remote_whisper = False
        if ep.get("role") == "remote" and ep.get("whisper_available"):
            remote_cmd = [
                sys.executable,
                str(WHISPER_SCRIPT),
                "--remote-host",
                ep["host"],
                "--no-open",
                str(audio),
            ]
            ok = run_step(remote_cmd, f"Whisper CUDA ({audio.name}) [{ep['name']}:whisper-large-v3-cuda]")
            if ok:
                used_remote_whisper = True
            else:
                log(f"[!] Whisper remoto su {ep['name']} fallito per {audio.name}: failover su Dell CPU locale...")

        if not used_remote_whisper:
            if not WHISPER_PYTHON.exists():
                log(f"[-] Ambiente Whisper locale mancante ({WHISPER_PYTHON})")
                break
            run_step([str(WHISPER_PYTHON), str(WHISPER_SCRIPT), str(audio)], f"Whisper ({audio.name}) [Dell:CPU]")

        if args.step_pause > 0:
            log(f"[*] Pausa tecnica {args.step_pause}s per chiusura processi e flush su disco...")
            time.sleep(args.step_pause)

    # 2. Coda Immagini, PDF e Testi Telegram -> Vision/OCR & Retro-Matching (Episodio 10 + 11)
    pending_non_audio = find_pending_non_audio_inputs()
    log(f"[*] Immagini, PDF e Testi Telegram in 1_Input: {len(pending_non_audio)}")
    for item in pending_non_audio:
        if args.dry_run:
            log(f"    [DRY-RUN] Elaborerei Vision/PDF/Testo: {item}")
            continue
        if not VISION_SCRIPT.exists():
            log(f"[-] Script Vision mancante: {VISION_SCRIPT}")
            break
        ep = _pick_endpoint()
        cmd = [
            sys.executable,
            str(VISION_SCRIPT),
            "--input-dir", str(INPUT_DIR),
            "--archive-dir", str(ARCHIVE_DIR),
            "--host", ep["host"],
            "--vision-model", ep["model"],
            "--keep-alive", str(ep["keep_alive"]),
            "--file", str(item),
        ]
        ok = run_step(cmd, f"Vision/PDF/Testo ({item.name}) [{ep['name']}:{ep['model']}]")
        if ok and ep["role"] == "remote":
            used_remote_endpoints.add((ep["host"], ep["model"]))
        elif not ok and ep["role"] == "remote":
            log(f"[!] Nodo remoto {ep['name']} fallito su {item.name}: failover su Dell locale...")
            fallback_cmd = [
                sys.executable,
                str(VISION_SCRIPT),
                "--input-dir", str(INPUT_DIR),
                "--archive-dir", str(ARCHIVE_DIR),
                "--host", "http://127.0.0.1:11434",
                "--vision-model", "gemma4:26b",
                "--keep-alive", "0",
                "--file", str(item),
            ]
            run_step(fallback_cmd, f"Vision/PDF/Testo ({item.name}) [Fallback Dell:gemma4:26b]")
        if args.step_pause > 0:
            log(f"[*] Pausa tecnica {args.step_pause}s per raffreddamento e rilascio RAM...")
            time.sleep(args.step_pause)

    # 3. Fusione Retroattiva Audio + Foto su 2_Archivio (Episodio 10)
    if VISION_SCRIPT.exists():
        if args.dry_run:
            log("    [DRY-RUN] Controllerei fusione retroattiva Audio+Foto su 2_Archivio")
        else:
            run_step(
                [sys.executable, str(VISION_SCRIPT), "--archive-dir", str(ARCHIVE_DIR), "--fuse-archive"],
                "Retro-Matching Audio+Foto",
            )

    # 3.5 Aggancio Premesse / Note di Contesto a Posteriori (Telegram, Vocale, Registratore)
    if context_linker is not None:
        ctx_res = context_linker.link_context_notes(ARCHIVE_DIR, dry_run=args.dry_run)
        if ctx_res.get("detected"):
            prefix = "[DRY-RUN] " if args.dry_run else ""
            log(
                f"[*] {prefix}Note di contesto a posteriori: {ctx_res['detected']} rilevate, "
                f"{len(ctx_res['linked'])} collegate, {len(ctx_res['skipped'])} saltate."
            )
            for lnk in ctx_res.get("linked", []):
                log(
                    f"    {prefix}[+] {lnk['note_folder']} -> {', '.join(lnk['targets'])} "
                    f"({lnk['reason']}; rielabora={len(lnk.get('requeued', []))})"
                )
            for sk in ctx_res.get("skipped", []):
                log(f"    [!] Contesto non agganciato ({sk['note_folder']}): {sk['reason']}")

    # 4. Coda Trascrizioni -> Ollama Structured Output (Episodio 7 + 9 + 10 + 11)
    pending_txt = find_pending_extractions()
    log(f"[*] Trascrizioni in 2_Archivio senza analisi Ollama: {len(pending_txt)}")
    for txt in pending_txt:
        if args.dry_run:
            log(f"    [DRY-RUN] Analizzerei con Ollama: {txt}")
            continue
        if not OLLAMA_SCRIPT.exists():
            log(f"[-] Script Ollama mancante: {OLLAMA_SCRIPT}")
            break
        ep = _pick_endpoint()
        cmd = [
            sys.executable,
            str(OLLAMA_SCRIPT),
            str(txt),
            "--host", ep["host"],
            "--model", ep["model"],
            "--keep-alive", str(ep["keep_alive"]),
        ]
        ok = run_step(cmd, f"Ollama ({txt.parent.name}) [{ep['name']}:{ep['model']}]")
        if ok and ep["role"] == "remote":
            used_remote_endpoints.add((ep["host"], ep["model"]))
        elif not ok and ep["role"] == "remote":
            log(f"[!] Nodo remoto {ep['name']} fallito su {txt.parent.name}: failover su Dell locale...")
            fallback_cmd = [
                sys.executable,
                str(OLLAMA_SCRIPT),
                str(txt),
                "--host", "http://127.0.0.1:11434",
                "--model", "gemma4:26b",
                "--keep-alive", "0",
            ]
            run_step(fallback_cmd, f"Ollama ({txt.parent.name}) [Fallback Dell:gemma4:26b]")
        if args.step_pause > 0:
            log(f"[*] Pausa tecnica {args.step_pause}s per raffreddamento e rilascio memoria...")
            time.sleep(args.step_pause)

    # Scarica eventuali modelli remoti usati durante il batch (es. Trooper VRAM)
    if ollama_router is not None and used_remote_endpoints:
        for r_host, r_model in sorted(used_remote_endpoints):
            if ollama_router.unload_endpoint(r_host, r_model):
                log(f"[+] Scaricato modello remoto {r_model} su {r_host} (keep_alive=0).")

    # 5. Aggiornamento Indice RAG "Chat col Passato" (Episodio 10)
    if RAG_SCRIPT.exists():
        if args.dry_run:
            log("    [DRY-RUN] Aggiornerei indice RAG in 2_Archivio/_rag_index/")
        else:
            run_step(
                [sys.executable, str(RAG_SCRIPT), "--archive-dir", str(ARCHIVE_DIR), "--build-index"],
                "Indice RAG",
            )

    # 6. Attesa completamento Syncthing + margine sicurezza pre-spegnimento
    if not args.skip_sync_wait and not args.dry_run:
        wait_for_syncthing("USCITA PRE-SPEGNIMENTO", max_wait_sec=900, grace_sec=args.grace_seconds)

    log("🏁 PIPELINE NOTTURNA COMPLETATA CON SUCCESSO.")


if __name__ == "__main__":
    main()
