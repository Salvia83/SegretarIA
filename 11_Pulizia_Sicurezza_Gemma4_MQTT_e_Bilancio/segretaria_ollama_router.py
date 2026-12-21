#!/usr/bin/env python3
"""
SegretarIA - Router Ollama a Scalare Orientato alla Qualita' (Episodio 11)

Seleziona automaticamente il miglior nodo Ollama disponibile seguendo una catena
ordinata per qualita' decrescente (es. Trooper nemotron-3.5-super -> Dell gemma4:26b):
  1. Verifica raggiungibilita' `/api/tags` e presenza del modello configurato
  2. Controlla su Home Assistant (se `HA_URL` e `HA_TOKEN` sono configurati):
     - blocco manuale (`input_boolean.segretaria_blocca_trooper`)
     - stato WebODM (`sensor.webodm_fotogrammetria_stato_cluster` / `sensor.webodm_stato`)
     - soglie carico Workstation (`sensor.trooper_memoryusage`, `sensor.trooper_cpuload`,
       `sensor.trooper_gpuload`, default >= 60%) per evitare contese CPU/RAM/VRAM
       con fotogrammetria o lavori pesanti
  3. Interroga `Trooper AI Arbiter` (`/arbiter/status` se presente su `:11434`, con fallback
     al classico `/api/ps`):
     - ignora eventuali modelli parcheggiati in cache `keep_alive` senza chiamate attive
     - se il nodo e' impegnato su una chiamata breve (es. Hermes/Radar), attende fino a
       `SEGRETARIA_ARBITER_MAX_WAIT_S` (default 60s) prima di scalare sul Dell
     - se invece c'e' un task lungo (`>= 90s` o `batch`), WebODM o carico >= 60%, scala subito.
"""

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_OLLAMA_CHAIN = (
    "http://192.168.188.115:11434|nemotron-3.5-super|Trooper|remote,"
    "http://127.0.0.1:11434|gemma4:26b|Dell|local"
)

DEFAULT_HA_WEBODM_ENTITIES = (
    "sensor.webodm_fotogrammetria_stato_cluster",
    "sensor.webodm_stato",
)
DEFAULT_HA_BLOCK_ENTITY = "input_boolean.segretaria_blocca_trooper"
DEFAULT_HA_PAUSE_ENTITY = "input_boolean.segretaria_pausa_notturna"
DEFAULT_HA_CPU_ENTITY = "sensor.trooper_cpuload"
DEFAULT_HA_RAM_ENTITY = "sensor.trooper_memoryusage"
DEFAULT_HA_GPU_ENTITY = "sensor.trooper_gpuload"
DEFAULT_TROOPER_MAX_PCT = 60.0
DEFAULT_ARBITER_MAX_WAIT_S = 60.0
DEFAULT_ARBITER_LONG_ELAPSED_S = 90.0


def normalize_ollama_host(host_str):
    """Normalizza l'endpoint Ollama gestendo 0.0.0.0 e porte mancanti."""
    if not host_str:
        return "http://127.0.0.1:11434"
    s = str(host_str).strip()
    if "://" not in s:
        s = "http://" + s
    s = s.replace("://0.0.0.0", "://127.0.0.1")
    parsed = urllib.parse.urlsplit(s)
    if not parsed.port:
        s = f"{parsed.scheme}://{parsed.hostname}:11434"
    return s.rstrip("/")


def parse_chain(chain_str=None):
    """Converte `SEGRETARIA_OLLAMA_CHAIN` in lista di nodi ordinata per qualita'."""
    raw = chain_str if chain_str is not None else os.environ.get("SEGRETARIA_OLLAMA_CHAIN", "")
    raw = (raw or DEFAULT_OLLAMA_CHAIN).strip()
    nodes = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = [p.strip() for p in chunk.split("|")]
        host = normalize_ollama_host(parts[0])
        model = parts[1] if len(parts) > 1 and parts[1] else "gemma4:26b"
        name = parts[2] if len(parts) > 2 and parts[2] else host
        role = (parts[3] if len(parts) > 3 and parts[3] else ("local" if "127.0.0.1" in host or "localhost" in host else "remote")).lower()
        nodes.append({
            "name": name,
            "host": host,
            "model": model,
            "role": role,
        })
    return nodes


