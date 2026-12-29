#!/usr/bin/env python3
"""Build docs/data.json for the Lakewood daily check-in page.

Sections (each one fails on its own, so one flaky API never blanks the page):
  sun       sunrise / sunset / day length          (Open-Meteo)
  moon      phase, rise/set, next new/full moon     (ephem, with a rough fallback)
  weather   now, next hours, 7-day outlook          (Open-Meteo)
  fishing   rule-of-thumb score per day, best lake  (derived from weather + DNR survey data in config.json)
  sports    last result + next game for each team   (ESPN's public JSON, no key)

Standard library only, except `ephem` which is optional.
"""
import datetime as dt
import json
import math
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import wildlife  # noqa: E402

try:
    import ephem  # pip install ephem
except ImportError:  # falls back to a rough calculation
    ephem = None

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
DOCS = ROOT / "docs"
METEO = os.environ.get("OPENMETEO_BASE", "https://api.open-meteo.com/v1")
ESPN = os.environ.get("ESPN_BASE", "https://site.api.espn.com/apis/site/v2/sports")
UA = "lakewood-daily/1.0 (personal GitHub Pages project)"
SLEEP = float(os.environ.get("API_SLEEP", "0.3"))


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def load(path, default):
    try:
        return json.loads(pathlib.Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save(path, obj):
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n")


def http_json(url, params=None, retries=3):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    for attempt in range(retries):
        try:
            time.sleep(SLEEP)
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=45) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(4 * (2 ** attempt))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries - 1:
                time.sleep(4 * (2 ** attempt))
                continue
            raise


# ============================================================ weather + sun
def get_weather(place):
    return http_json(f"{METEO}/forecast", {
        "latitude": place["lat"], "longitude": place["lng"], "timezone": place["tz"],
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
        "past_days": 30, "forecast_days": 7,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,"
                   "wind_speed_10m,wind_gusts_10m,wind_direction_10m,cloud_cover,pressure_msl",
        "hourly": "temperature_2m,precipitation_probability,weather_code,wind_speed_10m,cloud_cover,pressure_msl",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,temperature_2m_mean,sunrise,sunset,"
                 "daylight_duration,precipitation_sum,snowfall_sum,wind_speed_10m_max,wind_gusts_10m_max,"
                 "precipitation_probability_max",
    })


def day_index(raw, today):
    times = raw["daily"]["time"]
    return times.index(today) if today in times else max(0, len(times) - 8)


def hhmm(iso):
    return iso[11:16] if iso and len(iso) >= 16 else None


def build_sun(raw, today):
    d = raw["daily"]
    i = day_index(raw, today)

    def one(k):
        return {"date": d["time"][k], "sunrise": hhmm(d["sunrise"][k]), "sunset": hhmm(d["sunset"][k]),
                "daylight_s": round(d["daylight_duration"][k])}
    out = {"today": one(i), "tomorrow": one(i + 1) if i + 1 < len(d["time"]) else None}
    out["delta_s"] = round(d["daylight_duration"][i] - d["daylight_duration"][i - 1]) if i > 0 else None
    return out


def build_weather(raw, now_local, today):
    c, h, d = raw["current"], raw["hourly"], raw["daily"]
    i = day_index(raw, today)
    hours = h["time"]
    key = now_local.strftime("%Y-%m-%dT%H:00")
    ih = hours.index(key) if key in hours else 0
    p_now = h["pressure_msl"][ih]
    p_ago = h["pressure_msl"][ih - 3] if ih >= 3 else p_now
    change = (p_now - p_ago) if (p_now is not None and p_ago is not None) else 0
    trend = "rising" if change > 1 else "falling" if change < -1 else "steady"
    nxt = []
    for k in range(ih, min(ih + 24, len(hours))):
        nxt.append({"time": hours[k], "temp": round(h["temperature_2m"][k]),
                    "pop": h["precipitation_probability"][k], "code": h["weather_code"][k],
                    "wind": round(h["wind_speed_10m"][k])})
    days = []
    for k in range(i, min(i + 7, len(d["time"]))):
        days.append({"date": d["time"][k], "code": d["weather_code"][k],
                     "hi": round(d["temperature_2m_max"][k]), "lo": round(d["temperature_2m_min"][k]),
                     "precip": d["precipitation_sum"][k], "snow": d["snowfall_sum"][k],
                     "wind": round(d["wind_speed_10m_max"][k]), "gust": round(d["wind_gusts_10m_max"][k]),
                     "pop": d["precipitation_probability_max"][k]})
    return {
        "now": {"temp": round(c["temperature_2m"]), "feels": round(c["apparent_temperature"]),
                "humidity": c["relative_humidity_2m"], "code": c["weather_code"],
                "wind": round(c["wind_speed_10m"]), "gust": round(c["wind_gusts_10m"]),
                "wind_dir": c["wind_direction_10m"], "cloud": c["cloud_cover"],
                "pressure_hpa": round(c["pressure_msl"], 1),
                "pressure_inhg": round(c["pressure_msl"] * 0.02953, 2),
                "pressure_trend": trend, "pressure_change_3h_hpa": round(change, 1)},
        "next_hours": nxt, "days": days,
    }


