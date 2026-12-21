#!/usr/bin/env python3
"""Daemon di telemetria hardware, pipeline SegretarIA e controlli MQTT per Home Assistant.

Eseguito su Proxmox VE host (Dell OptiPlex 3080 Micro - 192.168.188.77).
Pubblica entità MQTT Auto-Discovery su Mosquitto (Home Assistant Francia):
  - Sensori hardware live (disponibilità legata al LWT online/offline)
  - Sensori riepilogo pipeline & stato NVMe (retained, visibili anche a PC spento)
  - Switch Blocca Auto-Spegnimento (/run/segretaria-no-shutdown) e pulsante Spegni Dell
"""

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import paho.mqtt.client as mqtt

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("dell_segretaria_mqtt")

# --- Configurazione da variabili d'ambiente ---
MQTT_HOST = os.environ.get("MQTT_HOST", "192.168.188.107")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USER = os.environ.get("MQTT_USER", "italiani")
MQTT_PASS = os.environ.get("MQTT_PASS", "")

LIVE_INTERVAL = int(os.environ.get("LIVE_INTERVAL", "15"))
PIPELINE_INTERVAL = int(os.environ.get("PIPELINE_INTERVAL", "60"))
SMART_INTERVAL = int(os.environ.get("SMART_INTERVAL", "1800"))

STATE_FILE = Path(os.environ.get("STATE_FILE", "/var/lib/segretaria-ha-mqtt/state.json"))
MAINT_FLAG = Path(os.environ.get("MAINT_FLAG", "/run/segretaria-no-shutdown"))

LXC_ID = os.environ.get("LXC_ID", "100")
HOST_LOG = Path("/var/log/segretaria_notte_host.log")

BASE_TOPIC = "dell_segretaria"
AVAIL_TOPIC = f"{BASE_TOPIC}/availability"
LIVE_TOPIC = f"{BASE_TOPIC}/live"
SUMMARY_TOPIC = f"{BASE_TOPIC}/summary"
MAINT_STATE_TOPIC = f"{BASE_TOPIC}/maintenance/state"
MAINT_CMD_TOPIC = f"{BASE_TOPIC}/maintenance/set"
POWEROFF_CMD_TOPIC = f"{BASE_TOPIC}/command/poweroff"

DEVICE_INFO = {
    "identifiers": ["dell_segretaria_optiplex3080"],
    "name": "Dell SegretarIA",
    "manufacturer": "Dell / Proxmox VE",
    "model": "OptiPlex 3080 Micro (i3-10105T)",
}

_TS_RE = re.compile(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}):\d{2}\]")

# --- Eventi e stato condiviso ---
stop_event = threading.Event()
poweroff_event = threading.Event()
wakeup_event = threading.Event()
connected_event = threading.Event()


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def get_hwmon_metrics() -> dict:
    """Risolve dinamicamente i dispositivi hwmon (coretemp, nvme, dell_smm) senza indici fissi."""
    result = {"cpu_temp": None, "nvme_temp": None, "fan_rpm": None}
    hwmon_root = Path("/sys/class/hwmon")
    if not hwmon_root.exists():
        return result

    for dev in sorted(hwmon_root.iterdir()):
        name = _read_text(dev / "name")
        if not name:
            continue

        if name == "coretemp" and result["cpu_temp"] is None:
            result["cpu_temp"] = _read_labeled_temp(dev, "Package id 0")

        elif name == "nvme" and result["nvme_temp"] is None:
            result["nvme_temp"] = _read_labeled_temp(dev, "Composite")

        elif name == "dell_smm" and result["fan_rpm"] is None:
            raw_fan = _read_text(dev / "fan1_input")
            if raw_fan is not None:
                try:
                    result["fan_rpm"] = int(raw_fan)
                except ValueError:
                    pass

    return result


def _read_labeled_temp(dev: Path, target_label: str) -> float | None:
    """Cerca il sensore con label corrispondente, con fallback su temp1_input."""
    fallback = dev / "temp1_input"
    chosen = None
    for label_file in sorted(dev.glob("temp*_label")):
        label = _read_text(label_file)
        if label == target_label:
            input_file = dev / label_file.name.replace("_label", "_input")
            if input_file.exists():
                chosen = input_file
                break
    if chosen is None and fallback.exists():
        chosen = fallback
    if chosen is None:
        return None
    raw = _read_text(chosen)
    if raw is None:
        return None
    try:
        return round(int(raw) / 1000.0, 1)
    except ValueError:
        return None


def read_cpu_stat() -> tuple[int, int] | None:
    """Legge (idle_ticks, total_ticks) dalla prima riga di /proc/stat."""
    line = None
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            line = f.readline().strip()
    except OSError:
        return None
    if not line or not line.startswith("cpu "):
        return None
    parts = [int(x) for x in line.split()[1:]]
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
    total = sum(parts)
    return idle, total


