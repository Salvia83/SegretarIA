#!/usr/bin/env python3
"""
SegretarIA - Glossario Personalizzato & Rielaborazione Trascrizioni (Episodio 9)
Gestisce il file condiviso `glossario.json` (sincronizzato via Syncthing dentro
SegretarIA - Archivio / 2_Archivio) per migliorare su 3 livelli l'accuratezza
di nomi propri, aziende, luoghi e termini tecnici:
  1. Whisper: `hotwords` e `initial_prompt` compatti (< 224 token)
  2. Post-trascrizione: sostituzioni deterministiche (sbagliato -> corretto)
  3. Ollama: blocco di normalizzazione contestuale nel prompt

Fornisce inoltre il meccanismo di coda selettiva (`requeue_for_ollama`) che
elimina `analisi.json` e `appunto.md` lasciando intatti `trascrizione.txt` e audio,
e l'applicazione controllata sullo storico (`apply_glossary_to_archive`).
"""

import os
import re
import json
import argparse
from pathlib import Path
from datetime import date, datetime

TRANSCRIPT_BODY_MARKER = "📝 TRASCRIZIONE DETTAGLIATA:"


def _candidate_archive_dirs(archive_dir=None):
    candidates = []
    if archive_dir:
        candidates.append(Path(archive_dir))
    env_dir = os.environ.get("SEGRETARIA_ARCHIVE_DIR")
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend([
        Path("/root/SegretarIA/2_Archivio"),
        Path("/root/SegretarIA - Archivio"),
        Path.home() / "SyncThing/SegretarIA - Archivio",
        Path.home() / "Syncthing/SegretarIA - Archivio",
        Path.home() / "SyncMela/SegretarIA/2_Archivio",
        Path("E:/Syncthing/SegretarIA - Archivio"),
        Path("D:/Syncthing/SegretarIA - Archivio"),
        Path("C:/Syncthing/SegretarIA - Archivio"),
        Path("./2_Archivio"),
        Path(__file__).resolve().parent.parent / "2_Archivio",
    ])
    return candidates


def resolve_glossary_path(archive_dir=None, input_dir=None):
    """Individua il percorso canonico o esistente di glossario.json."""
    env_path = os.environ.get("SEGRETARIA_GLOSSARY_PATH")
    if env_path:
        return Path(env_path).expanduser()

    if archive_dir is not None:
        return Path(archive_dir) / "glossario.json"

    arch_candidates = _candidate_archive_dirs(None)
    for arch in arch_candidates:
        gpath = arch / "glossario.json"
        if gpath.exists():
            return gpath

    if input_dir:
        in_g = Path(input_dir) / "glossario.json"
        if in_g.exists():
            return in_g

    cfg_g = Path.home() / ".config/segretaria/glossario.json"
    if cfg_g.exists():
        return cfg_g

    for arch in arch_candidates:
        if arch.exists() and arch.is_dir():
            return arch / "glossario.json"

    if input_dir and Path(input_dir).exists():
        return Path(input_dir) / "glossario.json"

    return cfg_g


def _normalize_date_str(val):
    raw = str(val or "").strip()
    if not raw:
        return ""
    try:
        return date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        return ""


def normalize_glossary(raw_data):
    """Normalizza la struttura del glossario garantendo tipi puliti e nessun duplicato."""
    data = raw_data if isinstance(raw_data, dict) else {}

    seen_terms = set()
    terms = []
    for item in data.get("terms", []):
        val = str(item).strip()
        if not val:
            continue
        low = val.lower()
        if low not in seen_terms:
            seen_terms.add(low)
            terms.append(val)

    replacements = {}
    raw_rep = data.get("replacements", {})
    if isinstance(raw_rep, dict):
        for k, v in raw_rep.items():
            wrong = str(k).strip()
            correct = str(v).strip()
            if wrong and correct and wrong.lower() != correct.lower():
                replacements[wrong] = correct

    notes = {}
    raw_notes = data.get("notes", {})
    if isinstance(raw_notes, dict):
        for k, v in raw_notes.items():
            term = str(k).strip()
            note = str(v).strip()
            if term and note:
                notes[term] = note

    temp_map = {}
    for entry in data.get("temporary_terms", []):
        if not isinstance(entry, dict):
            continue
        term = str(entry.get("term", "")).strip()
        exp = _normalize_date_str(entry.get("expires_at", ""))
        if not term or not exp:
            continue
        label = str(entry.get("label", "")).strip()
        note = str(entry.get("note", "")).strip()
        low = term.lower()
        prev = temp_map.get(low)
        if prev is None or exp >= prev["expires_at"]:
            temp_map[low] = {
                "term": term,
                "expires_at": exp,
                "label": label,
                "note": note,
            }

    return {
        "terms": terms,
        "replacements": replacements,
        "notes": notes,
        "temporary_terms": list(temp_map.values()),
    }