def _http_get_json(url, timeout=2.0, headers=None):
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_float_state(state_val):
    """Converte lo stato testuale di un sensore HA in float, oppure None se non valido."""
    if state_val is None:
        return None
    raw = str(state_val).strip()
    if not raw or raw.lower() in {"unknown", "unavailable", "none", "nan"}:
        return None
    try:
        val = float(raw.replace(",", "."))
    except (ValueError, TypeError):
        return None
    return val if math.isfinite(val) else None


def _load_ha_env_defaults():
    """Legge eventuali variabili HA da file di configurazione locale senza modificare os.environ."""
    if os.environ.get("HA_URL") and os.environ.get("HA_TOKEN"):
        return {}
    if os.environ.get("SEGRETARIA_DISABLE_HA_ENV_FILE") == "1":
        return {}
    explicit = (os.environ.get("SEGRETARIA_HA_ENV_FILE") or "").strip()
    candidates = [explicit] if explicit else [
        "/etc/default/segretaria-ha",
        os.path.expanduser("~/.config/segretaria/ha.env"),
    ]
    loaded = {}
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                for raw_line in f:
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    if line.startswith("export "):
                        line = line[7:].strip()
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k and k not in loaded:
                        loaded[k] = v
            if (os.environ.get("HA_URL") or loaded.get("HA_URL")) and (
                os.environ.get("HA_TOKEN") or loaded.get("HA_TOKEN")
            ):
                break
        except Exception:
            continue
    return loaded


def _get_env_value(env_name, default_val="", file_env=None):
    """Legge una variabile dando priorita' a os.environ e poi al file env HA."""
    val = os.environ.get(env_name)
    if val is not None and str(val).strip() != "":
        return str(val).strip()
    if file_env and file_env.get(env_name):
        return str(file_env[env_name]).strip()
    return default_val


def _get_env_float(env_name, default_val, file_env=None):
    """Legge una soglia float da variabile d'ambiente (o file env HA) con fallback sicuro."""
    raw = _get_env_value(env_name, "", file_env=file_env)
    parsed = _parse_float_state(raw)
    return parsed if parsed is not None else float(default_val)


def _format_ha_telemetry_suffix(telemetry):
    """Formatta in modo compatto CPU/RAM/GPU HA per la diagnostica CLI."""
    if not telemetry:
        return ""
    parts = []
    for key, label in (("cpu_pct", "CPU"), ("ram_pct", "RAM"), ("gpu_pct", "GPU")):
        if key in telemetry:
            parts.append(f"{label} {telemetry[key]:.0f}%")
    return f" [HA: {', '.join(parts)}]" if parts else ""