# ================================================================== moon
def _phase_name(frac, waxing):
    # frac = fraction of the cycle 0..1 since new moon
    if frac < 0.03 or frac > 0.97:
        return "New moon"
    if frac < 0.22:
        return "Waxing crescent"
    if frac < 0.28:
        return "First quarter"
    if frac < 0.47:
        return "Waxing gibbous"
    if frac < 0.53:
        return "Full moon"
    if frac < 0.72:
        return "Waning gibbous"
    if frac < 0.78:
        return "Last quarter"
    return "Waning crescent"


def _iso(d):
    return d.replace(tzinfo=dt.timezone.utc).isoformat(timespec="minutes")


def build_moon(place, now_utc):
    SYN = 29.530588853
    if ephem is not None:
        obs = ephem.Observer()
        obs.lat, obs.lon, obs.elevation = str(place["lat"]), str(place["lng"]), place.get("elevation_m", 0)
        obs.date = ephem.Date(now_utc)
        m = ephem.Moon(obs)
        prev_new = ephem.previous_new_moon(obs.date).datetime()
        next_new = ephem.next_new_moon(obs.date).datetime()
        prev_full = ephem.previous_full_moon(obs.date).datetime()
        next_full = ephem.next_full_moon(obs.date).datetime()
        next_fq = ephem.next_first_quarter_moon(obs.date).datetime()
        next_lq = ephem.next_last_quarter_moon(obs.date).datetime()
        illum = float(m.phase)
        age = (now_utc.replace(tzinfo=None) - prev_new).total_seconds() / 86400
        rise = sett = None
        try:
            rise = _iso(obs.next_rising(m).datetime())
            sett = _iso(obs.next_setting(m).datetime())
        except Exception:
            pass
        source = "ephem"
    else:  # rough: mean lunation from a known new moon (2000-01-06 18:14 UTC), good to within ~half a day
        epoch = dt.datetime(2000, 1, 6, 18, 14)
        n = (now_utc.replace(tzinfo=None) - epoch).total_seconds() / 86400 / SYN
        age = (n - math.floor(n)) * SYN
        prev_new = epoch + dt.timedelta(days=math.floor(n) * SYN)
        next_new = prev_new + dt.timedelta(days=SYN)
        next_full = prev_new + dt.timedelta(days=SYN / 2 if age < SYN / 2 else SYN * 1.5)
        prev_full = next_full - dt.timedelta(days=SYN)
        next_fq = prev_new + dt.timedelta(days=SYN / 4 if age < SYN / 4 else SYN * 1.25)
        next_lq = prev_new + dt.timedelta(days=SYN * 0.75 if age < SYN * 0.75 else SYN * 1.75)
        illum = (1 - math.cos(2 * math.pi * age / SYN)) / 2 * 100
        rise = sett = None
        source = "approximate"
    frac = age / SYN
    waxing = frac < 0.5
    now_naive = now_utc.replace(tzinfo=None)
    days_to_new = min(abs((now_naive - prev_new).total_seconds()), abs((next_new - now_naive).total_seconds())) / 86400
    days_to_full = min(abs((now_naive - prev_full).total_seconds()), abs((next_full - now_naive).total_seconds())) / 86400
    days_to_q = min(abs((now_naive - next_fq).total_seconds()), abs((next_lq - now_naive).total_seconds())) / 86400
    near = min(days_to_new, days_to_full)
    # Almanac-style folklore rating: new/full = Best, a few days around them or quarters = Good
    rating = "Best" if near <= 1 else "Good" if (near <= 3 or days_to_q <= 1) else "Fair"
    return {"phase": _phase_name(frac, waxing), "illumination": round(illum), "age_days": round(age, 1),
            "waxing": waxing, "frac": round(frac, 3), "rise": rise, "set": sett,
            "next_new": _iso(next_new), "next_full": _iso(next_full),
            "next_first_quarter": _iso(next_fq), "next_last_quarter": _iso(next_lq),
            "almanac_rating": rating, "source": source}


