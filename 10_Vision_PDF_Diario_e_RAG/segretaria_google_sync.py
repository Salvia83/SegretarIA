#!/usr/bin/env python3
"""
SegretarIA - Ponte OAuth 2.0 verso Google Calendar & Google Tasks (Episodio 9)
Invia, SOLO dietro conferma manuale dalla Dashboard Streamlit, eventi a
Google Calendar API v3 e promesse/task a Google Tasks API v1.

Nota architetturale trasparente:
  L'API ufficiale di Google Keep (`keep.googleapis.com`) è riservata agli
  amministratori di Google Workspace aziendali (domain-wide delegation) e non è
  disponibile per account Google personali (@gmail.com). Google Tasks API v1
  usa invece lo stesso identico OAuth 2.0 gratuito dell'account Gmail personale
  e sincronizza istantaneamente con l'app Google Tasks e con Google Calendar.

Sicurezza:
  I file segreti (`google_credentials.json` e `google_token.json`) NON vanno
  mai messi nella cartella Syncthing né su GitHub: vivono in
  `/root/.config/segretaria/` (Linux) o `~/.config/segretaria/` (Mac/Windows).
"""

import os
import re
import json
import hashlib
import argparse
from pathlib import Path
from datetime import datetime, date, time, timedelta

try:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    HAS_GOOGLE_LIBS = True
    GOOGLE_IMPORT_ERROR = ""
except ImportError as exc:
    Request = None
    Credentials = None
    InstalledAppFlow = None
    build = None
    HAS_GOOGLE_LIBS = False
    GOOGLE_IMPORT_ERROR = str(exc)

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/tasks",
]

DEFAULT_TIMEZONE = os.environ.get("GOOGLE_TIMEZONE", "Europe/Paris")
DEFAULT_CALENDAR_ID = os.environ.get("GOOGLE_CALENDAR_ID", "primary")
DEFAULT_TASKLIST_TITLE = os.environ.get("GOOGLE_TASKLIST_TITLE", "SegretarIA")

ITALIAN_MONTHS = {
    "gennaio": 1, "gen": 1,
    "febbraio": 2, "feb": 2,
    "marzo": 3, "mar": 3,
    "aprile": 4, "apr": 4,
    "maggio": 5, "mag": 5,
    "giugno": 6, "giu": 6,
    "luglio": 7, "lug": 7,
    "agosto": 8, "ago": 8,
    "settembre": 9, "set": 9,
    "ottobre": 10, "ott": 10,
    "novembre": 11, "nov": 11,
    "dicembre": 12, "dic": 12,
}


def resolve_google_paths():
    """Individua i percorsi di google_credentials.json e google_token.json."""
    env_cred = os.environ.get("GOOGLE_CREDENTIALS_PATH")
    env_tok = os.environ.get("GOOGLE_TOKEN_PATH")

    cred_candidates = [Path(env_cred).expanduser()] if env_cred else []
    cred_candidates.extend([
        Path("/root/.config/segretaria/google_credentials.json"),
        Path.home() / ".config/segretaria/google_credentials.json",
        Path(__file__).resolve().parent.parent / ".google_credentials.json",
    ])

    tok_candidates = [Path(env_tok).expanduser()] if env_tok else []
    tok_candidates.extend([
        Path("/root/.config/segretaria/google_token.json"),
        Path.home() / ".config/segretaria/google_token.json",
        Path(__file__).resolve().parent.parent / ".google_token.json",
    ])

    cred_path = next((p for p in cred_candidates if p.exists()), cred_candidates[0])
    tok_path = next((p for p in tok_candidates if p.exists()), cred_path.with_name("google_token.json"))
    if env_tok:
        tok_path = Path(env_tok).expanduser()
    return cred_path, tok_path


def get_google_status():
    """Restituisce uno stato sintetico pronto per Streamlit e CLI."""
    cred_path, tok_path = resolve_google_paths()
    return {
        "libs_installed": HAS_GOOGLE_LIBS,
        "import_error": GOOGLE_IMPORT_ERROR,
        "credentials_path": str(cred_path),
        "credentials_exists": cred_path.exists(),
        "token_path": str(tok_path),
        "token_exists": tok_path.exists(),
        "timezone": DEFAULT_TIMEZONE,
        "calendar_id": DEFAULT_CALENDAR_ID,
        "tasklist_title": DEFAULT_TASKLIST_TITLE,
    }