def get_memory_metrics() -> tuple[float | None, float | None, float | None]:
    """Restituisce (ram_pct, ram_used_gb, ram_total_gb) da /proc/meminfo."""
    mem_total_kb = None
    mem_avail_kb = None
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_total_kb = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_avail_kb = int(line.split()[1])
                if mem_total_kb is not None and mem_avail_kb is not None:
                    break
    except (OSError, ValueError):
        return None, None, None

    if not mem_total_kb or mem_avail_kb is None:
        return None, None, None

    used_kb = max(0, mem_total_kb - mem_avail_kb)
    ram_pct = round((used_kb / mem_total_kb) * 100.0, 1)
    ram_used_gb = round(used_kb / (1024 * 1024), 2)
    ram_total_gb = round(mem_total_kb / (1024 * 1024), 2)
    return ram_pct, ram_used_gb, ram_total_gb


def get_disk_pct() -> float | None:
    try:
        usage = shutil.disk_usage("/")
        return round((usage.used / usage.total) * 100.0, 1)
    except OSError:
        return None


def get_uptime_human() -> str | None:
    raw = _read_text(Path("/proc/uptime"))
    if not raw:
        return None
    try:
        seconds = int(float(raw.split()[0]))
    except (ValueError, IndexError):
        return None
    minutes = seconds // 60
    hours = minutes // 60
    days = hours // 24
    if days >= 1:
        return f"{days}d {hours % 24}h"
    if hours >= 1:
        return f"{hours}h {minutes % 60}m"
    return f"{minutes}m"