def load_glossary(archive_dir=None, input_dir=None):
    """Carica e normalizza glossario.json (restituisce struttura vuota se assente)."""
    gpath = resolve_glossary_path(archive_dir=archive_dir, input_dir=input_dir)
    if not gpath.exists():
        return {"terms": [], "replacements": {}, "notes": {}, "temporary_terms": []}
    try:
        raw = json.loads(gpath.read_text(encoding="utf-8"))
        return normalize_glossary(raw)
    except Exception:
        return {"terms": [], "replacements": {}, "notes": {}, "temporary_terms": []}


def save_glossary(glossary_data, archive_dir=None):
    """Salva atomicamente glossario.json in formato leggibile UTF-8."""
    gpath = resolve_glossary_path(archive_dir=archive_dir)
    gpath.parent.mkdir(parents=True, exist_ok=True)
    normalized = normalize_glossary(glossary_data)
    tmp_path = gpath.with_name(f".{gpath.name}.tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(gpath)
    return gpath


def _resolve_today_iso(today=None):
    if isinstance(today, datetime):
        return today.date().isoformat()
    if isinstance(today, date):
        return today.isoformat()
    if isinstance(today, str) and today.strip():
        return _normalize_date_str(today) or date.today().isoformat()
    return date.today().isoformat()


def split_temporary_terms(glossary, today=None):
    """Divide i termini temporanei in `(active_list, expired_list)` rispetto a `today`."""
    g = normalize_glossary(glossary)
    today_iso = _resolve_today_iso(today)
    active = []
    expired = []
    for entry in g["temporary_terms"]:
        if entry["expires_at"] >= today_iso:
            active.append(entry)
        else:
            expired.append(entry)
    return active, expired


def parse_bulk_terms_text(raw_text):
    """Estrae una lista pulita e deduplicata da testo su righe, virgole o punto e virgola."""
    if not raw_text:
        return []
    tokens = re.split(r"[\r\n,;]+", str(raw_text))
    cleaned = []
    seen = set()
    for tok in tokens:
        t = re.sub(r"^\s*[-*•\u2022]+\s*", "", tok).strip()
        if not t:
            continue
        low = t.lower()
        if low not in seen:
            seen.add(low)
            cleaned.append(t)
    return cleaned


def add_temporary_terms(glossary, raw_terms, expires_at, label="", note=""):
    """Aggiunge o aggiorna uno o più termini temporanei con data di scadenza."""
    g = normalize_glossary(glossary)
    exp_iso = _resolve_today_iso(expires_at)
    if isinstance(raw_terms, str):
        items = parse_bulk_terms_text(raw_terms)
    else:
        items = parse_bulk_terms_text("\n".join(str(x) for x in raw_terms))
    if not items:
        return g, 0

    existing = {e["term"].lower(): dict(e) for e in g["temporary_terms"]}
    added = 0
    for term in items:
        low = term.lower()
        existing[low] = {
            "term": term,
            "expires_at": exp_iso,
            "label": str(label or "").strip(),
            "note": str(note or "").strip(),
        }
        added += 1

    g["temporary_terms"] = list(existing.values())
    return normalize_glossary(g), added


def purge_expired_temporary_terms(glossary, today=None):
    """Rimuove tutti i termini temporanei già scaduti e restituisce `(glossary, removed_count)`."""
    g = normalize_glossary(glossary)
    active, expired = split_temporary_terms(g, today=today)
    g["temporary_terms"] = active
    return g, len(expired)


def _collect_preferred_terms(glossary, max_terms=60, today=None):
    """
    Unisce in ordine prioritario:
      1. Termini temporanei ATTIVI (es. espositori fiera)
      2. Termini permanenti `terms`
      3. Forme corrette delle sostituzioni `replacements`
    Ignora sempre i termini temporanei scaduti.
    """
    g = normalize_glossary(glossary)
    active_temp, _expired = split_temporary_terms(g, today=today)
    ordered = []
    seen = set()
    candidates = (
        [e["term"] for e in active_temp]
        + list(g["terms"])
        + list(g["replacements"].values())
    )
    for t in candidates:
        low = t.lower()
        if low not in seen:
            seen.add(low)
            ordered.append(t)
        if len(ordered) >= max_terms:
            break
    return ordered


def build_whisper_hints(glossary, max_terms=60, max_prompt_chars=450, today=None):
    """
    Costruisce `(hotwords_str, initial_prompt_str)` compatti per Whisper,
    dando priorità ai termini temporanei attivi e restando sotto i 224 token.
    """
    preferred = _collect_preferred_terms(glossary, max_terms=max_terms, today=today)
    if not preferred:
        return "", ""

    hotwords_items = []
    hw_chars = 0
    for term in preferred:
        cost = len(term) + (2 if hotwords_items else 0)
        if hw_chars + cost > max_prompt_chars:
            break
        hotwords_items.append(term)
        hw_chars += cost

    hotwords_str = ", ".join(hotwords_items)
    prefix = "Termini, nomi e aziende citati: "
    budget = max(80, max_prompt_chars - len(prefix) - 1)
    prompt_items = []
    p_chars = 0
    for term in hotwords_items:
        cost = len(term) + (2 if prompt_items else 0)
        if p_chars + cost > budget:
            break
        prompt_items.append(term)
        p_chars += cost

    initial_prompt_str = f"{prefix}{', '.join(prompt_items)}." if prompt_items else ""
    return hotwords_str, initial_prompt_str


def _compile_replacement_rules(replacements):
    rules = []
    for wrong, correct in sorted(replacements.items(), key=lambda kv: len(kv[0]), reverse=True):
        wrong_s = str(wrong).strip()
        correct_s = str(correct).strip()
        if not wrong_s or not correct_s:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(wrong_s)}(?!\w)", flags=re.IGNORECASE)
        rules.append((wrong_s, correct_s, pattern))
    return rules


