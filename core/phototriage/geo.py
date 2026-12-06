"""Geotag matching for the Lightroom path (and any naive-time source).

Reuses the proven matcher in adapters/geo/geotag.py (track loading, interpolation,
stationary/snap rules). Capture times come from Lightroom metadata (camera-local wall
clock) and are converted with a fixed UTC offset or an IANA tz.
Writes nothing to images: returns decisions {id: {geo: {lat, lon, source, status}}}.
"""
import importlib.util, sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

_GT = None


def _geotag():
    global _GT
    if _GT is None:
        here = Path(__file__).resolve()
        for cand in (here.parents[2] / "adapters" / "geo" / "geotag.py",):
            if cand.exists():
                spec = importlib.util.spec_from_file_location("geotag", cand)
                _GT = importlib.util.module_from_spec(spec); sys.modules["geotag"] = _GT
                spec.loader.exec_module(_GT)
                break
        else:
            raise FileNotFoundError("adapters/geo/geotag.py not found")
    return _GT


def parse_offset_secs(txt):
    g = _geotag()
    return g.parse_offset(txt)


def match_photos(photos, track_dirs, utc_offset=None, tz="America/Chicago", clock_offset=0.0,
                 max_gap=600, snap=120, stationary_radius=100, stationary_max_gap=10800,
                 cache=None, overwrite=True):
    g = _geotag()
    T, LA, LO, st = g.load_tracks_cached(track_dirs, cache)
    forced = g.parse_offset(utc_offset) if utc_offset else None
    zone = ZoneInfo(tz)
    out, counts = {}, {}
    for p in photos:
        if p.get("existing_gps") and not overwrite:
            status = "kept_existing"
        elif not p.get("time"):
            status = "no_time"
        else:
            d = datetime.fromisoformat(p["time"])
            if forced is not None:
                t = (d - datetime(1970, 1, 1)).total_seconds() - forced
            else:
                t = d.replace(tzinfo=zone).timestamp()
            t -= clock_offset
            status, la, lo, gap, dist = g.match(t, T, LA, LO, max_gap, snap, stationary_max_gap, stationary_radius)
            if la is not None:
                out[str(p["id"])] = {"geo": {"lat": la, "lon": lo, "source": "gpx", "status": status}}
        counts[status] = counts.get(status, 0) + 1
    return out, counts, st