def get_lxc_worker_status() -> str:
    try:
        res = subprocess.run(
            ["/usr/sbin/pct", "status", LXC_ID],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return "ON" if "status: running" in res.stdout else "OFF"
    except Exception:
        return "OFF"


def _extract_cli_arg(tokens: list[str], *flags: str) -> str | None:
    """Estrae il valore di uno flag CLI (`--flag val` o `--flag=val`) da cmdline."""
    for i, tok in enumerate(tokens):
        for fl in flags:
            if tok == fl and i + 1 < len(tokens):
                return tokens[i + 1].strip() or None
            if tok.startswith(f"{fl}="):
                return tok.split("=", 1)[1].strip() or None
    return None


def _node_from_host(host: str | None) -> str:
    """Converte un URL Ollama nel nome nodo leggibile."""
    if not host:
        return "Dell"
    low = host.lower()
    if "127.0.0.1" in low or "localhost" in low:
        return "Dell"
    if "192.168.188.115" in low:
        return "Trooper"
    parsed = urllib.parse.urlsplit(host if "://" in host else f"http://{host}")
    return parsed.hostname or host


def get_pipeline_live_detail() -> tuple[str, str | None]:
    """Scansiona /proc/[0-9]*/cmdline sull'host e restituisce (stato_pipeline, nodo_attivo)."""
    proc_tokens: list[tuple[str, list[str]]] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        cmd_path = entry / "cmdline"
        try:
            raw = cmd_path.read_bytes()
            if raw:
                tokens = [t.decode("utf-8", errors="replace") for t in raw.split(b"\x00") if t]
                if tokens:
                    proc_tokens.append((" ".join(tokens), tokens))
        except OSError:
            continue

    for joined, tokens in proc_tokens:
        if "segretaria_transcribe_diarize.py" in joined:
            rhost = _extract_cli_arg(tokens, "--remote-host")
            if rhost:
                node = _node_from_host(rhost)
                return f"Trascrizione Whisper ({node})", f"{node} (whisper-large-v3-cuda) — In corso"
            return "Trascrizione Whisper (Dell)", None
    for joined, tokens in proc_tokens:
        if "segretaria_vision_ingest.py" in joined:
            node = _node_from_host(_extract_cli_arg(tokens, "--host"))
            model = _extract_cli_arg(tokens, "--vision-model", "--model") or (
                "nemotron-3.5-super" if node == "Trooper" else "gemma4:26b"
            )
            return f"Vision OCR ({node})", f"{node} ({model}) — In corso"
    for joined, tokens in proc_tokens:
        if "segretaria_extract_ollama.py" in joined:
            node = _node_from_host(_extract_cli_arg(tokens, "--host"))
            model = _extract_cli_arg(tokens, "--model") or (
                "nemotron-3.5-super" if node == "Trooper" else "gemma4:26b"
            )
            return f"Analisi Ollama ({node})", f"{node} ({model}) — In corso"
    for joined, _ in proc_tokens:
        if "segretaria_rag.py" in joined:
            return "Indice RAG", None
    for joined, _ in proc_tokens:
        if "segretaria_pipeline_notturna.py" in joined:
            return "Sync Syncthing", None
    for joined, _ in proc_tokens:
        if "segretaria_notte_host.sh" in joined:
            return "Avvio Pipeline", None
    return "In Attesa (Idle)", None


def get_pipeline_live_status() -> str:
    """Compatibilita': restituisce il solo stato testuale live della pipeline."""
    return get_pipeline_live_detail()[0]


def get_host_last_completed() -> str | None:
    if not HOST_LOG.exists():
        return None
    last_ts = None
    try:
        with HOST_LOG.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if "completati." in line or "Completato" in line:
                    m = _TS_RE.search(line)
                    if m:
                        last_ts = m.group(1)
    except OSError:
        return None
    return last_ts


def get_lxc_pipeline_stats() -> dict:
    """Interroga LXC 100 in una singola chiamata per code 1_Input/Ollama, archivio e log LXC."""
    py_snippet = """
import json, re
from pathlib import Path

audio_exts = {'.mp3', '.wav', '.ogg', '.opus', '.m4a', '.flac', '.aac', '.wma'}
image_exts = {'.jpg', '.jpeg', '.png', '.webp', '.heic', '.heif', '.gif', '.bmp', '.tif', '.tiff'}
pdf_exts = {'.pdf'}
text_exts = {'.txt', '.md'}
skip_names = {'thumbs.db', 'desktop.ini'}

input_dir = Path('/root/SegretarIA/1_Input')
archive_dir = Path('/root/SegretarIA/2_Archivio')
log_file = Path('/var/log/segretaria_notte.log')

queue_audio = 0
queue_images = 0
queue_pdf = 0
queue_text = 0
queue_other = 0
if input_dir.exists():
    for p in input_dir.iterdir():
        if not p.is_file():
            continue
        lname = p.name.lower()
        if p.name.startswith('.') or '.syncthing' in lname or lname.endswith('.tmp'):
            continue
        if lname in skip_names or lname.endswith('_nota.txt'):
            continue
        ext = p.suffix.lower()
        if ext in audio_exts:
            queue_audio += 1
        elif ext in image_exts:
            queue_images += 1
        elif ext in pdf_exts:
            queue_pdf += 1
        elif ext in text_exts:
            queue_text += 1
        else:
            queue_other += 1

queue_files = queue_audio + queue_images + queue_pdf + queue_text + queue_other

queue_ollama = 0
archive_total = 0
if archive_dir.exists():
    for d in archive_dir.iterdir():
        if d.is_dir() and not d.name.startswith('.'):
            archive_total += 1
            txt = d / 'trascrizione.txt'
            if txt.exists() and (not (d / 'analisi.json').exists() or not (d / 'appunto.md').exists()):
                queue_ollama += 1

last_ts = None
last_ollama_node = None
ts_re = re.compile(r'\\[(\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}):\\d{2}\\]')
node_re = re.compile(r'\\[((?:Fallback )?(?:Trooper|Dell)):([^\\]]+)\\]')
if log_file.exists():
    for line in log_file.read_text(encoding='utf-8', errors='replace').splitlines():
        if 'PIPELINE NOTTURNA COMPLETATA' in line:
            m = ts_re.search(line)
            if m:
                last_ts = m.group(1)
        mn = node_re.search(line)
        if mn:
            lbl = 'Dell' if mn.group(1).startswith('Fallback ') else mn.group(1)
            last_ollama_node = f'{lbl} ({mn.group(2)})'

router_ready = None
trooper_status = None
try:
    import sys as _sys
    if '/root/SegretarIA/scripts' not in _sys.path:
        _sys.path.insert(0, '/root/SegretarIA/scripts')
    import segretaria_ollama_router as _router
    statuses = _router.inspect_chain(timeout=2.0)
    sel = next((s for s in statuses if s.get('selected')), None)
    if sel:
        router_ready = f"{sel['name']} ({sel['model']})"
    rem = next((s for s in statuses if s.get('role') == 'remote'), None)
    if rem:
        trooper_status = rem.get('reason')
except Exception:
    pass

print(json.dumps({
    'queue_files': queue_files,
    'queue_audio': queue_audio,
    'queue_images': queue_images,
    'queue_pdf': queue_pdf,
    'queue_text': queue_text,
    'queue_other': queue_other,
    'queue_ollama': queue_ollama,
    'archive_total': archive_total,
    'last_lxc_completed': last_ts,
    'router_ready': router_ready,
    'trooper_status': trooper_status,
    'last_ollama_node': last_ollama_node,
}))
""".strip()

    try:
        res = subprocess.run(
            ["/usr/sbin/pct", "exec", LXC_ID, "--", "python3", "-c", py_snippet],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0 and res.stdout.strip():
            return json.loads(res.stdout.strip().splitlines()[-1])
    except Exception as exc:
        log.warning("Impossibile leggere statistiche pipeline da LXC %s: %s", LXC_ID, exc)
    return {}


def get_nvme_smart() -> dict:
    try:
        res = subprocess.run(
            ["/usr/sbin/smartctl", "-A", "/dev/nvme0"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        wear = None
        poh = None
        for line in res.stdout.splitlines():
            if "Percentage Used:" in line:
                m = re.search(r"(\d+)\s*%", line)
                if m:
                    wear = int(m.group(1))
            elif "Power On Hours:" in line:
                m = re.search(r"Power On Hours:\s*([\d,]+)", line)
                if m:
                    poh = int(m.group(1).replace(",", ""))
        return {"nvme_wear_pct": wear, "nvme_power_on_hours": poh}
    except Exception as exc:
        log.warning("Errore lettura smartctl NVMe: %s", exc)
        return {}


def load_persistent_state() -> dict:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_persistent_state(state: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except OSError as exc:
        log.warning("Impossibile salvare %s: %s", STATE_FILE, exc)


def build_discovery_configs() -> list[tuple[str, dict]]:
    """Costruisce i payload MQTT Auto-Discovery con default_entity_id espliciti."""
    configs: list[tuple[str, dict]] = []

    def add_live(domain: str, uid: str, default_eid: str, name: str, extra: dict) -> None:
        payload = {
            "name": name,
            "unique_id": f"dell_segretaria_{uid}",
            "default_entity_id": default_eid,
            "state_topic": LIVE_TOPIC,
            "availability_topic": AVAIL_TOPIC,
            "payload_available": "online",
            "payload_not_available": "offline",
            "device": DEVICE_INFO,
            **extra,
        }
        configs.append((f"homeassistant/{domain}/dell_segretaria/{uid}/config", payload))

    def add_summary(uid: str, default_eid: str, name: str, extra: dict) -> None:
        payload = {
            "name": name,
            "unique_id": f"dell_segretaria_{uid}",
            "default_entity_id": default_eid,
            "state_topic": SUMMARY_TOPIC,
            "device": DEVICE_INFO,
            **extra,
        }
        configs.append((f"homeassistant/sensor/dell_segretaria/{uid}/config", payload))

    # --- 9 Sensori Hardware Live ---
    add_live(
        "sensor",
        "temperatura_cpu",
        "sensor.dell_segretaria_temperatura_cpu",
        "Temperatura CPU",
        {
            "value_template": "{{ value_json.cpu_temp }}",
            "unit_of_measurement": "°C",
            "device_class": "temperature",
            "state_class": "measurement",
            "icon": "mdi:thermometer",
        },
    )
    add_live(
        "sensor",
        "temperatura_nvme",
        "sensor.dell_segretaria_temperatura_nvme",
        "Temperatura SSD NVMe",
        {
            "value_template": "{{ value_json.nvme_temp }}",
            "unit_of_measurement": "°C",
            "device_class": "temperature",
            "state_class": "measurement",
            "icon": "mdi:harddisk",
        },
    )
    add_live(
        "sensor",
        "ventola",
        "sensor.dell_segretaria_ventola",
        "Ventola",
        {
            "value_template": "{{ value_json.fan_rpm }}",
            "unit_of_measurement": "RPM",
            "state_class": "measurement",
            "icon": "mdi:fan",
        },
    )
    add_live(
        "sensor",
        "cpu_usata",
        "sensor.dell_segretaria_cpu_usata",
        "CPU Usata",
        {
            "value_template": "{{ value_json.cpu_pct }}",
            "unit_of_measurement": "%",
            "state_class": "measurement",
            "icon": "mdi:cpu-64-bit",
        },
    )
    add_live(
        "sensor",
        "ram_usata",
        "sensor.dell_segretaria_ram_usata",
        "RAM Usata",
        {
            "value_template": "{{ value_json.ram_pct }}",
            "unit_of_measurement": "%",
            "state_class": "measurement",
            "icon": "mdi:memory",
            "json_attributes_topic": LIVE_TOPIC,
            "json_attributes_template": "{{ {'ram_used_gb': value_json.ram_used_gb, 'ram_total_gb': value_json.ram_total_gb} | tojson }}",
        },
    )
    add_live(
        "sensor",
        "ram_usata_gb",
        "sensor.dell_segretaria_ram_usata_gb",
        "RAM Usata (GB)",
        {
            "value_template": "{{ value_json.ram_used_gb }}",
            "unit_of_measurement": "GB",
            "device_class": "data_size",
            "state_class": "measurement",
            "icon": "mdi:memory",
            "json_attributes_topic": LIVE_TOPIC,
            "json_attributes_template": "{{ {'ram_total_gb': value_json.ram_total_gb, 'ram_pct': value_json.ram_pct} | tojson }}",
        },
    )
    add_live(
        "sensor",
        "disco_usato",
        "sensor.dell_segretaria_disco_usato",
        "Disco Usato",
        {
            "value_template": "{{ value_json.disk_pct }}",
            "unit_of_measurement": "%",
            "state_class": "measurement",
            "icon": "mdi:harddisk",
        },
    )
    add_live(
        "sensor",
        "load_1m",
        "sensor.dell_segretaria_load_1m",
        "Load Average 1m",
        {
            "value_template": "{{ value_json.load_1m }}",
            "state_class": "measurement",
            "icon": "mdi:gauge",
        },
    )
    add_live(
        "sensor",
        "uptime",
        "sensor.dell_segretaria_uptime",
        "Uptime",
        {
            "value_template": "{{ value_json.uptime_human }}",
            "icon": "mdi:clock-outline",
        },
    )
    add_live(
        "binary_sensor",
        "lxc_worker",
        "binary_sensor.dell_segretaria_lxc_worker",
        "Container LXC Worker",
        {
            "value_template": "{{ value_json.lxc_worker }}",
            "payload_on": "ON",
            "payload_off": "OFF",
            "device_class": "running",
            "icon": "mdi:cube-outline",
        },
    )

    # --- 7 Sensori Riepilogo Retained (no availability_topic) ---
    add_summary(
        "stato_pipeline",
        "sensor.dell_segretaria_stato_pipeline",
        "Stato Pipeline",
        {
            "value_template": "{{ value_json.pipeline_status }}",
            "icon": "mdi:robot",
        },
    )
    add_summary(
        "coda_audio",
        "sensor.dell_segretaria_coda_audio",
        "File in Coda",
        {
            "value_template": "{{ value_json.queue_files }}",
            "unit_of_measurement": "file",
            "state_class": "measurement",
            "icon": "mdi:file-multiple-outline",
            "json_attributes_topic": SUMMARY_TOPIC,
            "json_attributes_template": "{{ {'audio': value_json.queue_audio, 'immagini': value_json.queue_images, 'pdf': value_json.queue_pdf, 'testi': value_json.queue_text, 'altri': value_json.queue_other} | tojson }}",
        },
    )
    add_summary(
        "coda_ollama",
        "sensor.dell_segretaria_coda_ollama",
        "Trascrizioni in Attesa Ollama",
        {
            "value_template": "{{ value_json.queue_ollama }}",
            "unit_of_measurement": "file",
            "state_class": "measurement",
            "icon": "mdi:head-cog-outline",
        },
    )
    add_summary(
        "archivio_totale",
        "sensor.dell_segretaria_archivio_totale",
        "Voci in Archivio",
        {
            "value_template": "{{ value_json.archive_total }}",
            "unit_of_measurement": "voci",
            "state_class": "measurement",
            "icon": "mdi:archive-outline",
        },
    )
    add_summary(
        "ultimo_ciclo",
        "sensor.dell_segretaria_ultimo_ciclo",
        "Ultimo Ciclo Completato",
        {
            "value_template": "{{ value_json.last_run_completed }}",
            "icon": "mdi:calendar-check-outline",
        },
    )
    add_summary(
        "picco_cpu_sessione",
        "sensor.dell_segretaria_picco_cpu_sessione",
        "Picco CPU Sessione",
        {
            "value_template": "{{ value_json.session_cpu_temp_max }}",
            "unit_of_measurement": "°C",
            "device_class": "temperature",
            "state_class": "measurement",
            "icon": "mdi:thermometer-chevron-up",
        },
    )
    add_summary(
        "picco_ram_sessione",
        "sensor.dell_segretaria_picco_ram_sessione",
        "Picco RAM Sessione",
        {
            "value_template": "{{ value_json.session_ram_gb_max }}",
            "unit_of_measurement": "GB",
            "device_class": "data_size",
            "state_class": "measurement",
            "icon": "mdi:memory",
        },
    )
    add_summary(
        "usura_nvme",
        "sensor.dell_segretaria_usura_nvme",
        "Usura SSD NVMe",
        {
            "value_template": "{{ value_json.nvme_wear_pct }}",
            "unit_of_measurement": "%",
            "state_class": "measurement",
            "icon": "mdi:harddisk-plus",
            "json_attributes_topic": SUMMARY_TOPIC,
            "json_attributes_template": "{{ {'power_on_hours': value_json.nvme_power_on_hours} | tojson }}",
        },
    )
    add_summary(
        "nodo_ollama",
        "sensor.dell_segretaria_nodo_ollama",
        "Nodo IA Attivo",
        {
            "value_template": "{{ value_json.ollama_node }}",
            "icon": "mdi:chip",
            "json_attributes_topic": SUMMARY_TOPIC,
            "json_attributes_template": "{{ {'router_pronto': value_json.router_ready, 'stato_trooper': value_json.trooper_status, 'ultimo_nodo_usato': value_json.last_ollama_node} | tojson }}",
        },
    )

    # --- 2 Controlli (Switch Manutenzione + Pulsante Spegnimento) ---
    configs.append((
        "homeassistant/switch/dell_segretaria/modalita_manutenzione/config",
        {
            "name": "Blocca Auto-Spegnimento",
            "unique_id": "dell_segretaria_modalita_manutenzione",
            "default_entity_id": "switch.dell_segretaria_modalita_manutenzione",
            "state_topic": MAINT_STATE_TOPIC,
            "command_topic": MAINT_CMD_TOPIC,
            "payload_on": "ON",
            "payload_off": "OFF",
            "availability_topic": AVAIL_TOPIC,
            "payload_available": "online",
            "payload_not_available": "offline",
            "icon": "mdi:wrench-clock",
            "device": DEVICE_INFO,
        },
    ))
    configs.append((
        "homeassistant/button/dell_segretaria/spegni/config",
        {
            "name": "Spegni Dell",
            "unique_id": "dell_segretaria_spegni",
            "default_entity_id": "button.dell_segretaria_spegni",
            "command_topic": POWEROFF_CMD_TOPIC,
            "payload_press": "PRESS",
            "availability_topic": AVAIL_TOPIC,
            "payload_available": "online",
            "payload_not_available": "offline",
            "icon": "mdi:power-standby",
            "device": DEVICE_INFO,
        },
    ))

    return configs


def publish_discovery(client: mqtt.Client) -> None:
    configs = build_discovery_configs()
    for topic, payload in configs:
        client.publish(topic, json.dumps(payload), qos=1, retain=True)
    log.info("Pubblicate %d configurazioni MQTT Auto-Discovery.", len(configs))


def get_maintenance_state() -> str:
    return "ON" if MAINT_FLAG.exists() else "OFF"


def main() -> int:
    if not MQTT_PASS:
        log.error("Variabile MQTT_PASS non configurata.")
        return 1

    def handle_signal(signum, _frame):
        log.info("Ricevuto segnale %s, chiusura pulita in corso...", signum)
        stop_event.set()
        wakeup_event.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id="dell_segretaria_telemetry",
    )
    client.username_pw_set(MQTT_USER, MQTT_PASS)
    client.will_set(AVAIL_TOPIC, payload="offline", qos=1, retain=True)

    def on_connect(cli, _userdata, _flags, reason_code, _properties):
        if reason_code == 0 or not getattr(reason_code, "is_failure", False):
            log.info("Connesso a Mosquitto %s:%s", MQTT_HOST, MQTT_PORT)
            cli.subscribe([(MAINT_CMD_TOPIC, 1), (POWEROFF_CMD_TOPIC, 1)])
            publish_discovery(cli)
            cli.publish(AVAIL_TOPIC, "online", qos=1, retain=True)
            cli.publish(MAINT_STATE_TOPIC, get_maintenance_state(), qos=1, retain=True)
            connected_event.set()
            wakeup_event.set()
        else:
            log.error("Connessione MQTT fallita: %s", reason_code)

    def on_disconnect(_cli, _userdata, _disconnect_flags, reason_code, _properties):
        connected_event.clear()
        if not stop_event.is_set() and not poweroff_event.is_set():
            log.warning("Disconnesso da Mosquitto (%s), riconnessione automatica...", reason_code)

    def on_message(cli, _userdata, msg):
        topic = msg.topic
        payload = msg.payload.decode("utf-8", errors="replace").strip()
        if topic == MAINT_CMD_TOPIC:
            if payload == "ON":
                try:
                    MAINT_FLAG.touch()
                    log.info("Modalita' manutenzione ATTIVATA (%s creato).", MAINT_FLAG)
                except OSError as exc:
                    log.error("Errore creazione %s: %s", MAINT_FLAG, exc)
            elif payload == "OFF":
                try:
                    if MAINT_FLAG.exists():
                        MAINT_FLAG.unlink()
                    log.info("Modalita' manutenzione DISATTIVATA (%s rimosso).", MAINT_FLAG)
                except OSError as exc:
                    log.error("Errore rimozione %s: %s", MAINT_FLAG, exc)
            cli.publish(MAINT_STATE_TOPIC, get_maintenance_state(), qos=1, retain=True)
            wakeup_event.set()
        elif topic == POWEROFF_CMD_TOPIC and payload == "PRESS":
            log.warning("Comando spegnimento remoto ricevuto da Home Assistant!")
            poweroff_event.set()
            wakeup_event.set()

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message

    client.reconnect_delay_set(min_delay=2, max_delay=30)
    client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=60)
    client.loop_start()

    # Attende prima connessione (non blocca all'infinito in caso di boot rete lenta)
    connected_event.wait(timeout=15)

    # Stato persistente (picco CPU e RAM per sessione di boot + ultimo nodo IA usato)
    boot_id = _read_text(Path("/proc/sys/kernel/random/boot_id")) or "unknown"
    p_state = load_persistent_state()
    prev_last_node = p_state.get("last_ollama_node")
    if p_state.get("boot_id") != boot_id:
        p_state = {
            "boot_id": boot_id,
            "session_cpu_temp_max": None,
            "session_ram_gb_max": None,
            "last_ollama_node": prev_last_node,
        }
        save_persistent_state(p_state)

    last_node_init = prev_last_node or "Nessuno"
    summary_data = {
        "pipeline_status": "In Attesa (Idle)",
        "ollama_node": f"Ultimo: {prev_last_node}" if prev_last_node else "Standby",
        "router_ready": "Sconosciuto",
        "trooper_status": "Sconosciuto",
        "last_ollama_node": last_node_init,
        "queue_files": 0,
        "queue_audio": 0,
        "queue_images": 0,
        "queue_pdf": 0,
        "queue_text": 0,
        "queue_other": 0,
        "queue_ollama": 0,
        "archive_total": 0,
        "last_run_completed": "Mai",
        "session_cpu_temp_max": p_state.get("session_cpu_temp_max"),
        "session_ram_gb_max": p_state.get("session_ram_gb_max"),
        "nvme_wear_pct": None,
        "nvme_power_on_hours": None,
    }

    prev_cpu = read_cpu_stat()
    time.sleep(0.5)

    last_pipeline_poll = 0.0
    last_smart_poll = 0.0
    last_maint_state = None
    last_summary_json = None

    while not stop_event.is_set():
        now = time.monotonic()

        # 1. Gestione richiesta spegnimento remoto
        if poweroff_event.is_set():
            summary_data["pipeline_status"] = "Spegnimento..."
            info = client.publish(SUMMARY_TOPIC, json.dumps(summary_data), qos=1, retain=True)
            info.wait_for_publish(timeout=2)
            time.sleep(0.5)
            summary_data["pipeline_status"] = "Spento"
            summary_data["ollama_node"] = f"Ultimo: {summary_data.get('last_ollama_node', 'Nessuno')}"
            client.publish(SUMMARY_TOPIC, json.dumps(summary_data), qos=1, retain=True).wait_for_publish(timeout=2)
            client.publish(AVAIL_TOPIC, "offline", qos=1, retain=True).wait_for_publish(timeout=2)
            client.loop_stop()
            client.disconnect()
            subprocess.Popen(["/bin/systemctl", "poweroff"])
            return 0

        # 2. Raccolta metriche hardware live
        hw = get_hwmon_metrics()
        cur_cpu = read_cpu_stat()
        cpu_pct = 0.0
        if prev_cpu and cur_cpu:
            d_idle = cur_cpu[0] - prev_cpu[0]
            d_total = cur_cpu[1] - prev_cpu[1]
            if d_total > 0:
                cpu_pct = round((1.0 - (d_idle / d_total)) * 100.0, 1)
        prev_cpu = cur_cpu

        ram_pct, ram_used_gb, ram_total_gb = get_memory_metrics()
        disk_pct = get_disk_pct()
        load_1m = round(os.getloadavg()[0], 2)
        uptime_human = get_uptime_human()
        lxc_worker = get_lxc_worker_status()
        pipeline_live, active_ollama_node = get_pipeline_live_detail()

        live_payload = {
            "cpu_temp": hw["cpu_temp"],
            "nvme_temp": hw["nvme_temp"],
            "fan_rpm": hw["fan_rpm"],
            "cpu_pct": cpu_pct,
            "ram_pct": ram_pct,
            "ram_used_gb": ram_used_gb,
            "ram_total_gb": ram_total_gb,
            "disk_pct": disk_pct,
            "load_1m": load_1m,
            "uptime_human": uptime_human,
            "lxc_worker": lxc_worker,
        }

        if connected_event.is_set():
            client.publish(LIVE_TOPIC, json.dumps(live_payload), qos=0, retain=False)

        # 3. Aggiornamento picchi sessione (CPU e RAM)
        state_dirty = False
        if hw["cpu_temp"] is not None:
            cur_max = summary_data.get("session_cpu_temp_max")
            if cur_max is None or hw["cpu_temp"] > cur_max:
                summary_data["session_cpu_temp_max"] = hw["cpu_temp"]
                p_state["session_cpu_temp_max"] = hw["cpu_temp"]
                state_dirty = True

        if ram_used_gb is not None:
            cur_ram_max = summary_data.get("session_ram_gb_max")
            if cur_ram_max is None or ram_used_gb > cur_ram_max:
                summary_data["session_ram_gb_max"] = ram_used_gb
                p_state["session_ram_gb_max"] = ram_used_gb
                state_dirty = True

        if active_ollama_node:
            base_node = active_ollama_node.split(" — ")[0]
            if base_node != p_state.get("last_ollama_node"):
                p_state["last_ollama_node"] = base_node
                summary_data["last_ollama_node"] = base_node
                state_dirty = True

        if state_dirty:
            save_persistent_state(p_state)

        summary_data["pipeline_status"] = pipeline_live
        if active_ollama_node:
            summary_data["ollama_node"] = active_ollama_node
        elif summary_data.get("router_ready") and summary_data["router_ready"] != "Sconosciuto":
            summary_data["ollama_node"] = f"{summary_data['router_ready']} — Pronto"

        # 4. Polling code & log pipeline (ogni PIPELINE_INTERVAL s)
        if now - last_pipeline_poll >= PIPELINE_INTERVAL or last_pipeline_poll == 0.0:
            last_pipeline_poll = now
            host_ts = get_host_last_completed()
            lxc_ts = None
            if lxc_worker == "ON":
                stats = get_lxc_pipeline_stats()
                if stats:
                    for key in (
                        "queue_files",
                        "queue_audio",
                        "queue_images",
                        "queue_pdf",
                        "queue_text",
                        "queue_other",
                        "queue_ollama",
                        "archive_total",
                    ):
                        summary_data[key] = stats.get(key, summary_data[key])
                    if stats.get("router_ready"):
                        summary_data["router_ready"] = stats["router_ready"]
                    if stats.get("trooper_status"):
                        summary_data["trooper_status"] = stats["trooper_status"]
                    if stats.get("last_ollama_node") and not active_ollama_node:
                        if stats["last_ollama_node"] != p_state.get("last_ollama_node"):
                            p_state["last_ollama_node"] = stats["last_ollama_node"]
                            save_persistent_state(p_state)
                        summary_data["last_ollama_node"] = stats["last_ollama_node"]
                    if not active_ollama_node and summary_data.get("router_ready") not in (None, "Sconosciuto"):
                        summary_data["ollama_node"] = f"{summary_data['router_ready']} — Pronto"
                    lxc_ts = stats.get("last_lxc_completed")

            candidates = [ts for ts in (host_ts, lxc_ts) if ts]
            if candidates:
                summary_data["last_run_completed"] = max(candidates)

        # 5. Polling SMART NVMe (ogni SMART_INTERVAL s)
        if now - last_smart_poll >= SMART_INTERVAL or last_smart_poll == 0.0:
            last_smart_poll = now
            smart = get_nvme_smart()
            if smart.get("nvme_wear_pct") is not None:
                summary_data["nvme_wear_pct"] = smart["nvme_wear_pct"]
            if smart.get("nvme_power_on_hours") is not None:
                summary_data["nvme_power_on_hours"] = smart["nvme_power_on_hours"]

        # 6. Pubblicazione summary retained se variato (o al primo giro connesso)
        summary_json = json.dumps(summary_data, sort_keys=True)
        if connected_event.is_set() and summary_json != last_summary_json:
            client.publish(SUMMARY_TOPIC, summary_json, qos=1, retain=True)
            last_summary_json = summary_json

        # 7. Sincronizzazione stato switch manutenzione
        maint_state = get_maintenance_state()
        if connected_event.is_set() and maint_state != last_maint_state:
            client.publish(MAINT_STATE_TOPIC, maint_state, qos=1, retain=True)
            last_maint_state = maint_state

        wakeup_event.wait(timeout=LIVE_INTERVAL)
        wakeup_event.clear()

    # --- Chiusura pulita (SIGTERM / SIGINT / poweroff di sistema) ---
    summary_data["pipeline_status"] = "Spento"
    summary_data["ollama_node"] = f"Ultimo: {summary_data.get('last_ollama_node', 'Nessuno')}"
    try:
        client.publish(SUMMARY_TOPIC, json.dumps(summary_data, sort_keys=True), qos=1, retain=True).wait_for_publish(timeout=2)
        client.publish(AVAIL_TOPIC, "offline", qos=1, retain=True).wait_for_publish(timeout=2)
    except Exception:
        pass
    client.loop_stop()
    client.disconnect()
    log.info("Daemon terminato in modo pulito.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