# ============================================================== fishing
# Rough comfort ranges in water temperature (F): (lowest active, highest active, ideal low, ideal high).
# These are rules of thumb from general angling knowledge, not measurements for any one lake.
SPECIES_TEMPS = {
    "walleye": (33, 72, 40, 62), "northern pike": (33, 72, 38, 60), "yellow perch": (33, 75, 35, 60),
    "black crappie": (36, 80, 45, 68), "bluegill": (38, 85, 55, 78), "largemouth bass": (45, 85, 62, 80),
    "smallmouth bass": (45, 78, 58, 72), "rock bass": (45, 80, 58, 75), "muskellunge": (38, 75, 45, 68),
}


def species_fit(species, temp):
    r = SPECIES_TEMPS.get(species)
    if not r:
        return 0.0
    lo, hi, ilo, ihi = r
    if temp < lo or temp > hi:
        return 0.05
    if ilo <= temp <= ihi:
        return 1.0
    if temp < ilo:
        return 0.25 + 0.75 * (temp - lo) / max(1, ilo - lo)
    return 0.25 + 0.75 * (hi - temp) / max(1, hi - ihi)


def estimate_water_temp(raw, today):
    d = raw["daily"]
    i = day_index(raw, today)
    means = [x for x in d["temperature_2m_mean"][:i + 1] if x is not None]
    if not means:
        return None
    est = means[0]
    for m in means[1:]:
        est += 0.1 * (m - est)          # slow smoothing: lakes lag the air by a week or two
    return max(33.0, est)


def score_day(raw, k):
    """Return (score, factors, hazard) for daily index k."""
    d, h = raw["daily"], raw["hourly"]
    date = d["time"][k]
    f = []
    s = 50

    def add(name, delta, text):
        nonlocal s
        s += delta
        f.append({"name": name, "delta": delta, "text": text})

    w = d["wind_speed_10m_max"][k] or 0
    if w <= 10:
        add("Wind", 10, f"Light wind (up to {round(w)} mph)")
    elif w <= 15:
        add("Wind", 4, f"Moderate wind (up to {round(w)} mph)")
    elif w <= 20:
        add("Wind", -6, f"Breezy (up to {round(w)} mph)")
    else:
        add("Wind", -18, f"Windy (up to {round(w)} mph)")

    pr, sn = d["precipitation_sum"][k] or 0, d["snowfall_sum"][k] or 0
    if pr == 0:
        add("Precip", 5, "Dry day")
    elif pr <= 0.1:
        add("Precip", 2, "Just a little precipitation")
    elif pr <= 0.4:
        add("Precip", -5, "Some rain or snow")
    else:
        add("Precip", -15, "Wet day")
    if sn > 2:
        add("Snow", -8, f"Heavy snow ({sn:.1f} in)")

    idx = [j for j, t in enumerate(h["time"]) if t.startswith(date) and 6 <= int(t[11:13]) <= 18]
    clouds = [h["cloud_cover"][j] for j in idx if h["cloud_cover"][j] is not None]
    if clouds:
        cc = sum(clouds) / len(clouds)
        if cc >= 60:
            add("Light", 6, "Overcast, so fish feel safer in shallower water")
        elif cc < 20:
            add("Light", -3, "Bright and clear")
        else:
            add("Light", 1, "Partly cloudy")

    tm = d["temperature_2m_mean"]
    prev = [x for x in tm[max(0, k - 3):k] if x is not None]
    if prev and tm[k] is not None:
        delta = tm[k] - sum(prev) / len(prev)
        if delta <= -8:
            add("Temp trend", -10, "Sharp cooldown (fish often sulk after a cold front)")
        elif delta <= -3:
            add("Temp trend", -4, "Cooling off")
        elif delta < 3:
            add("Temp trend", 3, "Stable temperatures")
        else:
            add("Temp trend", 6, "Warming up")

    p6 = p18 = None
    for j in idx:
        if h["time"][j].endswith("T06:00"):
            p6 = h["pressure_msl"][j]
    for j, t in enumerate(h["time"]):
        if t == f"{date}T18:00":
            p18 = h["pressure_msl"][j]
    if p6 is not None and p18 is not None:
        dp = p18 - p6
        if -6 <= dp <= -1:
            add("Pressure", 5, "Slowly falling pressure (folklore favorite)")
        elif dp > 4:
            add("Pressure", -3, "Pressure climbing fast")
        elif dp < -6:
            add("Pressure", 0, "Pressure dropping fast: a front is arriving")
        else:
            add("Pressure", 2, "Steady pressure")

    hazard = None
    code = d["weather_code"][k]
    if code is not None and code >= 95:
        add("Storms", -25, "Thunderstorms in the forecast")
        hazard = "Thunderstorms possible. Stay off the water."
    elif code in (56, 57, 66, 67):
        hazard = "Freezing rain possible. Roads and ice will be slick."
    return max(5, min(95, s)), f, hazard