def apply_replacements_to_text(text, replacements):
    """
    Applica sostituzioni deterministiche case-insensitive su confine di parola.
    Se il testo contiene l'intestazione standard `📝 TRASCRIZIONE DETTAGLIATA:`,
    preserva intatta tutta l'intestazione (nomi file e statistiche) e modifica solo il corpo.
    Restituisce `(new_text, counts_dict)`.
    """
    if not text or not replacements:
        return text, {}

    rules = _compile_replacement_rules(replacements)
    if not rules:
        return text, {}

    if TRANSCRIPT_BODY_MARKER in text:
        idx = text.index(TRANSCRIPT_BODY_MARKER) + len(TRANSCRIPT_BODY_MARKER)
        header = text[:idx]
        body = text[idx:]
    else:
        header = ""
        body = text

    counts = {}
    new_body = body
    for wrong_s, correct_s, pattern in rules:
        new_body, n = pattern.subn(lambda _m, c=correct_s: c, new_body)
        if n > 0:
            counts[f"{wrong_s} -> {correct_s}"] = counts.get(f"{wrong_s} -> {correct_s}", 0) + n

    return header + new_body, counts


def build_ollama_glossary_block(glossary, max_terms=60, max_chars=900, today=None):
    """Crea un blocco compatto da iniettare nel prompt utente di Ollama (inclusi temporanei attivi)."""
    g = normalize_glossary(glossary)
    active_temp, _expired = split_temporary_terms(g, today=today)
    temp_notes = {}
    for e in active_temp:
        extra = " — ".join(p for p in (e.get("label", ""), e.get("note", "")) if p)
        if extra:
            temp_notes[e["term"]] = extra

    preferred = _collect_preferred_terms(g, max_terms=max_terms, today=today)
    if not preferred and not g["replacements"] and not g["notes"]:
        return ""

    lines = [
        "[GLOSSARIO PERSONALIZZATO - USA QUESTA GRAFIA ESATTA PER NOMI PROPRI, AZIENDE E SIGLE]",
    ]
    used_chars = len(lines[0])

    if preferred:
        term_parts = []
        for t in preferred:
            note = temp_notes.get(t) or g["notes"].get(t, "")
            piece = f"{t} ({note})" if note else t
            cost = len(piece) + 2
            if used_chars + cost > max_chars - 120:
                break
            term_parts.append(piece)
            used_chars += cost
        if term_parts:
            line = "Nomi e termini di riferimento: " + ", ".join(term_parts)
            lines.append(line)
            used_chars += len(line)

    if g["replacements"]:
        rep_parts = []
        for wrong, correct in sorted(g["replacements"].items(), key=lambda kv: kv[0].lower()):
            piece = f"{wrong} -> {correct}"
            cost = len(piece) + 2
            if used_chars + cost > max_chars - 40:
                break
            rep_parts.append(piece)
            used_chars += cost
        if rep_parts:
            lines.append("Correzioni fonetiche note: " + "; ".join(rep_parts))

    lines.append("[/GLOSSARIO PERSONALIZZATO]")
    return "\n".join(lines)