def _restrict_file_permissions(path_obj):
    if os.name == "posix" and path_obj.exists():
        try:
            os.chmod(path_obj, 0o600)
        except OSError:
            pass


def load_google_credentials(auto_refresh=True):
    """Carica le credenziali OAuth salvate e aggiorna l'access token se scaduto."""
    if not HAS_GOOGLE_LIBS:
        raise RuntimeError(
            "Librerie Google non installate. Esegui: "
            "pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib"
        )

    cred_path, tok_path = resolve_google_paths()
    if not tok_path.exists():
        raise FileNotFoundError(
            f"Token OAuth non trovato in `{tok_path}`. Esegui prima: python3 segretaria_google_sync.py --auth"
        )

    # Carica gli scope effettivamente salvati nel token per mantenere retrocompatibilità
    # con token esistenti prima dell'eventuale riesecuzione di `--auth`.
    creds = Credentials.from_authorized_user_file(str(tok_path))
    if creds and creds.expired and creds.refresh_token and auto_refresh:
        creds.refresh(Request())
        tok_path.parent.mkdir(parents=True, exist_ok=True)
        tok_path.write_text(creds.to_json(), encoding="utf-8")
        _restrict_file_permissions(tok_path)

    if not creds or not creds.valid:
        raise RuntimeError(
            f"Token Google non valido o revocato in `{tok_path}`. Riautorizza con `--auth`."
        )
    return creds


def authenticate_google(open_browser=True, port=0):
    """Avvia il flusso OAuth 2.0 App Desktop e salva google_token.json con chmod 600."""
    if not HAS_GOOGLE_LIBS:
        raise RuntimeError(
            "Librerie Google non installate. Esegui: "
            "pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib"
        )

    cred_path, tok_path = resolve_google_paths()
    if not cred_path.exists():
        raise FileNotFoundError(
            f"File client OAuth `google_credentials.json` non trovato in `{cred_path}`."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(cred_path), GOOGLE_SCOPES)
    creds = flow.run_local_server(
        port=port,
        open_browser=open_browser,
        access_type="offline",
        prompt="consent",
    )
    tok_path.parent.mkdir(parents=True, exist_ok=True)
    tok_path.write_text(creds.to_json(), encoding="utf-8")
    _restrict_file_permissions(tok_path)
    return tok_path


def get_google_services():
    """Restituisce la coppia `(calendar_service, tasks_service)` autenticata."""
    creds = load_google_credentials(auto_refresh=True)
    calendar_srv = build("calendar", "v3", credentials=creds, cache_discovery=False)
    tasks_srv = build("tasks", "v1", credentials=creds, cache_discovery=False)
    return calendar_srv, tasks_srv


def list_accessible_calendars(cal_srv, include_holidays=False):
    """
    Elenca i calendari accessibili (principale + Gruppo Famiglia / condivisi).
    Se il token non ha ancora lo scope `calendar.readonly` (403 su calendarList),
    ricade su `DEFAULT_CALENDAR_ID` (+ eventuali `GOOGLE_EXTRA_CALENDAR_IDS`) e
    restituisce `(calendars, True)`.
    """
    extra_ids = [
        x.strip()
        for x in os.environ.get("GOOGLE_EXTRA_CALENDAR_IDS", "").split(",")
        if x.strip()
    ]
    calendars = []
    seen_ids = set()
    needs_scope_upgrade = False

    try:
        page_token = None
        while True:
            resp = cal_srv.calendarList().list(pageToken=page_token).execute()
            for item in resp.get("items", []):
                cid = item.get("id", "")
                if not cid or cid in seen_ids:
                    continue
                if not include_holidays and cid.endswith("#holiday@group.v.calendar.google.com"):
                    continue
                if item.get("hidden"):
                    continue
                seen_ids.add(cid)
                calendars.append({
                    "id": cid,
                    "summary": item.get("summaryOverride") or item.get("summary") or cid,
                    "primary": bool(item.get("primary", False)),
                    "access_role": item.get("accessRole", ""),
                })
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
    except Exception:
        needs_scope_upgrade = True
        calendars.append({
            "id": DEFAULT_CALENDAR_ID,
            "summary": "Calendario Principale",
            "primary": True,
            "access_role": "owner",
        })
        seen_ids.add(DEFAULT_CALENDAR_ID)

    for ex_id in extra_ids:
        if ex_id not in seen_ids:
            seen_ids.add(ex_id)
            calendars.append({
                "id": ex_id,
                "summary": ex_id,
                "primary": False,
                "access_role": "extra",
            })

    return calendars, needs_scope_upgrade


