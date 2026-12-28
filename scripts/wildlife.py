"""Recent wildlife near the place: every species logged lately (iNaturalist + eBird for birds).

No "unusual" baseline math: in a quiet area, a plain list of what people have actually seen is more useful.
Only eBird's own "notable" flag is kept as a badge. Standard library only.
"""
import datetime as dt
import json
import os
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request

INAT = os.environ.get("INAT_BASE", "https://api.inaturalist.org/v1")
EBIRD = os.environ.get("EBIRD_BASE", "https://api.ebird.org/v2")
EBIRD_KEY = os.environ.get("EBIRD_API_KEY", "").strip()   # .strip(): a stray newline in a secret breaks the header
SLEEP = float(os.environ.get("INAT_SLEEP", "1.1"))        # iNaturalist asks for <= ~60 requests/min
UA = "lakewood-daily/1.0 (personal GitHub Pages project)"
RANKS_OK = {"species", "subspecies", "variety", "hybrid", "form"}
MAX_PAGES = 5   # 200 observations a page


def log(*a):
    import sys
    print(*a, file=sys.stderr, flush=True)


def _get(url, params=None, headers=None, retries=4):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    hdrs = {"User-Agent": UA, "Accept": "application/json"}
    hdrs.update(headers or {})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(5 * 2 ** attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries - 1:
                time.sleep(5 * 2 ** attempt)
                continue
            raise


def inat(path, params):
    time.sleep(SLEEP)
    return _get(f"{INAT}{path}", params)


def resolve_taxa(names, cache):
    ids = []
    for name in names:
        key = name.lower()
        if key not in cache:
            tid = None
            for r in inat("/taxa", {"q": name, "per_page": 15, "is_active": "true"}).get("results", []):
                if r.get("name", "").lower() == key:
                    tid = r["id"]
                    break
            cache[key] = tid
            log(f"  taxon {name!r} -> {tid}")
        if cache[key]:
            ids.append(cache[key])
        else:
            log(f"  WARNING: could not resolve taxon {name!r}; skipping it")
    return ids


def photo_of(t):
    p = (t or {}).get("default_photo") or {}
    # only show photos that carry an open licence
    if p.get("license_code") and p.get("medium_url"):
        return p["medium_url"]
    return None


def inat_group(site, names, window_days, tax_cache):
    ids = resolve_taxa(names, tax_cache)
    if not ids:
        return {}
    d1 = (dt.date.today() - dt.timedelta(days=window_days)).isoformat()
    base = {"lat": site["lat"], "lng": site["lng"], "radius": round(site["radius_miles"] * 1.609344, 2),
            "d1": d1, "taxon_id": ",".join(map(str, ids)), "quality_grade": "research,needs_id",
            "order_by": "observed_on", "order": "desc", "per_page": 200, "photos": "false"}
    sp = {}
    for page in range(1, MAX_PAGES + 1):
        d = inat("/observations", dict(base, page=page))
        res = d.get("results", [])
        for o in res:
            t = o.get("taxon")
            if not t or t.get("rank") not in RANKS_OK or not o.get("observed_on"):
                continue
            e = sp.setdefault(t["id"], {"sci": t.get("name"), "common": t.get("preferred_common_name"),
                                        "photo": photo_of(t), "last": o["observed_on"], "n": 0,
                                        "place": o.get("place_guess"), "research": False, "src": ["iNaturalist"]})
            e["n"] += 1
            if o["observed_on"] > e["last"]:
                e["last"] = o["observed_on"]
            if o.get("quality_grade") == "research":
                e["research"] = True
        if len(res) < 200:
            break
    return sp


def ebird_birds(site, window_days):
    km = min(50, round(site["radius_miles"] * 1.609344))
    back = max(1, min(30, window_days))
    params = {"lat": site["lat"], "lng": site["lng"], "dist": km, "back": back, "maxResults": 10000}
    hdr = {"X-eBirdApiToken": EBIRD_KEY}
    recent = _get(f"{EBIRD}/data/obs/geo/recent", params, hdr)
    notable = {r["speciesCode"] for r in _get(f"{EBIRD}/data/obs/geo/recent/notable", params, hdr)}
    out = {}
    for r in recent:
        e = out.setdefault(r["speciesCode"], {"sci": r.get("sciName"), "common": r.get("comName"), "last": "",
                                               "n": 0, "max": 0, "place": None, "notable": r["speciesCode"] in notable})
        day = (r.get("obsDt") or "")[:10]
        e["n"] += 1
        e["max"] = max(e["max"], r.get("howMany") or 0)
        if day >= e["last"]:
            e["last"], e["place"] = day, r.get("locName")
    return out


def build_wildlife(cfg, state_dir):
    w = cfg.get("wildlife")
    if not w:
        return None
    site = {"lat": cfg["place"]["lat"], "lng": cfg["place"]["lng"], "radius_miles": w.get("radius_miles", 20)}
    cache_path = pathlib.Path(state_dir) / "taxa.json"
    try:
        tax = json.loads(cache_path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        tax = {}
    groups, failures = [], 0
    for g in w["groups"]:
        win = g.get("window_days", w.get("window_days", 30))
        row = {"id": g["id"], "label": g["label"], "emoji": g.get("emoji", ""), "window_days": win, "species": []}
        try:
            sp = {}
            for v in inat_group(site, g["taxa"], win, tax).values():
                sp[(v["sci"] or "").lower()] = v
            if g.get("ebird") and EBIRD_KEY:
                try:
                    for v in ebird_birds(site, win).values():
                        k = (v["sci"] or "").lower()
                        if k in sp:
                            cur = sp[k]
                            cur["src"].append("eBird")
                            cur["n"] += v["n"]
                            cur["max"] = v["max"]
                            cur["notable"] = v["notable"]
                            cur["last"] = max(cur["last"], v["last"])
                            cur["place"] = v["place"] if v["last"] >= cur["last"] else cur["place"]
                        else:
                            v["src"] = ["eBird"]
                            v["photo"] = None
                            sp[k] = v
                except Exception as e:
                    log(f"  eBird failed: {type(e).__name__}: {e}")
                    row["ebird_error"] = True
            elif g.get("ebird"):
                row["ebird_missing"] = True
            row["species"] = sorted(
                ({"sci": v["sci"], "common": v.get("common") or v["sci"], "photo": v.get("photo"), "last": v["last"],
                  "n": v["n"], "max": v.get("max") or None, "place": v.get("place"),
                  "notable": bool(v.get("notable")), "src": v["src"],
                  "unconfirmed": ("iNaturalist" in v["src"] and "eBird" not in v["src"] and not v.get("research"))}
                 for v in sp.values()), key=lambda s: (s["last"], s["n"]), reverse=True)
        except Exception as e:
            log(f"  FAILED group {g['id']}: {type(e).__name__}: {e}")
            row["error"] = True
            failures += 1
        groups.append(row)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(tax, indent=1) + "\n")
    if failures == len(groups):
        raise RuntimeError("every wildlife group failed")
    return {"radius_miles": site["radius_miles"], "groups": groups}