def label_for(score):
    return "Great" if score >= 75 else "Good" if score >= 60 else "Fair" if score >= 45 else "Slow"


def build_fishing(raw, cfg, today, moon, sun):
    i = day_index(raw, today)
    d = raw["daily"]
    est = estimate_water_temp(raw, today)
    last7 = [x for x in d["temperature_2m_mean"][max(0, i - 6):i + 1] if x is not None]
    air7 = sum(last7) / len(last7) if last7 else None
    ice = "no"
    if est is not None and est <= 36:
        ice = "likely" if (air7 is not None and air7 < 30) else "possible"
    days = []
    for k in range(i, min(i + 7, len(d["time"]))):
        score, factors, hazard = score_day(raw, k)
        days.append({"date": d["time"][k], "score": score, "label": label_for(score),
                     "factors": factors, "hazard": hazard})

    ranking = []
    if est is not None:
        for lk in cfg["lakes"]:
            sh = lk.get("shares")
            if not sh:
                continue
            fits = [(sp, pct, species_fit(sp, est)) for sp, pct in sh.items() if sp in SPECIES_TEMPS]
            total = sum(pct * ft for _, pct, ft in fits)
            top = sorted(fits, key=lambda x: x[1] * x[2], reverse=True)[:2]
            ranking.append({"id": lk["id"], "name": lk["name"], "score": round(total, 1),
                            "species": [t[0] for t in top if t[2] >= 0.3],
                            "fits": {sp: round(ft, 2) for sp, _, ft in fits}})
        ranking.sort(key=lambda r: r["score"], reverse=True)
    in_season = []
    if est is not None:
        in_season = [sp for sp, _ in sorted(SPECIES_TEMPS.items(), key=lambda kv: -species_fit(kv[0], est))
                     if species_fit(sp, est) >= 0.7]
    return {"water_est_f": round(est, 1) if est is not None else None, "ice": ice,
            "species_now": in_season, "days": days, "ranking": ranking,
            "lakes": cfg["lakes"], "moon_rating": moon["almanac_rating"],
            "sunrise": sun["today"]["sunrise"], "sunset": sun["today"]["sunset"]}


# ================================================================= sports
def iter_teams(d):
    for s in d.get("sports", []):
        for l in s.get("leagues", []):
            for t in l.get("teams", []):
                yield t.get("team", t)


def resolve_team(t, cache):
    key = f"{t['sport']}/{t['league']}/{t['match']}"
    if key in cache and cache[key].get("id"):
        return cache[key]
    d = http_json(f"{ESPN}/{t['sport']}/{t['league']}/teams", {"limit": 1000})
    want = t["match"].lower()
    for tm in iter_teams(d):
        names = {str(tm.get("displayName", "")).lower(),
                 f"{tm.get('location', '')} {tm.get('name', '')}".strip().lower()}
        if want in names:
            cache[key] = {"id": str(tm["id"]), "color": tm.get("color"), "alt": tm.get("alternateColor"),
                          "abbr": tm.get("abbreviation"), "name": tm.get("displayName")}
            log(f"  resolved {key} -> {cache[key]['id']}")
            return cache[key]
    raise RuntimeError(f"team not found: {key}")