def check_google_connection():
    """Verifica connessione reale verso Google Calendar API v3 e Google Tasks API v1."""
    try:
        cal_srv, tasks_srv = get_google_services()
        cal_info = cal_srv.events().list(calendarId=DEFAULT_CALENDAR_ID, maxResults=1).execute()
        tasklists = tasks_srv.tasklists().list(maxResults=20).execute().get("items", [])
        cal_name = cal_info.get("summary", DEFAULT_CALENDAR_ID)
        tz = cal_info.get("timeZone", DEFAULT_TIMEZONE)
        tl_names = [tl.get("title", "") for tl in tasklists if tl.get("title")]
        return True, (
            f"Connessione Google attiva! Calendario: `{cal_name}` (fuso `{tz}`) | "
            f"Liste Tasks trovate ({len(tl_names)}): {', '.join(tl_names) or 'nessuna'}"
        )
    except Exception as exc:
        return False, f"Verifica Google fallita: {exc}"


def resolve_archive_dir():
    """Individua automaticamente la cartella SegretarIA - Archivio."""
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
        Path("./2_Archivio"),
    ])
    for p in candidates:
        if p.exists() and p.is_dir():
            return p
    return None


def make_google_item_id(folder_name, kind, text):
    """Genera un ID stabile per tracciare gli invii senza duplicati."""
    raw = f"{folder_name}|{kind}|{text}".encode("utf-8", errors="ignore")
    return hashlib.sha1(raw).hexdigest()[:16]


def load_google_sync_state(archive_dir):
    """Carica il registro locale degli elementi già inviati a Google."""
    state_file = Path(archive_dir) / "google_sync_state.json"
    default_state = {"events": {}, "tasks": {}}
    if not state_file.exists():
        return default_state
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default_state
        return {
            "events": data.get("events", {}) if isinstance(data.get("events"), dict) else {},
            "tasks": data.get("tasks", {}) if isinstance(data.get("tasks"), dict) else {},
        }
    except Exception:
        return default_state


def save_google_sync_state(archive_dir, state):
    """Salva atomicamente google_sync_state.json dentro la cartella archivio."""
    arch = Path(archive_dir)
    state_file = arch / "google_sync_state.json"
    tmp_file = state_file.with_name(f".{state_file.name}.tmp.{os.getpid()}")
    tmp_file.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_file.replace(state_file)
    return state_file


def _extract_time_from_text(text):
    m = re.search(
        r"(?:\bore\b|\balle\b|\bh\b)?\s*(\d{1,2})[:.](\d{2})\b|\bore\s+(\d{1,2})\b",
        text,
        flags=re.IGNORECASE,
    )
    if not m:
        return None
    if m.group(1) is not None and m.group(2) is not None:
        hh, mm = int(m.group(1)), int(m.group(2))
    else:
        hh, mm = int(m.group(3)), 0
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return time(hh, mm)
    return None