def _fetch_ha_remote_state(timeout=2.0):
    """Legge da Home Assistant blocchi (WebODM/switch/RAM) e carico CPU/GPU di Trooper."""
    result = {
        "configured": False,
        "hard_busy": False,
        "hard_reason": "",
        "load_busy": False,
        "load_reason": "",
        "telemetry": {},
    }
    file_env = _load_ha_env_defaults()
    ha_url = _get_env_value("HA_URL", "", file_env=file_env).rstrip("/")
    ha_token = _get_env_value("HA_TOKEN", "", file_env=file_env)
    if not ha_url or not ha_token:
        return result

    result["configured"] = True
    headers = {
        "Authorization": f"Bearer {ha_token}",
        "Content-Type": "application/json",
    }

    block_entity = _get_env_value("SEGRETARIA_HA_BLOCK_ENTITY", DEFAULT_HA_BLOCK_ENTITY, file_env=file_env)
    try:
        blk = _http_get_json(f"{ha_url}/api/states/{block_entity}", timeout=timeout, headers=headers)
        if str(blk.get("state", "")).strip().lower() == "on":
            result["hard_busy"] = True
            result["hard_reason"] = f"Blocco manuale HA attivo ({block_entity})"
    except Exception:
        pass

    raw_webodm = _get_env_value("SEGRETARIA_HA_WEBODM_ENTITIES", "", file_env=file_env)
    webodm_entities = (
        [e.strip() for e in raw_webodm.split(",") if e.strip()]
        if raw_webodm
        else list(DEFAULT_HA_WEBODM_ENTITIES)
    )
    busy_states = {
        "in_calcolo",
        "in calcolo",
        "running",
        "processing",
        "queued",
        "in corso",
        "elaborazione",
        "active",
    }
    for webodm_entity in webodm_entities:
        try:
            webodm = _http_get_json(f"{ha_url}/api/states/{webodm_entity}", timeout=timeout, headers=headers)
            raw_state = str(webodm.get("state", "")).strip()
            state_low = raw_state.lower()
            if state_low and state_low not in {"unknown", "unavailable", "none"}:
                result["telemetry"].setdefault("webodm_state", raw_state)
            if state_low in busy_states and not result["hard_busy"]:
                result["hard_busy"] = True
                result["hard_reason"] = f"WebODM attivo su HA ({webodm_entity}={raw_state})"
        except Exception:
            pass

    max_ram_pct = _get_env_float("SEGRETARIA_TROOPER_MAX_RAM_PCT", DEFAULT_TROOPER_MAX_PCT, file_env=file_env)
    max_cpu_pct = _get_env_float("SEGRETARIA_TROOPER_MAX_CPU_PCT", DEFAULT_TROOPER_MAX_PCT, file_env=file_env)
    max_gpu_pct = _get_env_float("SEGRETARIA_TROOPER_MAX_GPU_PCT", DEFAULT_TROOPER_MAX_PCT, file_env=file_env)

    ram_entity = _get_env_value("SEGRETARIA_HA_TROOPER_RAM_ENTITY", DEFAULT_HA_RAM_ENTITY, file_env=file_env)
    try:
        ram_data = _http_get_json(f"{ha_url}/api/states/{ram_entity}", timeout=timeout, headers=headers)
        ram_pct = _parse_float_state(ram_data.get("state"))
        if ram_pct is not None and 0.0 <= ram_pct <= 100.0:
            result["telemetry"]["ram_pct"] = ram_pct
            if ram_pct >= max_ram_pct and not result["hard_busy"]:
                result["hard_busy"] = True
                result["hard_reason"] = f"RAM Trooper occupata ({ram_pct:.1f}% >= {max_ram_pct:.0f}%)"
    except Exception:
        pass

    cpu_entity = _get_env_value("SEGRETARIA_HA_TROOPER_CPU_ENTITY", DEFAULT_HA_CPU_ENTITY, file_env=file_env)
    try:
        cpu_data = _http_get_json(f"{ha_url}/api/states/{cpu_entity}", timeout=timeout, headers=headers)
        cpu_pct = _parse_float_state(cpu_data.get("state"))
        if cpu_pct is not None and 0.0 <= cpu_pct <= 100.0:
            result["telemetry"]["cpu_pct"] = cpu_pct
            if cpu_pct >= max_cpu_pct and not result["load_busy"]:
                result["load_busy"] = True
                result["load_reason"] = f"CPU Trooper occupata ({cpu_pct:.1f}% >= {max_cpu_pct:.0f}%)"
    except Exception:
        pass

    gpu_entity = _get_env_value("SEGRETARIA_HA_TROOPER_GPU_ENTITY", DEFAULT_HA_GPU_ENTITY, file_env=file_env)
    try:
        gpu_data = _http_get_json(f"{ha_url}/api/states/{gpu_entity}", timeout=timeout, headers=headers)
        gpu_pct = _parse_float_state(gpu_data.get("state"))
        # Su Windows HASS.Agent il contatore GPU puo' restituire somme multi-engine > 100% (es. 254%-562%) a GPU idle: scarta letture fuori scala 0..100%.
        if gpu_pct is not None and 0.0 <= gpu_pct <= 100.0:
            result["telemetry"]["gpu_pct"] = gpu_pct
            if gpu_pct >= max_gpu_pct and not result["load_busy"]:
                result["load_busy"] = True
                result["load_reason"] = f"GPU Trooper occupata ({gpu_pct:.1f}% >= {max_gpu_pct:.0f}%)"
    except Exception:
        pass

    return result