def _score(c):
    s = c.get("score")
    if isinstance(s, dict):
        return s.get("displayValue") or (str(int(s["value"])) if s.get("value") is not None else None)
    return None if s is None else str(s)


def parse_event(ev, team_id):
    comps = ev.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]
    status = comp.get("status") or ev.get("status") or {}
    stype = status.get("type") or {}
    state = stype.get("state") or ("post" if stype.get("completed") else "pre")
    us = them = None
    for c in comp.get("competitors", []):
        tid = str((c.get("team") or {}).get("id", c.get("id", "")))
        if tid == str(team_id):
            us = c
        else:
            them = c
    if not us or not them:
        return None
    opp = them.get("team") or {}
    bc = []
    for b in comp.get("broadcasts", []) or []:
        m = (b.get("media") or {}).get("shortName") or (b.get("names") or [None])[0]
        if m:
            bc.append(m)
    link = None
    for l in ev.get("links", []) or []:
        if "summary" in (l.get("rel") or []) or "desktop" in (l.get("rel") or []):
            link = l.get("href")
            break
    return {"date": ev.get("date"), "state": state, "detail": stype.get("shortDetail") or stype.get("detail"),
            "home": us.get("homeAway") == "home", "neutral": bool(comp.get("neutralSite")),
            "opp": opp.get("shortDisplayName") or opp.get("displayName") or opp.get("name"),
            "opp_abbr": opp.get("abbreviation"), "us_score": _score(us), "opp_score": _score(them),
            "winner": us.get("winner") if state == "post" else None, "broadcast": bc[:3], "link": link}


def team_schedule(t, info, now_utc):
    base = f"{ESPN}/{t['sport']}/{t['league']}/teams/{info['id']}/schedule"
    events = []
    for params in ({}, {"season": now_utc.year + 1}):
        try:
            d = http_json(base, params or None)
        except urllib.error.HTTPError:
            if not params:
                raise
            continue
        events += [e for e in (parse_event(ev, info["id"]) for ev in d.get("events", [])) if e]
        upcoming = [e for e in events if e["state"] in ("pre", "in")]
        if upcoming or params:
            break
    games = [e for e in events if e["date"]]
    past = sorted([e for e in games if e["state"] == "post"], key=lambda e: e["date"])
    nxt = sorted([e for e in games if e["state"] in ("pre", "in")], key=lambda e: e["date"])
    return {"last": past[-1] if past else None, "next": nxt[0] if nxt else None,
            "then": nxt[1] if len(nxt) > 1 else None}


def build_sports(cfg, cache, now_utc):
    groups = []
    for g in cfg["sports_groups"]:
        teams = []
        for t in g["teams"]:
            row = {"id": t["id"], "label": t["label"], "emoji": t.get("emoji", "")}
            try:
                info = resolve_team(t, cache)
                row["color"] = info.get("color")
                row["name"] = info.get("name")
                row.update(team_schedule(t, info, now_utc))
            except Exception as e:
                log(f"  FAILED {t['id']}: {type(e).__name__}: {e}")
                row["error"] = True
            teams.append(row)
        groups.append({"id": g["id"], "label": g["label"], "teams": teams})
    return groups


# ================================================================== season
ARCHIVE = os.environ.get("OPENMETEO_ARCHIVE", "https://archive-api.open-meteo.com/v1")