def requeue_for_ollama(folder_path):
    """
    Rimuove `analisi.json` e `appunto.md` dalla cartella della nota lasciando
    intatti `trascrizione.txt` e audio, così al prossimo ciclo il Dell salta
    Whisper e rigenera l'estrazione Ollama. Restituisce i nomi dei file eliminati.
    """
    folder = Path(folder_path)
    removed = []
    for name in ("analisi.json", "appunto.md"):
        target = folder / name
        if target.exists() and target.is_file():
            target.unlink()
            removed.append(name)
    return removed


def apply_glossary_to_archive(archive_dir, replacements, dry_run=False, requeue=False):
    """
    Scansiona `*/trascrizione.txt` dentro `archive_dir` e applica `replacements`.
    Restituisce un dizionario riepilogativo con i dettagli delle cartelle toccate.
    """
    arch = Path(archive_dir)
    report = {
        "scanned_files": 0,
        "modified_files": 0,
        "total_replacements": 0,
        "requeued_folders": 0,
        "dry_run": bool(dry_run),
        "details": [],
    }
    if not arch.exists() or not replacements:
        return report

    for folder in sorted(arch.iterdir(), key=lambda p: p.name):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        txt_path = folder / "trascrizione.txt"
        if not txt_path.exists():
            continue

        report["scanned_files"] += 1
        original = txt_path.read_text(encoding="utf-8", errors="replace")
        updated, counts = apply_replacements_to_text(original, replacements)
        if not counts or updated == original:
            continue

        changes_here = sum(counts.values())
        report["modified_files"] += 1
        report["total_replacements"] += changes_here

        removed_files = []
        if not dry_run:
            tmp_txt = txt_path.with_name(f".{txt_path.name}.tmp.{os.getpid()}")
            tmp_txt.write_text(updated, encoding="utf-8")
            tmp_txt.replace(txt_path)
            if requeue:
                removed_files = requeue_for_ollama(folder)
                if removed_files:
                    report["requeued_folders"] += 1

        report["details"].append({
            "folder": folder.name,
            "changes": changes_here,
            "rules_matched": counts,
            "requeued_removed": removed_files,
        })

    return report