def _check_ha_remote_busy(timeout=2.0):
    """Compatibilita': restituisce (busy, reason) dai controlli HA su Trooper."""
    ha_state = _fetch_ha_remote_state(timeout=timeout)
    if ha_state["hard_busy"]:
        return True, ha_state["hard_reason"]
    if ha_state["load_busy"]:
        return True, ha_state["load_reason"]
    return False, ""


def _fetch_arbiter_status(host, timeout=2.0):
    """Interroga `/arbiter/status` se esposto dal nodo; None se e' un Ollama standard."""
    try:
        data = _http_get_json(f"{host}/arbiter/status", timeout=timeout)
        if isinstance(data, dict) and data.get("online"):
            return data
    except Exception:
        pass
    return None


def inspect_chain(chain=None, timeout=2.0):
    """Ispeziona tutti i nodi della catena e restituisce lo stato dettagliato di ciascuno."""
    nodes = chain if isinstance(chain, list) else parse_chain(chain)
    statuses = []
    already_selected = False

    has_remote = any(n.get("role") == "remote" for n in nodes)
    ha_state = _fetch_ha_remote_state(timeout=timeout) if has_remote else {
        "configured": False,
        "hard_busy": False,
        "hard_reason": "",
        "load_busy": False,
        "load_reason": "",
        "telemetry": {},
    }

    long_elapsed_s = _get_env_float("SEGRETARIA_ARBITER_LONG_ELAPSED_S", DEFAULT_ARBITER_LONG_ELAPSED_S)

    for node in nodes:
        host = node["host"]
        model = node["model"]
        name = node["name"]
        role = node["role"]
        entry = {
            "name": name,
            "host": host,
            "model": model,
            "role": role,
            "online": False,
            "has_model": False,
            "busy": False,
            "arbiter_waitable": False,
            "reason": "",
            "selected": False,
        }
        if role == "remote" and ha_state["telemetry"]:
            entry["ha_telemetry"] = dict(ha_state["telemetry"])

        try:
            tags_data = _http_get_json(f"{host}/api/tags", timeout=timeout)
            installed = [m.get("name", "") for m in tags_data.get("models", []) if m.get("name")]
            entry["online"] = True
            entry["has_model"] = model in installed
            if not entry["has_model"]:
                entry["reason"] = f"Modello '{model}' non installato (presenti: {len(installed)})"
                statuses.append(entry)
                continue
        except Exception as exc:
            entry["reason"] = f"Offline/irraggiungibile ({exc})"
            statuses.append(entry)
            continue

        if role == "remote" and ha_state["hard_busy"]:
            entry["busy"] = True
            entry["reason"] = ha_state["hard_reason"]
            statuses.append(entry)
            continue

        running_models = []
        if role == "remote":
            arbiter = _fetch_arbiter_status(host, timeout=timeout)
            if arbiter is not None:
                entry["arbiter"] = arbiter
                if not arbiter.get("backend_online", True):
                    entry["online"] = False
                    entry["reason"] = "Backend Ollama offline dietro Arbiter"
                    statuses.append(entry)
                    continue
                running_models = list(arbiter.get("cached_models") or [])
                if arbiter.get("busy"):
                    jobs = arbiter.get("active_jobs") or []
                    top = jobs[0] if jobs else {}
                    client_lbl = str(top.get("client") or "Altro servizio")
                    job_model = str(top.get("model") or "?")
                    elapsed_s = float(top.get("elapsed_s") or 0.0)
                    waitable = bool(jobs) and all(
                        str(j.get("kind") or "short").lower() in {"short", "interactive", "unknown"}
                        and float(j.get("elapsed_s") or 0.0) < long_elapsed_s
                        for j in jobs
                    )
                    entry["busy"] = True
                    entry["arbiter_waitable"] = waitable
                    entry["reason"] = f"Occupato da {client_lbl} ({job_model}, {elapsed_s:.0f}s)"
                    statuses.append(entry)
                    continue
            else:
                try:
                    ps_data = _http_get_json(f"{host}/api/ps", timeout=timeout)
                    running_models = [m.get("name", "") for m in ps_data.get("models", []) if m.get("name")]
                    if running_models and model not in running_models:
                        entry["busy"] = True
                        entry["reason"] = f"Occupato su altro modello ({', '.join(running_models)})"
                        statuses.append(entry)
                        continue
                except Exception:
                    pass

        if role == "remote" and ha_state["load_busy"] and model not in running_models:
            entry["busy"] = True
            entry["reason"] = ha_state["load_reason"]
            statuses.append(entry)
            continue

        if entry["online"] and entry["has_model"] and not entry["busy"]:
            telem_suffix = _format_ha_telemetry_suffix(ha_state["telemetry"]) if role == "remote" else ""
            if not already_selected:
                entry["selected"] = True
                entry["reason"] = f"Disponibile (SELEZIONATO){telem_suffix}"
                already_selected = True
            else:
                entry["reason"] = f"Disponibile (standby){telem_suffix}"

        statuses.append(entry)

    return statuses