def parse_italian_datetime(datetime_text, fallback_date_str=None):
    """
    Interpreta date e orari italiani estratti da Ollama, ad esempio:
      - "2026-12-08 10:00"
      - "Martedì 8 dicembre 2026 ore 10:00"
      - "10/12/2026 alle 15:30"
      - "Giovedì 12 dicembre ore 09:00"
      - "domani ore 16:00" (relativo a fallback_date_str o oggi)
    Restituisce `(date_obj, time_obj, parsed_ok)`.
    """
    raw = (datetime_text or "").strip()
    low = raw.lower()

    base_ref = date.today()
    if fallback_date_str:
        m_fb = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(fallback_date_str))
        if m_fb:
            try:
                base_ref = date(int(m_fb.group(1)), int(m_fb.group(2)), int(m_fb.group(3)))
            except ValueError:
                pass

    parsed_time = _extract_time_from_text(raw)
    parsed_date = None

    # 1. ISO YYYY-MM-DD
    m_iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", raw)
    if m_iso:
        try:
            parsed_date = date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            parsed_date = None

    # 2. DD/MM/YYYY o DD-MM-YYYY o DD/MM
    if parsed_date is None:
        m_dmy = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", raw)
        if m_dmy:
            dd = int(m_dmy.group(1))
            mm = int(m_dmy.group(2))
            yy_str = m_dmy.group(3)
            if yy_str:
                yy = int(yy_str)
                if yy < 100:
                    yy += 2000
            else:
                yy = base_ref.year
            try:
                parsed_date = date(yy, mm, dd)
            except ValueError:
                parsed_date = None

    # 3. Giorno + nome mese italiano (es. "17 novembre 2026" o "12 dicembre")
    if parsed_date is None:
        months_alt = "|".join(sorted(ITALIAN_MONTHS.keys(), key=len, reverse=True))
        m_it = re.search(rf"\b(\d{{1,2}})\s+({months_alt})(?:\s+(\d{{4}}))?\b", low)
        if m_it:
            dd = int(m_it.group(1))
            mm = ITALIAN_MONTHS[m_it.group(2)]
            yy = int(m_it.group(3)) if m_it.group(3) else base_ref.year
            try:
                parsed_date = date(yy, mm, dd)
                if not m_it.group(3) and parsed_date < base_ref - timedelta(days=30):
                    parsed_date = date(yy + 1, mm, dd)
            except ValueError:
                parsed_date = None

    # 4. Parole relative comuni
    if parsed_date is None:
        if "dopodomani" in low:
            parsed_date = base_ref + timedelta(days=2)
        elif "domani" in low:
            parsed_date = base_ref + timedelta(days=1)
        elif "oggi" in low:
            parsed_date = base_ref

    parsed_ok = parsed_date is not None
    if parsed_date is None:
        parsed_date = base_ref
    if parsed_time is None:
        parsed_time = time(9, 0)

    return parsed_date, parsed_time, parsed_ok


def get_or_create_tasklist(tasks_service, title=DEFAULT_TASKLIST_TITLE):
    """Trova una lista Google Tasks per titolo o la crea se assente."""
    resp = tasks_service.tasklists().list(maxResults=50).execute()
    for tl in resp.get("items", []):
        if tl.get("title", "").strip().lower() == title.strip().lower():
            return tl["id"], tl["title"]
    created = tasks_service.tasklists().insert(body={"title": title.strip()}).execute()
    return created["id"], created.get("title", title)


def send_calendar_event(
    archive_dir,
    item_id,
    title,
    start_dt,
    duration_min=60,
    location="",
    description="",
    calendar_id=DEFAULT_CALENDAR_ID,
    timezone_name=DEFAULT_TIMEZONE,
):
    """Crea un evento su Google Calendar API v3 e salva il riferimento anti-duplicato."""
    state = load_google_sync_state(archive_dir)
    if item_id in state["events"]:
        existing = state["events"][item_id]
        return False, f"Evento già inviato in precedenza ({existing.get('title', title)}).", existing

    cal_srv, _ = get_google_services()
    end_dt = start_dt + timedelta(minutes=max(15, int(duration_min)))
    body = {
        "summary": title.strip() or "Promemoria SegretarIA",
        "description": (description or "").strip(),
        "start": {
            "dateTime": start_dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": timezone_name,
        },
        "end": {
            "dateTime": end_dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": timezone_name,
        },
    }
    if location and location.strip():
        body["location"] = location.strip()

    created = cal_srv.events().insert(calendarId=calendar_id, body=body).execute()
    record = {
        "google_event_id": created.get("id", ""),
        "html_link": created.get("htmlLink", ""),
        "title": body["summary"],
        "start": body["start"]["dateTime"],
        "sent_at": datetime.now().isoformat(timespec="seconds"),
    }
    state["events"][item_id] = record
    save_google_sync_state(archive_dir, state)
    return True, f"Evento creato su Google Calendar: {body['summary']}", record


