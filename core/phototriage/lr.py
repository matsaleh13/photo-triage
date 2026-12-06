"""Lightroom MCP glue: normalize tool dumps, build write payloads, verify responses.

Python cannot call the MCP; Claude makes the calls and drops each raw result in a file.
These helpers parse those files and build the argument lists for the writes.
"""
import json, re
from datetime import datetime
from pathlib import Path

DT_FORMATS = ["%m/%d/%Y %I:%M:%S.%f %p", "%m/%d/%Y %I:%M:%S %p", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"]


def _unwrap(obj):
    """Tool results may be wrapped as [{'type':'text','text':'<json>'}]."""
    if isinstance(obj, list) and obj and isinstance(obj[0], dict) and obj[0].get("type") == "text":
        try:
            return json.loads(obj[0]["text"])
        except (ValueError, KeyError):
            return obj
    return obj


def load_dump(path):
    return _unwrap(json.loads(Path(path).read_text(encoding="utf-8")))


def parse_dt(s):
    if not s:
        return None
    s = s.strip()
    for f in DT_FORMATS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    return None


def _num(s, pat):
    m = re.search(pat, str(s or ""))
    return float(m.group(1)) if m else None


def normalize(selection_files, metadata_files=(), existing=None):
    """-> list of photo records. selection rows: id, filename, rating, dateTimeOriginal, path.
    metadata adds exposure, camera, keywords, GPS. Capture time is treated as camera-local
    wall-clock (naive); `epoch` is its naive-UTC seconds, used only for gaps and ordering."""
    photos = {}
    for f in selection_files:
        d = load_dump(f)
        rows = d.get("photos", d.get("items", [])) if isinstance(d, dict) else d
        for r in rows:
            photos[r["id"]] = {"id": r["id"], "name": r.get("filename"), "path": r.get("path"),
                               "existing_rating": r.get("rating") or 0,
                               "time_raw": r.get("dateTimeOriginal")}
    for f in metadata_files:
        d = load_dump(f)
        for r in (d.get("photos", []) if isinstance(d, dict) else d):
            p = photos.setdefault(r["id"], {"id": r["id"], "name": r.get("filename")})
            p["name"] = p.get("name") or r.get("filename")
            p["path"] = p.get("path") or r.get("path")
            p["time_raw"] = p.get("time_raw") or r.get("dateTimeOriginal")
            p["camera"] = r.get("cameraModel")
            p["exposure_bias"] = _num(r.get("exposureBias"), r"(-?[\d.]+)")
            p["aperture"] = _num(r.get("aperture"), r"([\d.]+)\s*$")
            p["focal_length"] = _num(r.get("focalLength"), r"([\d.]+)")
            p["iso"] = _num(r.get("isoSpeedRating"), r"([\d.]+)")
            ss = str(r.get("shutterSpeed") or "")
            m = re.match(r"1/([\d.]+)", ss)
            p["shutter"] = (1 / float(m.group(1))) if m else _num(ss, r"([\d.]+)")
            p["existing_keywords"] = r.get("keywordPaths") or r.get("keywords") or []
            lat, lon = r.get("latitude"), r.get("longitude")
            if lat is None and isinstance(r.get("gps"), dict):
                lat, lon = r["gps"].get("latitude"), r["gps"].get("longitude")
            p["existing_gps"] = [lat, lon] if lat is not None and lon is not None else None
            p["is_virtual_copy"] = bool(r.get("isVirtualCopy"))
            p["has_raw"] = None
    out = []
    for p in photos.values():
        dt = parse_dt(p.get("time_raw"))
        p["time"] = dt.isoformat() if dt else None
        p["epoch"] = dt.timestamp() if dt else 0.0
        if p["name"]:
            out.append(p)
    out.sort(key=lambda p: (p["epoch"], p["name"]))
    return out


def dedupe_catalog_records(photos):
    """Same filename + capture time, different ids -> keep first as original, list the rest."""
    seen, dups = {}, []
    for p in photos:
        k = (p["name"], p["time"])
        if k in seen:
            dups.append({"id": p["id"], "mirror_of": seen[k]})
        else:
            seen[k] = p["id"]
    return dups


def rating_calls(decs, only_changed_from=None):
    """-> [{'rating': n, 'photo_ids': [...]}] one call per rating value (rating only).
    Existing ratings are overwritten (RULES 7). `only_changed_from` {id: old} skips no-ops."""
    by = {}
    for k, d in decs.items():
        if "rating" not in d:
            continue
        if only_changed_from is not None and only_changed_from.get(str(k)) == d["rating"]:
            continue
        by.setdefault(d["rating"], []).append(int(k) if str(k).isdigit() else k)
    return [{"rating": r, "photo_ids": sorted(ids)} for r, ids in sorted(by.items())]


def keyword_calls(decs, existing_kw, include_palette=True, vocab_paths=None):
    """Merge semantics (RULES 7): never remove; only add what a photo lacks. Photos are
    grouped by the exact set of keywords to add so each call is `add_keywords` for many
    photos. `existing_kw` {id: [keyword paths or names]}; `vocab_paths` maps tag->'Parent|Child'
    path from list_keywords so hierarchy is reused instead of creating duplicates."""
    groups = {}
    for k, d in decs.items():
        want = list(d.get("tags", []))
        if include_palette:
            want += list(d.get("palette", []))
        have = {re.split(r"[|/]", x)[-1].strip().lower() for x in existing_kw.get(str(k), [])}
        add = [t for t in want if t.lower() not in have]
        if not add:
            continue
        add = [(vocab_paths or {}).get(t.lower(), t) for t in add]
        groups.setdefault(tuple(sorted(add)), []).append(int(k) if str(k).isdigit() else k)
    return [{"add_keywords": list(g), "photo_ids": sorted(ids)} for g, ids in groups.items()]


def gps_calls(decs):
    """-> [{'latitude','longitude','photo_ids'}], grouped by identical coordinates (overwrite)."""
    groups = {}
    for k, d in decs.items():
        g = d.get("geo")
        if g and g.get("lat") is not None:
            groups.setdefault((round(g["lat"], 6), round(g["lon"], 6)), []).append(int(k) if str(k).isdigit() else k)
    return [{"latitude": a, "longitude": b, "photo_ids": sorted(ids)} for (a, b), ids in groups.items()]


def verify_write(sent_ids, response):
    """response: parsed tool result. Returns (ok, updated, missing)."""
    r = _unwrap(response)
    if isinstance(r, str):
        try:
            r = json.loads(r)
        except ValueError:
            r = {}
    updated = r.get("updated", 0)
    updated = len(updated) if isinstance(updated, list) else int(updated or 0)
    missing = r.get("missing", []) or []
    return (updated == len(sent_ids) and not missing and r.get("success", True) is not False), updated, missing