def main():
    parser = argparse.ArgumentParser(
        description="SegretarIA - Gestione Glossario Personalizzato (Episodio 9)"
    )
    parser.add_argument("--archive", help="Percorso esplicito della cartella Archivio")
    parser.add_argument("--init", action="store_true", help="Crea un glossario.json iniziale di esempio se assente")
    parser.add_argument("--show", action="store_true", help="Mostra il percorso e il contenuto attuale di glossario.json")
    parser.add_argument("--apply-history", action="store_true", help="Applica le sostituzioni fisse allo storico trascrizione.txt")
    parser.add_argument("--dry-run", action="store_true", help="Simula --apply-history senza modificare file")
    parser.add_argument("--requeue", action="store_true", help="Con --apply-history, elimina analisi.json/appunto.md dalle cartelle modificate")
    parser.add_argument("--purge-expired", action="store_true", help="Rimuove da glossario.json i termini temporanei già scaduti")
    args = parser.parse_args()

    arch_dir = Path(args.archive).expanduser() if args.archive else None
    gpath = resolve_glossary_path(archive_dir=arch_dir)

    if args.init:
        if gpath.exists():
            print(f"[=] Glossario già esistente: {gpath}")
        else:
            sample = {
                "terms": [
                    "SegretarIA",
                    "Proxmox",
                    "Syncthing",
                    "Home Assistant",
                    "SolarTech Italia",
                    "FRITZ!Box",
                ],
                "replacements": {
                    "prosmox": "Proxmox",
                    "sintin": "Syncthing",
                    "solartec": "SolarTech Italia",
                    "fritz box": "FRITZ!Box",
                },
                "notes": {
                    "SolarTech Italia": "Azienda partner impianti fotovoltaici",
                    "SegretarIA": "Nome del progetto locale",
                },
                "temporary_terms": [],
            }
            saved = save_glossary(sample, archive_dir=arch_dir)
            print(f"[+] Creato glossario iniziale: {saved}")

    glossary = load_glossary(archive_dir=arch_dir)
    if args.purge_expired:
        glossary, rem_n = purge_expired_temporary_terms(glossary)
        if rem_n > 0:
            save_glossary(glossary, archive_dir=arch_dir)
        print(f"[🧹] Rimossi {rem_n} termini temporanei scaduti.")

    active_temp, expired_temp = split_temporary_terms(glossary)
    if args.show or (not args.init and not args.apply_history and not args.purge_expired):
        print(f"📖 Percorso glossario: {gpath} ({'presente' if gpath.exists() else 'non ancora creato'})")
        print(f"   Temporanei attivi ({len(active_temp)}):")
        for e in active_temp:
            lbl = f" [{e['label']}]" if e.get("label") else ""
            print(f"     ⏱️ {e['term']}{lbl} -> fino al {e['expires_at']}")
        if expired_temp:
            print(f"   Temporanei scaduti ({len(expired_temp)}, ignorati automaticamente)")
        print(f"   Termini permanenti ({len(glossary['terms'])}): {', '.join(glossary['terms']) if glossary['terms'] else '—'}")
        print(f"   Sostituzioni ({len(glossary['replacements'])}):")
        for k, v in glossary["replacements"].items():
            print(f"     • {k} -> {v}")
        hw, ip = build_whisper_hints(glossary)
        print(f"   Whisper hotwords: {hw or '—'}")
        print(f"   Whisper prompt  : {ip or '—'}")

    if args.apply_history:
        target_arch = arch_dir or gpath.parent
        rep = apply_glossary_to_archive(
            target_arch,
            glossary["replacements"],
            dry_run=args.dry_run,
            requeue=args.requeue,
        )
        mode = "SIMULAZIONE (dry-run)" if rep["dry_run"] else "APPLICATO"
        print(f"\n[{mode}] File scansionati: {rep['scanned_files']} | Modificati: {rep['modified_files']} | Sostituzioni totali: {rep['total_replacements']}")
        if rep["requeued_folders"]:
            print(f"   Cartelle rimesse in coda Ollama: {rep['requeued_folders']}")
        for d in rep["details"]:
            print(f"   • {d['folder']}: {d['changes']} sostituzioni {d['rules_matched']}")


if __name__ == "__main__":
    main()