def send_google_task(
    archive_dir,
    item_id,
    title,
    notes="",
    due_date=None,
    tasklist_title=DEFAULT_TASKLIST_TITLE,
):
    """Crea un task su Google Tasks API v1 nella lista dedicata e aggiorna google_sync_state.json."""
    state = load_google_sync_state(archive_dir)
    if item_id in state["tasks"]:
        existing = state["tasks"][item_id]
        return False, f"Task già inviato in precedenza ({existing.get('title', title)}).", existing

    _, tasks_srv = get_google_services()
    tl_id, tl_name = get_or_create_tasklist(tasks_srv, title=tasklist_title)

    body = {
        "title": title.strip()[:1024] or "Attività SegretarIA",
    }
    if notes and notes.strip():
        body["notes"] = notes.strip()[:8000]
    if isinstance(due_date, date):
        body["due"] = f"{due_date.isoformat()}T00:00:00.000Z"

    created = tasks_srv.tasks().insert(tasklist=tl_id, body=body).execute()
    record = {
        "google_task_id": created.get("id", ""),
        "tasklist_id": tl_id,
        "tasklist_title": tl_name,
        "title": body["title"],
        "sent_at": datetime.now().isoformat(timespec="seconds"),
    }
    state["tasks"][item_id] = record
    save_google_sync_state(archive_dir, state)
    return True, f"Creato in Google Tasks ({tl_name}): {body['title']}", record