def build_season(place, cfg, now_local):
    """Accumulated growing degree days (base 32 F) since Jan 1, compared with the same dates last year."""
    y, today = now_local.year, now_local.date()
    out = {"month": now_local.month, "watch": cfg.get("watch", {}).get(str(now_local.month), []),
           "birds": cfg.get("birds", {}).get(str(now_local.month), []),
           "links": cfg.get("links", {})}

    def agdd(year, end):
        d = http_json(f"{ARCHIVE}/archive", {
            "latitude": place["lat"], "longitude": place["lng"], "timezone": place["tz"],
            "temperature_unit": "fahrenheit", "start_date": f"{year}-01-01", "end_date": end.isoformat(),
            "daily": "temperature_2m_max,temperature_2m_min"})["daily"]
        tot = 0.0
        for hi, lo in zip(d["temperature_2m_max"], d["temperature_2m_min"]):
            if hi is None or lo is None:
                continue
            tot += max(0.0, (hi + lo) / 2 - 32)
        return round(tot)
    if 2 <= now_local.month <= 7:      # only worth showing while spring is happening
        end = today - dt.timedelta(days=2)   # the archive lags a couple of days
        out["agdd"] = agdd(y, end)
        try:
            out["agdd_last_year"] = agdd(y - 1, end.replace(year=y - 1))
        except Exception as e:
            log(f"  last-year AGDD failed: {e}")
        out["as_of"] = end.isoformat()
    return out


# ================================================================= hunting
def build_hunting(cfg, today):
    h = cfg.get("hunting")
    if not h:
        return None
    d0 = dt.date.fromisoformat(today)
    open_now, soon = [], []
    for s in h["seasons"]:
        a, b = dt.date.fromisoformat(s["start"]), dt.date.fromisoformat(s["end"])
        row = {"name": s["name"], "group": s["group"], "start": s["start"], "end": s["end"], "note": s.get("note", "")}
        if a <= d0 <= b:
            row["days_left"] = (b - d0).days
            open_now.append(row)
        elif 0 < (a - d0).days <= 150:
            row["days_until"] = (a - d0).days
            soon.append(row)
    open_now.sort(key=lambda r: (r["days_left"], r["name"]))
    soon.sort(key=lambda r: r["days_until"])
    last_end = max(dt.date.fromisoformat(s["end"]) for s in h["seasons"])
    return {"label": h["label"], "link": h["link"], "open_now": open_now, "coming": soon[:8],
            "safety": h.get("safety", []), "outdated": d0 > last_end}


# =================================================================== main
def main():
    cfg = load(ROOT / "config.json", None)
    if not cfg:
        log("config.json missing")
        return 2
    place = cfg["place"]
    tz = ZoneInfo(place["tz"])
    now_utc = dt.datetime.now(dt.timezone.utc)
    now_local = now_utc.astimezone(tz)
    today = now_local.date().isoformat()
    prev = load(DOCS / "data.json", {})
    out = {"generated": now_utc.isoformat(timespec="seconds"), "today": today,
           "place": {k: place.get(k) for k in ("name", "short", "lat", "lng", "tz", "greeting_name")}, "errors": []}

    def section(name, fn):
        try:
            out[name] = fn()
        except Exception as e:
            log(f"FAILED {name}: {type(e).__name__}: {e}")
            out["errors"].append(name)
            if prev.get(name):
                out[name] = prev[name]
                out[name]["stale"] = True

    raw = None
    try:
        raw = get_weather(place)
    except Exception as e:
        log(f"FAILED weather fetch: {type(e).__name__}: {e}")
        out["errors"].append("weather")
        for k in ("sun", "weather"):
            if prev.get(k):
                out[k] = prev[k]
                out[k]["stale"] = True
    if raw:
        section("sun", lambda: build_sun(raw, today))
        section("weather", lambda: build_weather(raw, now_local, today))
    section("moon", lambda: build_moon(place, now_utc))
    if raw and out.get("sun") and out.get("moon"):
        section("fishing", lambda: build_fishing(raw, cfg, today, out["moon"], out["sun"]))
    elif prev.get("fishing"):
        out["fishing"] = prev["fishing"]
        out["fishing"]["stale"] = True
    section("season", lambda: build_season(place, cfg, now_local))
    section("hunting", lambda: build_hunting(cfg, today))
    section("wildlife", lambda: wildlife.build_wildlife(cfg, STATE))
    cache = load(STATE / "espn_teams.json", {})
    section("sports", lambda: build_sports(cfg, cache, now_utc))
    save(STATE / "espn_teams.json", cache)
    save(DOCS / "data.json", out)
    log(f"done; failed sections: {out['errors'] or 'none'}")
    return 1 if len(out["errors"]) >= 5 else 0


if __name__ == "__main__":
    sys.exit(main())
