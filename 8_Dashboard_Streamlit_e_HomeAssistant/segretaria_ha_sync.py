#!/usr/bin/env python3
"""
SegretarIA - Ponte Automatico verso Home Assistant (Episodio 8)
Legge i file analisi.json in SegretarIA - Archivio e sincronizza senza duplicati:
  - shopping_list     -> todo.shopping_list
  - location_triggers -> todo.segretaria_geofence

Configurazione via variabili d'ambiente o file ha.env (/root/.config/segretaria/ha.env):
  HA_URL=http://192.168.188.107:8123
  HA_TOKEN=<Long-Lived Access Token>
  HA_SHOPPING_ENTITY=todo.shopping_list
  HA_GEOFENCE_ENTITY=todo.segretaria_geofence
"""

import os
import sys
import json
import hashlib
import argparse
import urllib.request
import urllib.error
from pathlib import Path


def load_ha_config():
    """Carica URL, token ed entità To-Do da env o file .env locali."""
    cfg = {
        "url": os.environ.get("HA_URL", "http://192.168.188.107:8123").rstrip("/"),
        "token": os.environ.get("HA_TOKEN", "").strip(),
        "shopping_entity": os.environ.get("HA_SHOPPING_ENTITY", "todo.shopping_list"),
        "geofence_entity": os.environ.get("HA_GEOFENCE_ENTITY", "todo.segretaria_geofence"),
    }
    env_candidates = [
        Path("/root/.config/segretaria/ha.env"),
        Path.home() / ".config/segretaria/ha.env",
        Path(__file__).resolve().parent.parent / ".ha.env",
    ]
    for env_file in env_candidates:
        if not env_file.exists():
            continue
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k == "HA_URL" and v:
                cfg["url"] = v.rstrip("/")
            elif k == "HA_TOKEN" and v and not cfg["token"]:
                cfg["token"] = v
            elif k == "HA_SHOPPING_ENTITY" and v:
                cfg["shopping_entity"] = v
            elif k == "HA_GEOFENCE_ENTITY" and v:
                cfg["geofence_entity"] = v
    return cfg


def resolve_archive_dir():
    """Trova la cartella SegretarIA - Archivio."""
    env_dir = os.environ.get("SEGRETARIA_ARCHIVE_DIR")
    candidates = [Path(env_dir)] if env_dir else []
    candidates.extend([
        Path("/root/SegretarIA - Archivio"),
        Path("/root/SegretarIA/2_Archivio"),
        Path.home() / "SyncThing/SegretarIA - Archivio",
        Path.home() / "Syncthing/SegretarIA - Archivio",
        Path("E:/Syncthing/SegretarIA - Archivio"),
        Path("D:/Syncthing/SegretarIA - Archivio"),
        Path("C:/Syncthing/SegretarIA - Archivio"),
    ])
    for p in candidates:
        if p.exists() and p.is_dir():
            return p
    return None


def ha_request(cfg, method, endpoint, payload=None, timeout=8):
    """Esegue una chiamata REST verso Home Assistant."""
    headers = {
        "Authorization": f"Bearer {cfg['token']}",
        "Content-Type": "application/json",
    }
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{cfg['url']}{endpoint}",
        data=data,
        headers=headers,
        method=method,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


def check_ha_connection(cfg):
    """Verifica connettività API ed esistenza delle liste To-Do su Home Assistant."""
    if not cfg["token"]:
        return False, "HA_TOKEN non configurato (crealo in Home Assistant -> Profilo -> Sicurezza e salvalo in ha.env)."
    try:
        api_ok = ha_request(cfg, "GET", "/api/")
        states = ha_request(cfg, "GET", "/api/states")
        entity_ids = {s.get("entity_id") for s in states}
        missing = [e for e in (cfg["shopping_entity"], cfg["geofence_entity"]) if e not in entity_ids]
        if missing:
            return True, f"Connesso ({api_ok.get('message', 'OK')}), ma mancano le liste To-Do: {', '.join(missing)}"
        return True, f"Connesso a Home Assistant! Entità pronte: {cfg['shopping_entity']}, {cfg['geofence_entity']}"
    except urllib.error.HTTPError as e:
        return False, f"Errore HTTP Home Assistant: {e.code} {e.reason}"
    except Exception as e:
        return False, f"Impossibile raggiungere Home Assistant ({cfg['url']}): {e}"