def collect_archive_google_items(archive_dir):
    """Estrae da `analisi.json` tutti gli eventi Calendar e le Promesse/Task eleggibili."""
    arch = Path(archive_dir)
    events = []
    tasks = []
    if not arch.exists():
        return events, tasks

    completion_file = arch / "stato_completati.json"
    done_state = {}
    if completion_file.exists():
        try:
            done_state = json.loads(completion_file.read_text(encoding="utf-8"))
        except Exception:
            done_state = {}

    for folder in sorted(arch.iterdir(), key=lambda p: p.name, reverse=True):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        an_file = folder / "analisi.json"
        if not an_file.exists():
            continue
        try:
            data = json.loads(an_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        note_date = folder.name.split("_")[0] if "_" in folder.name else folder.name
        note_title = data.get("title") or folder.name

        for idx, ev in enumerate(data.get("calendar_events", [])):
            ev_title = str(ev.get("title", "")).strip()
            if not ev_title:
                continue
            dt_text = str(ev.get("datetime_text", "")).strip()
            parsed_d, parsed_t, parsed_ok = parse_italian_datetime(dt_text, fallback_date_str=note_date)
            events.append({
                "item_id": make_google_item_id(folder.name, f"gcal_{idx}", f"{ev_title}|{dt_text}"),
                "folder_name": folder.name,
                "note_date": note_date,
                "note_title": note_title,
                "title": ev_title,
                "datetime_text": dt_text,
                "parsed_date": parsed_d,
                "parsed_time": parsed_t,
                "parsed_ok": parsed_ok,
                "location": str(ev.get("location", "")).strip(),
                "description": str(ev.get("description", "")).strip(),
            })

        for idx, p in enumerate(data.get("promises", [])):
            comm = str(p.get("commitment", "")).strip()
            if not comm:
                continue
            chk_id = hashlib.sha1(f"{folder.name}|promise_{idx}|{comm}".encode("utf-8", errors="ignore")).hexdigest()[:14]
            if done_state.get(chk_id, False):
                continue
            to_whom = str(p.get("to_whom", "Interlocutore")).strip()
            dl = str(p.get("deadline", "")).strip()
            d_obj, _t, d_ok = parse_italian_datetime(dl, fallback_date_str=note_date) if dl else (None, None, False)
            tasks.append({
                "item_id": make_google_item_id(folder.name, f"gtask_promise_{idx}", comm),
                "kind": "Promessa",
                "folder_name": folder.name,
                "note_date": note_date,
                "note_title": note_title,
                "title": f"[Promessa -> {to_whom}] {comm}",
                "notes": f"Origine: {note_date} — {note_title}" + (f"\nScadenza citata: {dl}" if dl else ""),
                "due_text": dl,
                "due_date": d_obj if d_ok else None,
            })

        for idx, t in enumerate(data.get("tasks", [])):
            tdesc = str(t.get("task", "")).strip()
            if not tdesc:
                continue
            chk_id = hashlib.sha1(f"{folder.name}|task_{idx}|{tdesc}".encode("utf-8", errors="ignore")).hexdigest()[:14]
            if done_state.get(chk_id, False):
                continue
            prio = str(t.get("priority", "media")).upper()
            due = str(t.get("due_date", "")).strip()
            d_obj, _t, d_ok = parse_italian_datetime(due, fallback_date_str=note_date) if due else (None, None, False)
            tasks.append({
                "item_id": make_google_item_id(folder.name, f"gtask_task_{idx}", tdesc),
                "kind": f"Task {prio}",
                "folder_name": folder.name,
                "note_date": note_date,
                "note_title": note_title,
                "title": f"[{prio}] {tdesc}",
                "notes": f"Origine: {note_date} — {note_title}" + (f"\nScadenza: {due}" if due else ""),
                "due_text": due,
                "due_date": d_obj if d_ok else None,
            })

    return events, tasks


def main():
    parser = argparse.ArgumentParser(
        description="SegretarIA - Ponte OAuth 2.0 Google Calendar & Google Tasks (Episodio 9)"
    )
    parser.add_argument("--auth", action="store_true", help="Esegue l'autenticazione OAuth 2.0 e salva google_token.json")
    parser.add_argument("--no-browser", action="store_true", help="Con --auth, stampa l'URL OAuth invece di aprire il browser automaticamente")
    parser.add_argument("--port", type=int, default=0, help="Porta locale per callback OAuth (default: porta libera casuale)")
    parser.add_argument("--check", action="store_true", help="Verifica credenziali e connessione a Calendar + Tasks")
    parser.add_argument("--list-pending", action="store_true", help="Elenca eventi e task trovati in archivio non ancora inviati")
    parser.add_argument("--archive", help="Percorso esplicito della cartella Archivio")
    args = parser.parse_args()

    st = get_google_status()
    if args.auth:
        tok_path = authenticate_google(open_browser=not args.no_browser, port=args.port)
        print(f"[+] Autenticazione Google completata! Token salvato in: {tok_path}")
        ok, msg = check_google_connection()
        print(f"[{'+' if ok else '-'}] {msg}")
        raise SystemExit(0 if ok else 1)

    if args.check:
        print(f"[*] Librerie Google : {'OK' if st['libs_installed'] else 'MANCANTI (' + st['import_error'] + ')'}")
        print(f"[*] Client Secret   : {st['credentials_path']} ({'OK' if st['credentials_exists'] else 'ASSENTE'})")
        print(f"[*] Token OAuth     : {st['token_path']} ({'OK' if st['token_exists'] else 'ASSENTE'})")
        if not st["libs_installed"] or not st["credentials_exists"] or not st["token_exists"]:
            raise SystemExit(1)
        ok, msg = check_google_connection()
        print(f"[{'+' if ok else '-'}] {msg}")
        raise SystemExit(0 if ok else 1)

    if args.list_pending:
        arch = Path(args.archive).expanduser() if args.archive else resolve_archive_dir()
        if not arch or not arch.exists():
            print("[-] Cartella Archivio non trovata.")
            raise SystemExit(1)
        events, tasks = collect_archive_google_items(arch)
        gstate = load_google_sync_state(arch)
        pending_ev = [e for e in events if e["item_id"] not in gstate["events"]]
        pending_tk = [t for t in tasks if t["item_id"] not in gstate["tasks"]]
        print(f"📁 Archivio: {arch}")
        print(f"📅 Eventi Calendar in attesa: {len(pending_ev)} (su {len(events)} totali)")
        for e in pending_ev:
            print(f"   • [{e['note_date']}] {e['title']} | '{e['datetime_text']}' -> {e['parsed_date']} {e['parsed_time'].strftime('%H:%M')}")
        print(f"✅ Promesse/Task per Google Tasks in attesa: {len(pending_tk)} (su {len(tasks)} totali)")
        for t in pending_tk:
            print(f"   • [{t['note_date']}] {t['title']}")
        return

    parser.print_help()


if __name__ == "__main__":
    main()
