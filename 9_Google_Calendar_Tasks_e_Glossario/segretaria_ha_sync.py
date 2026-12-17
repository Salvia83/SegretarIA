#!/usr/bin/env python3
"""
SegretarIA - Ponte Automatico verso Home Assistant (Episodio 8)
Legge i file analisi.json in SegretarIA - Archivio e sincronizza senza duplicati:
  - shopping_list     -> todo.shopping_list (o HA_SHOPPING_ENTITY)
  - location_triggers -> todo.segretaria_geofence
  - tasks             -> todo.segretaria_cose_da_fare
  - promises          -> todo.segretaria_promesse

Configurazione via variabili d'ambiente o file ha.env (/root/.config/segretaria/ha.env):
  HA_URL=http://192.168.188.107:8123
  HA_TOKEN=<Long-Lived Access Token>
  HA_SHOPPING_ENTITY=todo.shopping_list
  HA_GEOFENCE_ENTITY=todo.segretaria_geofence
  HA_TASKS_ENTITY=todo.segretaria_cose_da_fare
  HA_PROMISES_ENTITY=todo.segretaria_promesse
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
        "tasks_entity": os.environ.get("HA_TASKS_ENTITY", "todo.segretaria_cose_da_fare"),
        "promises_entity": os.environ.get("HA_PROMISES_ENTITY", "todo.segretaria_promesse"),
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
            elif k == "HA_TASKS_ENTITY" and v:
                cfg["tasks_entity"] = v
            elif k == "HA_PROMISES_ENTITY" and v:
                cfg["promises_entity"] = v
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
        missing = [
            e for e in (
                cfg["shopping_entity"],
                cfg["geofence_entity"],
                cfg["tasks_entity"],
                cfg["promises_entity"],
            )
            if e and e not in entity_ids
        ]
        if missing:
            return True, f"Connesso ({api_ok.get('message', 'OK')}), ma mancano le liste To-Do: {', '.join(missing)}"
        return True, (
            f"Connesso a Home Assistant! Entità pronte: "
            f"{cfg['shopping_entity']}, {cfg['geofence_entity']}, "
            f"{cfg['tasks_entity']}, {cfg['promises_entity']}"
        )
    except urllib.error.HTTPError as e:
        return False, f"Errore HTTP Home Assistant: {e.code} {e.reason}"
    except Exception as e:
        return False, f"Impossibile raggiungere Home Assistant ({cfg['url']}): {e}"


def item_hash(folder_name, kind, text):
    return hashlib.sha1(f"{folder_name}|{kind}|{text}".encode("utf-8", errors="ignore")).hexdigest()[:16]


def load_ha_sync_state(archive_dir):
    """Carica il registro degli ID già inviati a Home Assistant (ha_sync_state.json)."""
    ledger_path = Path(archive_dir) / "ha_sync_state.json"
    if not ledger_path.exists():
        return set()
    try:
        return set(json.loads(ledger_path.read_text(encoding="utf-8")))
    except Exception:
        return set()


def save_ha_sync_state(archive_dir, synced_ids):
    """Salva atomicamente il registro ha_sync_state.json in formato compatibile con sync_archive."""
    arch = Path(archive_dir)
    ledger_path = arch / "ha_sync_state.json"
    tmp_path = ledger_path.with_name(f".{ledger_path.name}.tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(sorted(set(synced_ids)), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(ledger_path)
    return ledger_path


def collect_archive_ha_items(archive_dir, cfg=None):
    """
    Raccoglie da `*/analisi.json` tutte le voci eleggibili per le 4 liste To-Do di Home Assistant,
    mantenendo lo stesso hash di `sync_archive` per riconoscere senza duplicati ciò che è già su HA.
    """
    if cfg is None:
        cfg = load_ha_config()
    arch = Path(archive_dir)
    grouped = {
        "shopping": [],
        "geofence": [],
        "tasks": [],
        "promises": [],
    }
    if not arch.exists():
        return grouped

    for analysis_file in sorted(arch.glob("*/analisi.json"), reverse=True):
        folder_name = analysis_file.parent.name
        try:
            data = json.loads(analysis_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        note_date = folder_name.split("_")[0] if "_" in folder_name else folder_name
        note_title = data.get("title") or folder_name

        # 1. Lista della Spesa
        for s in data.get("shopping_list", []):
            item = (s.get("item") or "").strip()
            if not item:
                continue
            qty = (s.get("quantity") or "").strip()
            label = f"{item} ({qty})" if qty else item
            grouped["shopping"].append({
                "id": item_hash(folder_name, "shop", label),
                "bucket": "shopping",
                "entity_id": cfg["shopping_entity"],
                "kind": "shop",
                "folder_name": folder_name,
                "date": note_date,
                "note_title": note_title,
                "label": label,
            })

        # 2. Promemoria Geografici
        for lt in data.get("location_triggers", []):
            task_txt = (lt.get("task") or "").strip()
            loc = (lt.get("location") or "").strip()
            cond = (lt.get("condition") or "arrive").strip()
            if not task_txt or not loc:
                continue
            cond_it = "Arrivo" if cond == "arrive" else "Partenza"
            label = f"[{cond_it} @ {loc}] {task_txt}"
            grouped["geofence"].append({
                "id": item_hash(folder_name, "geo", label),
                "bucket": "geofence",
                "entity_id": cfg["geofence_entity"],
                "kind": "geo",
                "folder_name": folder_name,
                "date": note_date,
                "note_title": note_title,
                "label": label,
            })

        # 3. Cose da Fare (Task)
        for t in data.get("tasks", []):
            task_txt = (t.get("task") or "").strip()
            if not task_txt:
                continue
            prio = (t.get("priority") or "media").strip().upper()
            due = (t.get("due_date") or "").strip()
            assignee = (t.get("assignee") or "").strip()
            suffix_parts = []
            if assignee:
                suffix_parts.append(assignee)
            if due:
                suffix_parts.append(f"entro {due}")
            suffix = f" ({', '.join(suffix_parts)})" if suffix_parts else ""
            label = f"[{prio}] {task_txt}{suffix}"
            grouped["tasks"].append({
                "id": item_hash(folder_name, "task", label),
                "bucket": "tasks",
                "entity_id": cfg["tasks_entity"],
                "kind": "task",
                "folder_name": folder_name,
                "date": note_date,
                "note_title": note_title,
                "label": label,
            })

        # 4. Promesse Fatte
        for p in data.get("promises", []):
            comm = (p.get("commitment") or "").strip()
            if not comm:
                continue
            to_whom = (p.get("to_whom") or "").strip()
            deadline = (p.get("deadline") or "").strip()
            prefix = f"[A {to_whom}] " if to_whom else ""
            suffix = f" (entro {deadline})" if deadline else ""
            label = f"{prefix}{comm}{suffix}"
            grouped["promises"].append({
                "id": item_hash(folder_name, "promise", label),
                "bucket": "promises",
                "entity_id": cfg["promises_entity"],
                "kind": "promise",
                "folder_name": folder_name,
                "date": note_date,
                "note_title": note_title,
                "label": label,
            })

    return grouped


def send_selected_ha_items(archive_dir, selected_items, cfg=None):
    """Invia a Home Assistant SOLO gli elementi selezionati non ancora presenti in ha_sync_state.json."""
    if cfg is None:
        cfg = load_ha_config()
    if not cfg["token"]:
        return False, "Token Home Assistant mancante (configura /root/.config/segretaria/ha.env con HA_TOKEN)."

    arch = Path(archive_dir) if archive_dir else resolve_archive_dir()
    if not arch or not arch.exists():
        return False, "Cartella SegretarIA - Archivio non trovata."

    synced_ids = load_ha_sync_state(arch)
    sent_count = 0
    skipped_count = 0

    for item in selected_items:
        iid = item.get("id") or item_hash(item["folder_name"], item["kind"], item["label"])
        if iid in synced_ids:
            skipped_count += 1
            continue
        ha_request(cfg, "POST", "/api/services/todo/add_item", {
            "entity_id": item["entity_id"],
            "item": item["label"],
        })
        synced_ids.add(iid)
        sent_count += 1

    if sent_count > 0:
        save_ha_sync_state(arch, synced_ids)

    return True, (
        f"Inviati manualmente {sent_count} elementi selezionati a Home Assistant"
        + (f" ({skipped_count} già presenti)." if skipped_count else ".")
    )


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
    added_tasks = 0
    added_promises = 0

    def push_todo(entity_id, kind, folder_name, label):
        hid = item_hash(folder_name, kind, label)
        if hid in synced_ids:
            return False
        if dry_run:
            print(f"[DRY-RUN] -> {entity_id}: {label}")
        else:
            ha_request(cfg, "POST", "/api/services/todo/add_item", {
                "entity_id": entity_id,
                "item": label,
            })
            synced_ids.add(hid)
        return True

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
            if push_todo(cfg["shopping_entity"], "shop", folder_name, label):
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
            if push_todo(cfg["geofence_entity"], "geo", folder_name, label):
                added_geo += 1

        # 3. Cose da Fare (Task)
        for t in data.get("tasks", []):
            task_txt = (t.get("task") or "").strip()
            if not task_txt:
                continue
            prio = (t.get("priority") or "media").strip().upper()
            due = (t.get("due_date") or "").strip()
            assignee = (t.get("assignee") or "").strip()
            suffix_parts = []
            if assignee:
                suffix_parts.append(assignee)
            if due:
                suffix_parts.append(f"entro {due}")
            suffix = f" ({', '.join(suffix_parts)})" if suffix_parts else ""
            label = f"[{prio}] {task_txt}{suffix}"
            if push_todo(cfg["tasks_entity"], "task", folder_name, label):
                added_tasks += 1

        # 4. Promesse Fatte
        for p in data.get("promises", []):
            comm = (p.get("commitment") or "").strip()
            if not comm:
                continue
            to_whom = (p.get("to_whom") or "").strip()
            deadline = (p.get("deadline") or "").strip()
            prefix = f"[A {to_whom}] " if to_whom else ""
            suffix = f" (entro {deadline})" if deadline else ""
            label = f"{prefix}{comm}{suffix}"
            if push_todo(cfg["promises_entity"], "promise", folder_name, label):
                added_promises += 1

    if not dry_run and (added_shop > 0 or added_geo > 0 or added_tasks > 0 or added_promises > 0):
        ledger_path.write_text(json.dumps(sorted(synced_ids), ensure_ascii=False, indent=2), encoding="utf-8")

    return True, (
        f"Sincronizzazione completata: +{added_shop} spesa, +{added_geo} geofence, "
        f"+{added_tasks} task, +{added_promises} promesse."
    )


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