def item_hash(folder_name, kind, text):
    return hashlib.sha1(f"{folder_name}|{kind}|{text}".encode("utf-8", errors="ignore")).hexdigest()[:16]


def sync_archive(archive_dir=None, dry_run=False):
    """Sincronizza tutti i nuovi elementi shopping_list e location_triggers verso Home Assistant."""
    cfg = load_ha_config()
    if not cfg["token"] and not dry_run:
        return False, "Token Home Assistant mancante (configura /root/.config/segretaria/ha.env con HA_TOKEN)."

    arch = Path(archive_dir) if archive_dir else resolve_archive_dir()
    if not arch or not arch.exists():
        return False, "Cartella SegretarIA - Archivio non trovata."

    ledger_path = arch / "ha_sync_state.json"
    synced_ids = set()
    if ledger_path.exists():
        try:
            synced_ids = set(json.loads(ledger_path.read_text(encoding="utf-8")))
        except Exception:
            synced_ids = set()

    added_shop = 0
    added_geo = 0

    for analysis_file in sorted(arch.glob("*/analisi.json")):
        folder_name = analysis_file.parent.name
        try:
            data = json.loads(analysis_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        # 1. Lista della Spesa
        for s in data.get("shopping_list", []):
            item = (s.get("item") or "").strip()
            if not item:
                continue
            qty = (s.get("quantity") or "").strip()
            label = f"{item} ({qty})" if qty else item
            hid = item_hash(folder_name, "shop", label)
            if hid in synced_ids:
                continue
            if dry_run:
                print(f"[DRY-RUN] -> {cfg['shopping_entity']}: {label}")
            else:
                ha_request(cfg, "POST", "/api/services/todo/add_item", {
                    "entity_id": cfg["shopping_entity"],
                    "item": label,
                })
                synced_ids.add(hid)
            added_shop += 1

        # 2. Promemoria Geografici
        for lt in data.get("location_triggers", []):
            task_txt = (lt.get("task") or "").strip()
            loc = (lt.get("location") or "").strip()
            cond = (lt.get("condition") or "arrive").strip()
            if not task_txt or not loc:
                continue
            cond_it = "Arrivo" if cond == "arrive" else "Partenza"
            label = f"[{cond_it} @ {loc}] {task_txt}"
            hid = item_hash(folder_name, "geo", label)
            if hid in synced_ids:
                continue
            if dry_run:
                print(f"[DRY-RUN] -> {cfg['geofence_entity']}: {label}")
            else:
                ha_request(cfg, "POST", "/api/services/todo/add_item", {
                    "entity_id": cfg["geofence_entity"],
                    "item": label,
                })
                synced_ids.add(hid)
            added_geo += 1

    if not dry_run and (added_shop > 0 or added_geo > 0):
        ledger_path.write_text(json.dumps(sorted(synced_ids), ensure_ascii=False, indent=2), encoding="utf-8")

    return True, f"Sincronizzazione completata: +{added_shop} spesa, +{added_geo} promemoria geofence."


def main():
    parser = argparse.ArgumentParser(description="SegretarIA - Ponte Home Assistant")
    parser.add_argument("--check", action="store_true", help="Verifica token e liste To-Do su Home Assistant")
    parser.add_argument("--dry-run", action="store_true", help="Mostra cosa verrebbe inviato senza scrivere su HA")
    parser.add_argument("--archive", help="Percorso cartella SegretarIA - Archivio")
    args = parser.parse_args()

    cfg = load_ha_config()
    if args.check:
        ok, msg = check_ha_connection(cfg)
        print(("[+] " if ok else "[-] ") + msg)
        sys.exit(0 if ok else 1)

    ok, msg = sync_archive(archive_dir=args.archive, dry_run=args.dry_run)
    print(("[+] " if ok else "[-] ") + msg)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
