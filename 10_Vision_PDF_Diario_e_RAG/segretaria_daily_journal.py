#!/usr/bin/env python3
"""
SegretarIA - Collettore Diario Giornaliero Automatico (Ep. 10 — Data Collector)
Raccoglie per ogni giornata:
  1. Home Assistant: zone/presenza (Pixel 8 Pro), soste geocodificate,
     sonno/recupero/attività Garmin Enduro 3 e meteo locale.
  2. Google Calendar: eventi del calendario principale e dei calendari
     condivisi accessibili (es. Gruppo Famiglia), con supporto backfill storico.

Salva in `<SegretarIA - Archivio>/_diario_giornaliero/YYYY-MM-DD.json` e `.md`
eseguendo merge sicuro (preserva eventuali dati Home Assistant già salvati in
giornate più vecchie della retention del recorder di Home Assistant).
"""

import os
import re
import sys
import math
import json
import argparse
import urllib.request
import urllib.parse
from pathlib import Path
from collections import defaultdict
from datetime import datetime, date, time, timedelta, timezone
from zoneinfo import ZoneInfo

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import segretaria_google_sync as gsync

DEFAULT_TZ_NAME = os.environ.get("SEGRETARIA_TIMEZONE", gsync.DEFAULT_TIMEZONE or "Europe/Paris")
JOURNAL_SUBDIR = "_diario_giornaliero"

HA_PERSON_ENTITY = os.environ.get("HA_PERSON_ENTITY", "person.il_tuo_nome")
HA_GEOCODED_ENTITY = os.environ.get("HA_GEOCODED_ENTITY", "sensor.smartphone_geocoded_location")
HA_WEATHER_ENTITY = os.environ.get("HA_WEATHER_ENTITY", "weather.forecast_home")

GARMIN_ENTITY_MAP = {
    "sleep_score": "sensor.garmin_connect_sleep_score",
    "sleep_total_min": "sensor.garmin_connect_total_sleep_duration",
    "sleep_deep_min": "sensor.garmin_connect_deep_sleep",
    "sleep_rem_min": "sensor.garmin_connect_rem_sleep",
    "sleep_light_min": "sensor.garmin_connect_light_sleep",
    "sleep_awake_min": "sensor.garmin_connect_awake_duration",
    "bedtime": "sensor.garmin_connect_bedtime",
    "wake_time": "sensor.garmin_connect_wake_time",
    "body_battery_high": "sensor.garmin_connect_body_battery_highest",
    "body_battery_low": "sensor.garmin_connect_body_battery_lowest",
    "body_battery_charged": "sensor.garmin_connect_body_battery_charged",
    "body_battery_drained": "sensor.garmin_connect_body_battery_drained",
    "training_readiness": "sensor.garmin_connect_morning_training_readiness",
    "hrv_avg_ms": "sensor.garmin_connect_hrv_last_night_average",
    "hrv_status": "sensor.garmin_connect_hrv_status",
    "resting_hr_bpm": "sensor.garmin_connect_resting_heart_rate",
    "stress_avg": "sensor.garmin_connect_avg_stress_level",
    "stress_max": "sensor.garmin_connect_max_stress_level",
    "spo2_avg_pct": "sensor.garmin_connect_average_spo2",
    "weight_kg": "sensor.garmin_connect_weight_2",
    "steps": "sensor.garmin_connect_total_steps",
    "distance_m": "sensor.garmin_connect_total_distance_mtr",
    "active_kcal": "sensor.garmin_connect_active_kilocalories",
    "intensity_min": "sensor.garmin_connect_intensity_minutes",
}

WEATHER_LABELS_IT = {
    "clear-night": "Notte serena",
    "cloudy": "Nuvoloso",
    "fog": "Nebbia",
    "hail": "Grandine",
    "lightning": "Temporale",
    "lightning-rainy": "Temporale con pioggia",
    "partlycloudy": "Parzialmente nuvoloso",
    "pouring": "Pioggia intensa",
    "rainy": "Pioggia",
    "snowy": "Neve",
    "snowy-rainy": "Neve e pioggia",
    "sunny": "Soleggiato",
    "windy": "Ventoso",
    "windy-variant": "Ventoso/variabile",
    "exceptional": "Condizioni particolari",
}

INVALID_STATES = {"", "unknown", "unavailable", "none", "null"}

COUNTRY_NAME_TO_ISO = {
    "italia": "IT",
    "italy": "IT",
    "francia": "FR",
    "france": "FR",
    "spagna": "ES",
    "spain": "ES",
    "españa": "ES",
    "svizzera": "CH",
    "switzerland": "CH",
    "suisse": "CH",
    "germania": "DE",
    "germany": "DE",
    "portogallo": "PT",
    "portugal": "PT",
    "regno unito": "GB",
    "united kingdom": "GB",
}

WMO_WEATHER_CODES_IT = {
    0: "Sereno",
    1: "Prevalentemente sereno",
    2: "Parzialmente nuvoloso",
    3: "Coperto",
    45: "Nebbia",
    48: "Nebbia con brina",
    51: "Pioviggine debole",
    53: "Pioviggine moderata",
    55: "Pioviggine intensa",
    56: "Pioviggine gelata debole",
    57: "Pioviggine gelata intensa",
    61: "Pioggia debole",
    63: "Pioggia moderata",
    65: "Pioggia intensa",
    66: "Pioggia gelata debole",
    67: "Pioggia gelata intensa",
    71: "Neve debole",
    73: "Neve moderata",
    75: "Neve intensa",
    77: "Granelli di neve",
    80: "Rovesci deboli",
    81: "Rovesci moderati",
    82: "Rovesci violenti",
    85: "Rovesci di neve deboli",
    86: "Rovesci di neve intensi",
    95: "Temporale",
    96: "Temporale con grandine debole",
    99: "Temporale con grandine intensa",
}