def _endpoint_from_status(st):
    arbiter = st.get("arbiter") or {}
    return {
        "name": st["name"],
        "host": st["host"],
        "model": st["model"],
        "role": st["role"],
        "keep_alive": "10m" if st["role"] == "remote" else "0",
        "whisper_available": bool(arbiter.get("whisper_available", False)),
    }


def select_best_endpoint(chain=None, timeout=2.0, wait_seconds=None):
    """Restituisce il miglior endpoint disponibile con eventuale attesa breve su Arbiter."""
    if wait_seconds is None:
        wait_seconds = max(0.0, _get_env_float("SEGRETARIA_ARBITER_MAX_WAIT_S", DEFAULT_ARBITER_MAX_WAIT_S))

    statuses = inspect_chain(chain=chain, timeout=timeout)
    selected_idx = next((i for i, st in enumerate(statuses) if st.get("selected")), None)

    def _has_higher_waitable(sts, sel_idx):
        limit = sel_idx if sel_idx is not None else len(sts)
        return any(sts[i].get("arbiter_waitable") for i in range(limit))

    if wait_seconds > 0 and (selected_idx is None or selected_idx > 0) and _has_higher_waitable(statuses, selected_idx):
        deadline = time.monotonic() + float(wait_seconds)
        while time.monotonic() < deadline:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            time.sleep(min(3.0, rem))
            statuses = inspect_chain(chain=chain, timeout=timeout)
            selected_idx = next((i for i, st in enumerate(statuses) if st.get("selected")), None)
            if selected_idx == 0:
                break
            if not _has_higher_waitable(statuses, selected_idx):
                break

    if selected_idx is not None:
        return _endpoint_from_status(statuses[selected_idx])

    # Fallback deterministico verso l'ultimo nodo locale della catena
    nodes = chain if isinstance(chain, list) else parse_chain(chain)
    last = nodes[-1] if nodes else {"name": "Dell", "host": "http://127.0.0.1:11434", "model": "gemma4:26b", "role": "local"}
    return {
        "name": last["name"],
        "host": last["host"],
        "model": last["model"],
        "role": last["role"],
        "keep_alive": "0" if last["role"] == "local" else "10m",
    }


