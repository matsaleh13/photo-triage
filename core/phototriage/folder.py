"""Folder-pipeline glue: normalize an import folder into photos.json; export decisions
to the results.json that adapters/folder/write_xmp.py consumes."""
import json
from datetime import datetime
from pathlib import Path

EXIF_IFD = 0x8769


def _rat(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        try:
            return v[0] / v[1]
        except Exception:
            return None


def read_exif(path):
    """-> (datetime|None, exposure_bias, aperture, focal_length, iso, shutter). Pillow only."""
    from PIL import Image
    try:
        im = Image.open(path)
        ex = im.getexif()
        ifd = ex.get_ifd(EXIF_IFD)
        raw = ifd.get(36867) or ex.get(306)
        dt = datetime.strptime(raw, "%Y:%m:%d %H:%M:%S") if raw else None
        return (dt, _rat(ifd.get(37380)), _rat(ifd.get(33437)), _rat(ifd.get(37386)),
                ifd.get(34855), _rat(ifd.get(33434)))
    except Exception:
        return (None,) * 6


def normalize_folder(folder, files=None, exts=(".jpg", ".jpeg")):
    folder = Path(folder)
    out = []
    want = {f.lower() for f in files} if files else None
    for i, f in enumerate(sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in exts)):
        if want and f.name.lower() not in want:
            continue
        dt, ev, ap, fl, iso, sh = read_exif(f)
        src = "exif"
        if dt is None:
            dt, src = datetime.fromtimestamp(f.stat().st_mtime), "mtime"
        out.append({"id": f.name, "name": f.name, "path": str(f), "time": dt.isoformat(), "time_source": src,
                    "epoch": dt.timestamp(), "exposure_bias": ev, "aperture": ap, "focal_length": fl,
                    "iso": iso, "shutter": sh, "existing_rating": 0, "existing_keywords": [],
                    "has_raw": any(f.with_suffix(e).exists() for e in (".ORF", ".orf", ".NEF", ".nef"))})
    return out


def export_results(decs, photos, out, min_rating=None):
    """Write results.json for write_xmp.py. Only fields present in the decision are exported,
    so a rating-only or keywords-only run never touches the other field."""
    res = []
    for p in photos:
        d = decs.get(str(p["id"]))
        if not d:
            continue
        e = {"file": p.get("path") or p["name"]}
        if "rating" in d:
            e["rating"] = d["rating"]
        if "tags" in d or "palette" in d:
            e["tags"] = list(d.get("tags", [])) + list(d.get("palette", []))
        if len(e) > 1:
            res.append(e)
    Path(out).write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    return len(res)