def load_ha_env():
    """Carica HA_URL e HA_TOKEN da `/root/.config/segretaria/ha.env` o `~/.config/segretaria/ha.env`."""
    candidates = []
    if os.environ.get("HA_ENV_PATH"):
        candidates.append(Path(os.environ["HA_ENV_PATH"]).expanduser())
    candidates.extend([
        Path("/root/.config/segretaria/ha.env"),
        Path.home() / ".config/segretaria/ha.env",
    ])
    env = {}
    for p in candidates:
        if p.exists():
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
            break
    url = os.environ.get("HA_URL") or env.get("HA_URL", "")
    tok = os.environ.get("HA_TOKEN") or env.get("HA_TOKEN", "")
    return url.rstrip("/"), tok.strip()


def ha_get_json(ha_url, ha_token, path_and_query, timeout=25):
    req = urllib.request.Request(
        f"{ha_url}{path_and_query}",
        headers={"Authorization": f"Bearer {ha_token}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_iso_dt(dt_str, tz):
    if not dt_str:
        return None
    s = str(dt_str).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _to_float_or_int(val):
    try:
        num = float(str(val).strip())
        if num.is_integer():
            return int(num)
        return round(num, 2)
    except (ValueError, TypeError):
        return None


def extract_city_from_geocoded(addr):
    """Estrae la località leggibile da un indirizzo geocodificato (da destra a sinistra per evitare vie con CAP)."""
    raw = (addr or "").strip()
    if not raw or raw.lower() in INVALID_STATES:
        return ""
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) >= 2:
        # Cerca blocco tipo "27100 Stradella" o "33800 Bordeaux" partendo da destra
        for seg in reversed(parts):
            m = re.match(r"^\d{4,5}\s+(.+)$", seg)
            if m:
                return m.group(1).strip()
        # Fallback al penultimo segmento se l'ultimo è il Paese
        if parts[-1].lower() in COUNTRY_NAME_TO_ISO and len(parts) >= 2:
            return parts[-2]
        return parts[-1]
    return raw


def clean_city_and_country(city_raw, addr_raw=""):
    """Pulisce sigle provincia italiane (es. 'Stradella PV' -> 'Stradella') e ricava country_code ISO."""
    city = re.sub(r"\s+[A-Z]{2}$", "", (city_raw or "").strip()).strip()
    country_code = ""
    if "," in (addr_raw or ""):
        last_part = addr_raw.split(",")[-1].strip().lower()
        country_code = COUNTRY_NAME_TO_ISO.get(last_part, "")
    if not city or len(city) < 3 or city.lower() in COUNTRY_NAME_TO_ISO or city.lower() in INVALID_STATES:
        return "", country_code
    return city, country_code


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def load_geocode_cache(journal_dir):
    cache_path = Path(journal_dir) / ".geocode_cache.json"
    if cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_geocode_cache(journal_dir, cache):
    cache_path = Path(journal_dir) / ".geocode_cache.json"
    atomic_write_text(cache_path, json.dumps(cache, ensure_ascii=False, indent=2) + "\n")


def geocode_city_open_meteo(city, country_code, cache):
    """Geocodifica una città tramite Open-Meteo con cache locale persistente."""
    key = f"{city.lower()}|{country_code.upper()}"
    if key in cache:
        return cache[key]

    queries = []
    if country_code:
        queries.append(
            f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(city)}&count=1&language=it&countryCode={urllib.parse.quote(country_code)}"
        )
    queries.append(
        f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(city)}&count=1&language=it"
    )

    result = None
    for url in queries:
        try:
            with urllib.request.urlopen(url, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            hits = payload.get("results") or []
            if hits:
                h = hits[0]
                result = {
                    "name": h.get("name") or city,
                    "lat": float(h["latitude"]),
                    "lon": float(h["longitude"]),
                    "country_code": (h.get("country_code") or country_code or "").upper(),
                }
                break
        except Exception:
            continue

    cache[key] = result
    return result


def fetch_open_meteo_day(lat, lon, target_date_str, today_date):
    """Recupera meteo giornaliero reale da Open-Meteo (archive per >3gg fa, forecast per recenti/oggi)."""
    d_obj = date.fromisoformat(target_date_str)
    use_archive_first = d_obj <= (today_date - timedelta(days=3))
    endpoints = (
        [("open-meteo-archive", "https://archive-api.open-meteo.com/v1/archive"),
         ("open-meteo-forecast", "https://api.open-meteo.com/v1/forecast")]
        if use_archive_first
        else [("open-meteo-forecast", "https://api.open-meteo.com/v1/forecast"),
              ("open-meteo-archive", "https://archive-api.open-meteo.com/v1/archive")]
    )
    daily_vars = "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,wind_speed_10m_max"

    for src_name, base in endpoints:
        url = (
            f"{base}?latitude={lat}&longitude={lon}"
            f"&daily={daily_vars}&timezone=auto"
            f"&start_date={target_date_str}&end_date={target_date_str}"
        )
        try:
            with urllib.request.urlopen(url, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            daily = data.get("daily") or {}
            tmax_list = daily.get("temperature_2m_max") or []
            tmin_list = daily.get("temperature_2m_min") or []
            code_list = daily.get("weather_code") or []
            prec_list = daily.get("precipitation_sum") or []
            wind_list = daily.get("wind_speed_10m_max") or []
            if not tmax_list or tmax_list[0] is None:
                continue
            wcode = int(code_list[0]) if code_list and code_list[0] is not None else None
            return {
                "condition": WMO_WEATHER_CODES_IT.get(wcode, f"Codice {wcode}") if wcode is not None else "n/d",
                "weather_code": wcode,
                "temp_min_c": round(float(tmin_list[0]), 1) if tmin_list and tmin_list[0] is not None else None,
                "temp_max_c": round(float(tmax_list[0]), 1) if tmax_list and tmax_list[0] is not None else None,
                "precipitation_mm": round(float(prec_list[0]), 1) if prec_list and prec_list[0] is not None else 0.0,
                "wind_max_kmh": round(float(wind_list[0]), 1) if wind_list and wind_list[0] is not None else None,
                "source": src_name,
            }
        except Exception:
            continue
    return None


def compute_location_weather_for_day(ha_data, target_date_str, today_date, geo_cache):
    """Seleziona le aree principali visitate (>= 45 min, dedup 25 km, max 3) e scarica meteo Open-Meteo."""
    if not isinstance(ha_data, dict):
        return []
    stops = ha_data.get("stops") or []
    if not stops:
        return []

    agg = defaultdict(int)
    for s in stops:
        addr = s.get("address") or ""
        city_base = extract_city_from_geocoded(addr) or (s.get("city") or "")
        city, cc = clean_city_and_country(city_base, addr)
        if not city:
            continue
        agg[(city, cc)] += int(s.get("minutes") or 0)

    if not agg:
        return []

    ranked = sorted(agg.items(), key=lambda x: x[1], reverse=True)
    selected_candidates = [x for x in ranked if x[1] >= 45]
    if not selected_candidates:
        selected_candidates = ranked[:1]

    areas = []
    for (city, cc), mins in selected_candidates:
        geo = geocode_city_open_meteo(city, cc, geo_cache)
        if not geo:
            continue
        if any(haversine_km(geo["lat"], geo["lon"], a["lat"], a["lon"]) < 25.0 for a in areas):
            continue
        w = fetch_open_meteo_day(geo["lat"], geo["lon"], target_date_str, today_date)
        if w:
            areas.append({
                "city": geo["name"],
                "country_code": geo["country_code"],
                "lat": round(geo["lat"], 4),
                "lon": round(geo["lon"], 4),
                "minutes_spent": mins,
                **w,
            })
        if len(areas) >= 3:
            break

    return areas


def build_presence_timeline(series, day_start, day_end, tz):
    """Costruisce gli intervalli di presenza dall'entità `person.*` configurata."""
    if not series:
        return []
    events = []
    for pt in series:
        st = str(pt.get("state", "")).strip()
        dt = parse_iso_dt(pt.get("last_changed") or pt.get("last_updated"), tz)
        if not dt or st.lower() in INVALID_STATES:
            continue
        dt_clamped = max(day_start, min(day_end, dt))
        events.append((dt_clamped, st))
    if not events:
        return []

    merged = []
    for idx, (t0, st) in enumerate(events):
        t1 = events[idx + 1][0] if idx + 1 < len(events) else day_end
        dur_min = max(0, int(round((t1 - t0).total_seconds() / 60)))
        if dur_min == 0 and idx < len(events) - 1:
            continue
        if merged and merged[-1]["state"] == st:
            merged[-1]["to"] = t1.strftime("%H:%M")
            merged[-1]["minutes"] += dur_min
        else:
            merged.append({
                "state": st,
                "from": t0.strftime("%H:%M"),
                "to": t1.strftime("%H:%M"),
                "minutes": dur_min,
            })
    return merged


def build_locations_and_stops(series, day_start, day_end, tz, min_stop_minutes=4):
    """Deduplica passaggi brevi dal sensore geocodificato Pixel 8 Pro."""
    if not series:
        return [], []

    raw_intervals = []
    pts = []
    for pt in series:
        st = str(pt.get("state", "")).strip()
        dt = parse_iso_dt(pt.get("last_changed") or pt.get("last_updated"), tz)
        if not dt or st.lower() in INVALID_STATES:
            continue
        pts.append((max(day_start, min(day_end, dt)), st))

    if not pts:
        return [], []

    for idx, (t0, addr) in enumerate(pts):
        t1 = pts[idx + 1][0] if idx + 1 < len(pts) else day_end
        dur_min = max(0, int(round((t1 - t0).total_seconds() / 60)))
        city = extract_city_from_geocoded(addr)
        if raw_intervals and raw_intervals[-1]["address"] == addr:
            raw_intervals[-1]["to_dt"] = t1
            raw_intervals[-1]["minutes"] += dur_min
        else:
            raw_intervals.append({
                "from_dt": t0,
                "to_dt": t1,
                "minutes": dur_min,
                "address": addr,
                "city": city,
            })

    # Filtra brevi passaggi stradali (< min_stop_minutes), ma preserva almeno la prima sosta se tutto è corto
    stops_kept = [s for s in raw_intervals if s["minutes"] >= min_stop_minutes]
    if not stops_kept:
        stops_kept = [max(raw_intervals, key=lambda x: x["minutes"])]

    # Ri-fonde soste adiacenti con stesso indirizzo o stessa città consecutiva separata da micro-buchi
    merged_stops = []
    for s in stops_kept:
        if merged_stops and merged_stops[-1]["address"] == s["address"]:
            merged_stops[-1]["to"] = s["to_dt"].strftime("%H:%M")
            merged_stops[-1]["minutes"] += s["minutes"]
        else:
            merged_stops.append({
                "from": s["from_dt"].strftime("%H:%M"),
                "to": s["to_dt"].strftime("%H:%M"),
                "minutes": s["minutes"],
                "city": s["city"],
                "address": s["address"],
            })

    cities = []
    for s in merged_stops:
        c = s["city"]
        if c and c not in cities:
            cities.append(c)

    return cities, merged_stops


def extract_garmin_metrics(series_by_eid, day_start, tz):
    """Estrae le metriche Garmin evitando il carry-over di mezzanotte (00:00–00:10 locali)."""
    cutoff = day_start + timedelta(minutes=10)
    numeric_keys = {
        "sleep_score", "sleep_total_min", "sleep_deep_min", "sleep_rem_min",
        "sleep_light_min", "sleep_awake_min", "body_battery_high", "body_battery_low",
        "body_battery_charged", "body_battery_drained", "training_readiness",
        "hrv_avg_ms", "resting_hr_bpm", "stress_avg", "stress_max", "spo2_avg_pct",
        "weight_kg", "steps", "distance_m", "active_kcal", "intensity_min",
    }
    carryover_sensitive = {"steps", "distance_m", "active_kcal", "intensity_min", "sleep_score", "sleep_total_min"}

    metrics = {}
    for key, eid in GARMIN_ENTITY_MAP.items():
        pts = series_by_eid.get(eid) or []
        valid_after_cutoff = []
        valid_any = []
        for pt in pts:
            raw_val = str(pt.get("state", "")).strip()
            if raw_val.lower() in INVALID_STATES:
                continue
            dt = parse_iso_dt(pt.get("last_changed") or pt.get("last_updated"), tz)
            val = _to_float_or_int(raw_val) if key in numeric_keys else raw_val
            if val is None:
                continue
            valid_any.append(val)
            if dt and dt >= cutoff:
                valid_after_cutoff.append(val)

        chosen = None
        if valid_after_cutoff:
            chosen = valid_after_cutoff[-1]
        elif valid_any and key not in carryover_sensitive:
            chosen = valid_any[-1]

        if chosen is not None:
            metrics[key] = chosen

    # Pulizia orari bedtime / wake_time in HH:MM locali
    for tkey in ("bedtime", "wake_time"):
        if tkey in metrics:
            dt_t = parse_iso_dt(metrics[tkey], tz)
            if dt_t:
                metrics[tkey] = dt_t.strftime("%H:%M")

    # Converti distance_m -> distance_km per leggibilità
    if "distance_m" in metrics:
        metrics["distance_km"] = round(float(metrics["distance_m"]) / 1000.0, 2)

    return metrics


def extract_garmin_activities(series, day_start, current_last_activities_attrs, target_date_str, tz):
    """Rileva attività registrate nella giornata da storia `last_activity` e attributi correnti."""
    cutoff = day_start + timedelta(minutes=10)
    names = []
    if series:
        prev_valid = None
        for pt in series:
            raw = str(pt.get("state", "")).strip()
            if raw.lower() in INVALID_STATES:
                continue
            dt = parse_iso_dt(pt.get("last_changed") or pt.get("last_updated"), tz)
            if prev_valid is None:
                prev_valid = raw
                continue
            if raw != prev_valid and dt and dt >= cutoff:
                if raw not in names:
                    names.append(raw)
                prev_valid = raw

    detailed = []
    if isinstance(current_last_activities_attrs, dict):
        for act in current_last_activities_attrs.get("last_activities", []) or []:
            if not isinstance(act, dict):
                continue
            start_local = str(act.get("startTimeLocal", "") or "")
            begin_ts = act.get("beginTimestamp")
            act_date = ""
            if len(start_local) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", start_local):
                act_date = start_local[:10]
            elif begin_ts:
                try:
                    dt_act = datetime.fromtimestamp(float(begin_ts) / 1000.0, tz=timezone.utc).astimezone(tz)
                    act_date = dt_act.strftime("%Y-%m-%d")
                except Exception:
                    act_date = ""
            if act_date != target_date_str:
                continue
            dist_m = act.get("distance") or 0
            dur_s = act.get("duration") or 0
            detailed.append({
                "name": act.get("activityName") or "",
                "type": act.get("activityType") or "",
                "location": act.get("locationName") or "",
                "distance_km": round(float(dist_m) / 1000.0, 2) if dist_m else 0.0,
                "duration_min": int(round(float(dur_s) / 60.0)) if dur_s else 0,
                "calories": int(round(float(act.get("calories") or 0))),
                "avg_hr": int(round(float(act.get("averageHR") or 0))) if act.get("averageHR") else None,
            })

    # Evita duplicati tra nomi semplici e dettagliati
    detailed_names = {d["name"] for d in detailed if d.get("name")}
    for n in names:
        if n not in detailed_names:
            detailed.append({"name": n})
    return detailed


def extract_weather_summary(series):
    """Estrae condizioni prevalenti e min/max temperatura dall'entità meteo casa."""
    if not series:
        return {}
    conditions = []
    temps = []
    for pt in series:
        st = str(pt.get("state", "")).strip()
        if st and st.lower() not in INVALID_STATES:
            label = WEATHER_LABELS_IT.get(st, st)
            if label not in conditions:
                conditions.append(label)
        attrs = pt.get("attributes") or {}
        t_val = _to_float_or_int(attrs.get("temperature"))
        if t_val is not None:
            temps.append(t_val)
    if not conditions and not temps:
        return {}
    out = {"conditions": conditions}
    if temps:
        out["temp_min_c"] = round(min(temps), 1)
        out["temp_max_c"] = round(max(temps), 1)
    return out


def fetch_ha_day(ha_url, ha_token, target_date, tz, cached_last_activities=None):
    """Interroga la history HA di una singola giornata locale."""
    day_start = datetime.combine(target_date, time(0, 0, 0), tzinfo=tz)
    day_end = datetime.combine(target_date, time(23, 59, 59), tzinfo=tz)
    utc_start = day_start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    utc_end = (day_end + timedelta(seconds=1)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    eids = [
        HA_PERSON_ENTITY,
        HA_GEOCODED_ENTITY,
        "sensor.garmin_connect_last_activity",
        *GARMIN_ENTITY_MAP.values(),
    ]
    filter_str = urllib.parse.quote(",".join(eids))
    hist_raw = ha_get_json(
        ha_url,
        ha_token,
        f"/api/history/period/{utc_start}?end_time={utc_end}&filter_entity_id={filter_str}&minimal_response&no_attributes",
    )
    series_by_eid = {}
    for series in hist_raw:
        if series:
            series_by_eid[series[0].get("entity_id", "")] = series

    # Meteo con attributi per temperatura min/max
    weather_series = []
    try:
        w_raw = ha_get_json(
            ha_url,
            ha_token,
            f"/api/history/period/{utc_start}?end_time={utc_end}&filter_entity_id={urllib.parse.quote(HA_WEATHER_ENTITY)}",
        )
        if w_raw and w_raw[0]:
            weather_series = w_raw[0]
    except Exception:
        weather_series = []

    if not series_by_eid and not weather_series:
        return None

    date_str = target_date.strftime("%Y-%m-%d")
    presence = build_presence_timeline(series_by_eid.get(HA_PERSON_ENTITY), day_start, day_end, tz)
    cities, stops = build_locations_and_stops(series_by_eid.get(HA_GEOCODED_ENTITY), day_start, day_end, tz)
    garmin = extract_garmin_metrics(series_by_eid, day_start, tz)
    activities = extract_garmin_activities(
        series_by_eid.get("sensor.garmin_connect_last_activity"),
        day_start,
        cached_last_activities,
        date_str,
        tz,
    )
    weather = extract_weather_summary(weather_series)

    # Verifica che ci siano effettivamente dati utili
    if not presence and not stops and not garmin and not activities and not weather:
        return None

    return {
        "presence": presence,
        "cities_visited": cities,
        "stops": stops,
        "garmin": garmin,
        "activities": activities,
        "weather": weather,
    }


def fetch_google_calendar_range(start_date, end_date, tz):
    """
    Scarica in una sola query paginata per calendario tutti gli eventi tra
    `start_date` e `end_date` (inclusi), raggruppati per giorno `YYYY-MM-DD`.
    Restituisce `(events_by_day, calendars_used, needs_scope_upgrade)`.
    """
    cal_srv, _tasks_srv = gsync.get_google_services()
    calendars, needs_scope_upgrade = gsync.list_accessible_calendars(cal_srv)

    range_start = datetime.combine(start_date, time(0, 0, 0), tzinfo=tz)
    range_end = datetime.combine(end_date + timedelta(days=1), time(0, 0, 0), tzinfo=tz)
    time_min = range_start.isoformat()
    time_max = range_end.isoformat()

    events_by_day = {}
    for cal_info in calendars:
        cid = cal_info["id"]
        cname = cal_info["summary"]
        page_token = None
        while True:
            resp = cal_srv.events().list(
                calendarId=cid,
                timeMin=time_min,
                timeMax=time_max,
                singleEvents=True,
                orderBy="startTime",
                maxResults=2500,
                pageToken=page_token,
            ).execute()

            for ev in resp.get("items", []):
                if ev.get("status") == "cancelled":
                    continue
                summary = (ev.get("summary") or "(Senza titolo)").strip()
                loc = (ev.get("location") or "").strip()
                desc = (ev.get("description") or "").strip()
                if len(desc) > 500:
                    desc = desc[:497] + "..."

                start_obj = ev.get("start") or {}
                end_obj = ev.get("end") or {}
                all_day = bool(start_obj.get("date") and not start_obj.get("dateTime"))

                covered_days = []
                start_label = ""
                end_label = ""
                if all_day:
                    try:
                        d_s = date.fromisoformat(start_obj["date"])
                        d_e_excl = date.fromisoformat(end_obj["date"]) if end_obj.get("date") else (d_s + timedelta(days=1))
                        d_last = max(d_s, d_e_excl - timedelta(days=1))
                        cur = max(start_date, d_s)
                        last_clamped = min(end_date, d_last)
                        while cur <= last_clamped:
                            covered_days.append(cur.strftime("%Y-%m-%d"))
                            cur += timedelta(days=1)
                        start_label = d_s.strftime("%Y-%m-%d")
                        end_label = d_last.strftime("%Y-%m-%d")
                    except ValueError:
                        continue
                else:
                    dt_s = parse_iso_dt(start_obj.get("dateTime"), tz)
                    dt_e = parse_iso_dt(end_obj.get("dateTime"), tz) or dt_s
                    if not dt_s:
                        continue
                    d_s = dt_s.date()
                    # Se finisce esattamente a 00:00 del giorno successivo, non estendere al giorno dopo
                    if dt_e and dt_e > dt_s and dt_e.time() == time(0, 0, 0):
                        d_last = (dt_e - timedelta(seconds=1)).date()
                    else:
                        d_last = dt_e.date() if dt_e else d_s
                    cur = max(start_date, d_s)
                    last_clamped = min(end_date, d_last)
                    while cur <= last_clamped:
                        covered_days.append(cur.strftime("%Y-%m-%d"))
                        cur += timedelta(days=1)
                    start_label = dt_s.strftime("%Y-%m-%d %H:%M")
                    end_label = dt_e.strftime("%Y-%m-%d %H:%M")

                ev_entry = {
                    "calendar": cname,
                    "calendar_id": cid,
                    "summary": summary,
                    "all_day": all_day,
                    "start": start_label,
                    "end": end_label,
                    "location": loc,
                    "description": desc,
                }
                for d_key in covered_days:
                    bucket = events_by_day.setdefault(d_key, [])
                    # Evita duplicati identici se lo stesso evento appare su 2 calendari collegati
                    sig = (ev_entry["summary"], ev_entry["start"], ev_entry["calendar_id"])
                    if not any((x["summary"], x["start"], x["calendar_id"]) == sig for x in bucket):
                        bucket.append(ev_entry)

            page_token = resp.get("nextPageToken")
            if not page_token:
                break

    for d_key in events_by_day:
        events_by_day[d_key].sort(key=lambda x: (not x["all_day"], x["start"], x["summary"]))

    return events_by_day, [c["summary"] for c in calendars], needs_scope_upgrade


def render_daily_markdown(record):
    """Genera un file Markdown compatto e leggibile anche per il futuro RAG (Ep. 10)."""
    d_str = record["date"]
    lines = [f"# 📔 Diario Giornaliero — {d_str}", ""]
    lines.append(f"- **Ultimo aggiornamento:** `{record.get('updated_at', '')}`")
    lines.append("")

    events = record.get("google_calendar") or []
    lines.append("## 📅 Eventi Google Calendar")
    if events:
        for ev in events:
            when = "Tutto il giorno" if ev.get("all_day") else f"{ev['start'][11:16]}–{ev['end'][11:16]}"
            loc_str = f" — 📍 *{ev['location']}*" if ev.get("location") else ""
            cal_tag = f" `[{ev['calendar']}]`" if ev.get("calendar") else ""
            lines.append(f"- **{when}:** {ev['summary']}{loc_str}{cal_tag}")
    else:
        lines.append("- *Nessun evento in calendario registrato per questa data.*")
    lines.append("")

    ha = record.get("home_assistant")
    if isinstance(ha, dict):
        lines.append("## 📍 Spostamenti & Presenza (Home Assistant / Pixel 8 Pro)")
        cities = ha.get("cities_visited") or []
        if cities:
            lines.append(f"- **Località toccate:** {', '.join(cities)}")
        stops = ha.get("stops") or []
        for s in stops:
            lines.append(f"- `{s['from']}–{s['to']}` (*{s['minutes']} min*): {s['address']}")
        pres = ha.get("presence") or []
        if pres:
            pres_txt = ", ".join(f"{p['state']} ({p['from']}–{p['to']})" for p in pres)
            lines.append(f"- **Presenza Casa:** {pres_txt}")
        if not stops and not pres:
            lines.append("- *Nessuna sosta registrata.*")
        lines.append("")

        g = ha.get("garmin") or {}
        acts = ha.get("activities") or []
        lines.append("## ⌚ Salute, Sonno & Sport (Garmin Enduro 3)")
        summary_bits = []
        if "sleep_score" in g or "sleep_total_min" in g:
            dur_h = f"{int(g['sleep_total_min']) // 60}h{int(g['sleep_total_min']) % 60:02d}m" if "sleep_total_min" in g else "?"
            score = g.get("sleep_score", "?")
            summary_bits.append(f"**Sonno:** {dur_h} (punteggio `{score}`)")
        if "body_battery_low" in g or "body_battery_high" in g:
            summary_bits.append(f"**Body Battery:** `{g.get('body_battery_low', '?')}% → {g.get('body_battery_high', '?')}%`")
        if "hrv_avg_ms" in g:
            st_hrv = f" ({g['hrv_status']})" if g.get("hrv_status") else ""
            summary_bits.append(f"**HRV:** `{g['hrv_avg_ms']} ms`{st_hrv}")
        if "resting_hr_bpm" in g:
            summary_bits.append(f"**FC riposo:** `{g['resting_hr_bpm']} bpm`")
        if "stress_avg" in g:
            summary_bits.append(f"**Stress medio:** `{g['stress_avg']}`")
        if "steps" in g:
            km_txt = f" (`{g['distance_km']} km`)" if "distance_km" in g else ""
            summary_bits.append(f"**Passi:** `{g['steps']}`{km_txt}")
        if "active_kcal" in g:
            summary_bits.append(f"**Kcal attive:** `{g['active_kcal']}`")
        if "weight_kg" in g:
            summary_bits.append(f"**Peso:** `{g['weight_kg']} kg`")
        for b in summary_bits:
            lines.append(f"- {b}")
        for a in acts:
            extra = []
            if a.get("distance_km"):
                extra.append(f"{a['distance_km']} km")
            if a.get("duration_min"):
                extra.append(f"{a['duration_min']} min")
            if a.get("avg_hr"):
                extra.append(f"FC media {a['avg_hr']} bpm")
            if a.get("calories"):
                extra.append(f"{a['calories']} kcal")
            extra_txt = f" ({', '.join(extra)})" if extra else ""
            lines.append(f"- **Attività:** {a.get('name', 'Attività')}{extra_txt}")
        if not summary_bits and not acts:
            lines.append("- *Nessuna metrica Garmin disponibile per questa giornata.*")
        lines.append("")

        w = ha.get("weather") or {}
        loc_weather = record.get("location_weather") or []
        if loc_weather:
            lines.append("## 🌦️ Meteo dei Luoghi Visitati (Open-Meteo)")
            for lw in loc_weather:
                cc_txt = f" ({lw['country_code']})" if lw.get("country_code") else ""
                tmin = lw.get("temp_min_c")
                tmax = lw.get("temp_max_c")
                temp_txt = f" | **Temp:** `{tmin}°C → {tmax}°C`" if tmin is not None and tmax is not None else ""
                rain_txt = f" | **Pioggia:** `{lw.get('precipitation_mm', 0.0)} mm`"
                wind_txt = f" | **Vento max:** `{lw['wind_max_kmh']} km/h`" if lw.get("wind_max_kmh") is not None else ""
                lines.append(f"- **{lw.get('city', '?')}{cc_txt}:** {lw.get('condition', 'n/d')}{temp_txt}{rain_txt}{wind_txt}")
            if w:
                conds = ", ".join(w.get("conditions") or []) or "n/d"
                ha_t = f" (`{w['temp_min_c']}°C → {w['temp_max_c']}°C`)" if "temp_min_c" in w and "temp_max_c" in w else ""
                lines.append(f"- **Riferimento Casa (Home Assistant):** {conds}{ha_t}")
            lines.append("")
        elif w:
            lines.append("## 🌦️ Meteo Casa")
            conds = ", ".join(w.get("conditions") or []) or "n/d"
            temp_txt = ""
            if "temp_min_c" in w and "temp_max_c" in w:
                temp_txt = f" | **Temperatura:** `{w['temp_min_c']}°C → {w['temp_max_c']}°C`"
            lines.append(f"- **Condizioni:** {conds}{temp_txt}")
            lines.append("")
    else:
        lines.append("## 📍 Home Assistant & Garmin")
        lines.append("- *Storico Home Assistant non disponibile per questa data (oltre la retention del recorder HA).*")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def atomic_write_text(path_obj, content):
    tmp = path_obj.with_name(f".{path_obj.name}.tmp.{os.getpid()}")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path_obj)


def run_collection(
    archive_dir,
    days_back=2,
    backfill_ha_days=0,
    backfill_calendar_from=None,
    single_date=None,
    dry_run=False,
):
    tz = ZoneInfo(DEFAULT_TZ_NAME)
    today = datetime.now(tz).date()
    journal_dir = Path(archive_dir) / JOURNAL_SUBDIR
    if not dry_run:
        journal_dir.mkdir(parents=True, exist_ok=True)

    ha_days_count = max(days_back, backfill_ha_days)
    if single_date:
        target_d = date.fromisoformat(single_date)
        ha_dates = [target_d]
        cal_start = target_d
        cal_end = target_d
    else:
        ha_dates = [today - timedelta(days=i) for i in range(ha_days_count)]
        cal_start = date.fromisoformat(backfill_calendar_from) if backfill_calendar_from else min(ha_dates)
        cal_end = today

    # 1. Google Calendar batch fetch
    events_by_day = {}
    calendars_used = []
    needs_scope_upgrade = False
    cal_ok = False
    try:
        events_by_day, calendars_used, needs_scope_upgrade = fetch_google_calendar_range(cal_start, cal_end, tz)
        cal_ok = True
        print(
            f"[+] Google Calendar ({cal_start} -> {cal_end}): {sum(len(v) for v in events_by_day.values())} "
            f"eventi su {len(events_by_day)} giorni | Calendari: {', '.join(calendars_used)}"
        )
        if needs_scope_upgrade:
            print(
                "[!] Nota: il token Google attuale non ha ancora `calendar.readonly` per elencare "
                "eventuali calendari condivisi/Gruppo Famiglia. Riesegui `--auth` per aggiungerli."
            )
    except Exception as exc:
        print(f"[!] Google Calendar non letto ({exc}): proseguo con Home Assistant.")

    # 2. Home Assistant history per ogni data recente richiesta
    ha_url, ha_tok = load_ha_env()
    ha_by_day = {}
    if ha_url and ha_tok:
        cached_last_activities = None
        try:
            st_acts = ha_get_json(ha_url, ha_tok, "/api/states/sensor.garmin_connect_last_activities")
            cached_last_activities = st_acts.get("attributes")
        except Exception:
            cached_last_activities = None

        for d_obj in sorted(ha_dates):
            d_str = d_obj.strftime("%Y-%m-%d")
            try:
                ha_data = fetch_ha_day(ha_url, ha_tok, d_obj, tz, cached_last_activities=cached_last_activities)
                if ha_data is not None:
                    ha_by_day[d_str] = ha_data
            except Exception as exc:
                print(f"[!] Errore lettura HA per {d_str}: {exc}")
        print(f"[+] Home Assistant: recuperati dati reali per {len(ha_by_day)} giornate ({min(ha_by_day) if ha_by_day else '-'} -> {max(ha_by_day) if ha_by_day else '-'}).")
    else:
        print("[!] Credenziali Home Assistant non trovate in ha.env: salto sezione HA.")

    geo_cache = load_geocode_cache(journal_dir) if journal_dir.exists() else {}
    geo_cache_before = json.dumps(geo_cache, sort_keys=True)

    # 3. Unione e salvataggio sicuro (nessun file vuoto per date vecchie prive di dati)
    all_candidate_dates = sorted(
        set(ha_by_day.keys()) | set(events_by_day.keys()) | ({single_date} if single_date else set())
    )
    saved_dates = set()
    for d_str in all_candidate_dates:
        json_path = journal_dir / f"{d_str}.json"
        md_path = journal_dir / f"{d_str}.md"

        existing = {}
        if json_path.exists():
            try:
                existing = json.loads(json_path.read_text(encoding="utf-8"))
            except Exception:
                existing = {}

        # Preserva dati HA storici già salvati in precedenza se la data è ormai uscita dal recorder
        new_ha = ha_by_day.get(d_str)
        merged_ha = new_ha if new_ha is not None else existing.get("home_assistant")

        # Se Google Calendar ha risposto OK per il range, usa l'elenco aggiornato (altrimenti preserva l'esistente)
        if cal_ok:
            merged_events = events_by_day.get(d_str, [])
        else:
            merged_events = existing.get("google_calendar", [])

        if merged_ha is None and not merged_events:
            continue

        loc_weather = existing.get("location_weather", [])
        if isinstance(merged_ha, dict):
            fresh_lw = compute_location_weather_for_day(merged_ha, d_str, today, geo_cache)
            if fresh_lw:
                loc_weather = fresh_lw

        record = {
            "date": d_str,
            "timezone": DEFAULT_TZ_NAME,
            "updated_at": datetime.now(tz).isoformat(timespec="seconds"),
            "calendars_checked": calendars_used if cal_ok else existing.get("calendars_checked", []),
            "google_calendar": merged_events,
            "home_assistant": merged_ha,
            "location_weather": loc_weather,
        }
        if dry_run:
            print(f"[DRY-RUN] {d_str}: events={len(merged_events)}, has_ha={merged_ha is not None}, loc_weather={len(loc_weather)}")
            saved_dates.add(d_str)
            continue

        atomic_write_text(json_path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        atomic_write_text(md_path, render_daily_markdown(record))
        saved_dates.add(d_str)

    if not dry_run and json.dumps(geo_cache, sort_keys=True) != geo_cache_before:
        save_geocode_cache(journal_dir, geo_cache)

    print(f"[+] Diario Giornaliero salvato in `{journal_dir}`: {len(saved_dates)} giornate aggiornate.")
    return saved_dates


def backfill_location_weather_existing(archive_dir, skip_dates=None, dry_run=False):
    """Aggiorna retroattivamente `location_weather` (e ripulisce `city` nelle soste) su tutti i JSON con dati HA."""
    tz = ZoneInfo(DEFAULT_TZ_NAME)
    today = datetime.now(tz).date()
    journal_dir = Path(archive_dir) / JOURNAL_SUBDIR
    if not journal_dir.exists():
        print(f"[-] Cartella diario non trovata: {journal_dir}")
        return 0

    skip = set(skip_dates or [])
    geo_cache = load_geocode_cache(journal_dir)
    geo_cache_before = json.dumps(geo_cache, sort_keys=True)

    updated = 0
    for json_path in sorted(journal_dir.glob("*.json")):
        if json_path.name.startswith("."):
            continue
        try:
            record = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        d_str = record.get("date") or json_path.stem
        if d_str in skip:
            continue
        ha = record.get("home_assistant")
        if not isinstance(ha, dict) or not (ha.get("stops") or []):
            continue

        # Normalizza i nomi città già salvati con il parser destra->sinistra migliorato
        new_cities = []
        for s in ha.get("stops") or []:
            fixed_c = extract_city_from_geocoded(s.get("address") or "") or (s.get("city") or "")
            if fixed_c:
                s["city"] = fixed_c
                if fixed_c not in new_cities:
                    new_cities.append(fixed_c)
        if new_cities:
            ha["cities_visited"] = new_cities

        fresh_lw = compute_location_weather_for_day(ha, d_str, today, geo_cache)
        if fresh_lw:
            record["location_weather"] = fresh_lw
        record["updated_at"] = datetime.now(tz).isoformat(timespec="seconds")

        if dry_run:
            print(f"[DRY-RUN BACKFILL METEO] {d_str}: {[x['city'] for x in record.get('location_weather', [])]}")
            updated += 1
            continue

        atomic_write_text(json_path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        atomic_write_text(json_path.with_suffix(".md"), render_daily_markdown(record))
        updated += 1

    if not dry_run and json.dumps(geo_cache, sort_keys=True) != geo_cache_before:
        save_geocode_cache(journal_dir, geo_cache)

    print(f"[+] Backfill Meteo Open-Meteo completato: {updated} giornate storiche aggiornate.")
    return updated


def main():
    parser = argparse.ArgumentParser(description="SegretarIA Daily Journal Collector (HA + Google Calendar + Open-Meteo)")
    parser.add_argument("--archive-dir", help="Percorso cartella SegretarIA - Archivio")
    parser.add_argument("--days-back", type=int, default=2, help="Quanti giorni recenti aggiornare (default: 2 = ieri + oggi)")
    parser.add_argument("--backfill-ha-days", type=int, default=0, help="Recupera fino a N giorni indietro da Home Assistant")
    parser.add_argument("--backfill-calendar-from", help="Data inizio backfill Google Calendar (YYYY-MM-DD)")
    parser.add_argument("--backfill-location-weather", action="store_true", help="Aggiorna meteo reale Open-Meteo su tutte le giornate storiche già salvate con dati HA")
    parser.add_argument("--date", help="Elabora una singola data specifica (YYYY-MM-DD)")
    parser.add_argument("--dry-run", action="store_true", help="Simula senza scrivere file")
    args = parser.parse_args()

    arch_dir = Path(args.archive_dir).expanduser() if args.archive_dir else gsync.resolve_archive_dir()
    if not arch_dir or not arch_dir.exists():
        print("[-] Cartella SegretarIA - Archivio non trovata. Specifica --archive-dir.")
        sys.exit(1)

    saved_dates = run_collection(
        archive_dir=arch_dir,
        days_back=args.days_back,
        backfill_ha_days=args.backfill_ha_days,
        backfill_calendar_from=args.backfill_calendar_from,
        single_date=args.date,
        dry_run=args.dry_run,
    )
    if args.backfill_location_weather:
        backfill_location_weather_existing(arch_dir, skip_dates=saved_dates, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