def unload_endpoint(host, model, timeout=10.0):
    """Scarica immediatamente il modello da VRAM/RAM inviando keep_alive=0."""
    try:
        req = urllib.request.Request(
            f"{normalize_ollama_host(host)}/api/chat",
            data=json.dumps({"model": model, "messages": [], "keep_alive": 0}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
        return True
    except Exception:
        return False


def is_ha_night_pause_enabled(entity_id=None, timeout=2.0):
    """Restituisce (paused: bool, entity_id: str, reason: str) interrogando l'helper di pausa notturna HA."""
    file_env = _load_ha_env_defaults()
    ha_url = _get_env_value("HA_URL", "", file_env=file_env).rstrip("/")
    ha_token = _get_env_value("HA_TOKEN", "", file_env=file_env)
    target_entity = entity_id or _get_env_value("SEGRETARIA_HA_PAUSE_ENTITY", DEFAULT_HA_PAUSE_ENTITY, file_env=file_env)
    if not ha_url or not ha_token:
        return False, target_entity, "HA non configurato"

    headers = {
        "Authorization": f"Bearer {ha_token}",
        "Content-Type": "application/json",
    }
    try:
        data = _http_get_json(f"{ha_url}/api/states/{target_entity}", timeout=timeout, headers=headers)
        state = str(data.get("state", "")).strip().lower()
        if state == "on":
            return True, target_entity, f"Helper HA attivo ({target_entity}=on)"
        return False, target_entity, f"Helper HA disattivo ({target_entity}={state or 'unknown'})"
    except Exception as exc:
        return False, target_entity, f"HA non raggiungibile ({exc})"


def main():
    parser = argparse.ArgumentParser(description="SegretarIA - Router Ollama a Scalare (Episodio 11)")
    parser.add_argument("--chain", default=None, help="Catena custom `host|modello|nome|role,...`")
    parser.add_argument("--check", action="store_true", help="Mostra tabella stato nodi e selezione attuale")
    parser.add_argument("--json", action="store_true", help="Stampa JSON del nodo selezionato")
    parser.add_argument("--unload-remote", action="store_true", help="Scarica i modelli in RAM/VRAM sui nodi remoti online")
    args = parser.parse_args()

    chain = parse_chain(args.chain)

    if args.unload_remote:
        for node in chain:
            if node["role"] == "remote":
                ok = unload_endpoint(node["host"], node["model"])
                print(f"[{'+' if ok else '-'}] Unload {node['name']} ({node['model']} @ {node['host']}): {'OK' if ok else 'saltato'}")
        return

    statuses = inspect_chain(chain=chain)
    sel_st = next((st for st in statuses if st.get("selected")), None)
    if sel_st:
        selected = _endpoint_from_status(sel_st)
    else:
        selected = select_best_endpoint(chain=chain, wait_seconds=0)

    if args.json:
        print(json.dumps({"selected": selected, "chain": statuses}, ensure_ascii=False, indent=2))
        return

    print("=== SegretarIA Router Ollama a Scalare ===")
    for i, st in enumerate(statuses, 1):
        mark = ">>>" if st["selected"] else "   "
        state_lbl = "ONLINE" if st["online"] else "OFFLINE"
        print(
            f"{mark} {i}. {st['name']:8s} | {st['host']:28s} | {st['model']:12s} | "
            f"{state_lbl:7s} | {st['reason']}"
        )
    print(
        f"\n[+] Scelto: {selected['name']} ({selected['model']} @ {selected['host']}, "
        f"keep_alive={selected['keep_alive']})"
    )


if __name__ == "__main__":
    main()
