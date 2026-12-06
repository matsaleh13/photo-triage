#!/usr/bin/env python3
"""write_xmp.py: write rating + tags for folder-pipeline images (photo-triage-folder).

Semantics (RULES.md section 7):
  * rating  -> OVERWRITES any existing rating.
  * tags    -> MERGED (union) with existing keywords; nothing is ever removed.
  * a field that is absent from an entry is left untouched, so a keywords-only or
    rating-only pass never disturbs the other (phase selection).

Routing (Lightroom Classic ignores sidecars for JPEG/TIFF/PSD/DNG):
  * JPG with a matching ORF  -> <stem>.xmp sidecar (Lightroom reads the ORF's sidecar)
  * JPEG-only (no ORF)       -> embedded in the file with exiftool (needs exiftool on PATH)

Usage:
    python write_xmp.py <results.json> [--log write-log.jsonl] [--dry-run]
results.json: [{"file": "P5120048.JPG", "rating": 4, "tags": ["owl","bird"]}, ...]
    "file" may be absolute, else relative to the results.json folder.
The optional log records, per image, the previous rating/tags and what was written.
"""
import argparse, json, re, shutil, subprocess, sys
from datetime import datetime
from pathlib import Path

NS = ('xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/"')
TEMPLATE = """<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="photo-triage">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:dc="http://purl.org/dc/elements/1.1/">
   <xmp:Rating>0</xmp:Rating>
   <xmp:ModifyDate>{date}</xmp:ModifyDate>
   <dc:subject>
    <rdf:Bag>
    </rdf:Bag>
   </dc:subject>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
"""


def esc(t):
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def unesc(t):
    return t.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def merge(existing, new):
    out, seen = [], set()
    for t in list(existing) + list(new):
        k = t.strip().lower()
        if k and k not in seen:
            seen.add(k); out.append(t.strip())
    return out


def read_sidecar(text):
    m = re.search(r"<xmp:Rating>(-?\d+)</xmp:Rating>", text)
    rating = int(m.group(1)) if m else None
    subj = re.search(r"<dc:subject>(.*?)</dc:subject>", text, re.S)
    tags = [unesc(x) for x in re.findall(r"<rdf:li[^>]*>(.*?)</rdf:li>", subj.group(1), re.S)] if subj else []
    return rating, tags


def apply_to_sidecar(text, rating, tags, date):
    if rating is not None:
        tag = f"<xmp:Rating>{rating}</xmp:Rating>"
        if re.search(r"<xmp:Rating>.*?</xmp:Rating>", text):
            text = re.sub(r"<xmp:Rating>.*?</xmp:Rating>", tag, text)
        else:
            text = text.replace("</rdf:Description>", f"   {tag}\n  </rdf:Description>", 1)
    if tags is not None:
        items = "\n".join(f"     <rdf:li>{esc(t)}</rdf:li>" for t in tags)
        block = f"<dc:subject>\n    <rdf:Bag>\n{items}\n    </rdf:Bag>\n   </dc:subject>"
        if re.search(r"<dc:subject>.*?</dc:subject>", text, re.S):
            text = re.sub(r"<dc:subject>.*?</dc:subject>", lambda _m: block, text, flags=re.S)
        else:
            text = text.replace("</rdf:Description>", f"   {block}\n  </rdf:Description>", 1)
        if "xmlns:dc=" not in text:
            text = text.replace("xmlns:xmp=", 'xmlns:dc="http://purl.org/dc/elements/1.1/"\n    xmlns:xmp=', 1)
    return text


def has_orf(p):
    return any(p.with_suffix(e).exists() for e in (".ORF", ".orf"))


def exif_read(exiftool, p):
    r = subprocess.run([exiftool, "-j", "-XMP:Rating", "-XMP-dc:Subject", "-sep", "||", str(p)],
                       capture_output=True, text=True)
    try:
        d = json.loads(r.stdout)[0]
    except Exception:
        return None, []
    subj = d.get("Subject", [])
    if isinstance(subj, str):
        subj = subj.split("||")
    return d.get("Rating"), list(subj)


def exif_write(exiftool, p, rating, tags):
    args = [exiftool, "-overwrite_original", "-P"]
    if rating is not None:
        args.append(f"-XMP:Rating={rating}")
    if tags is not None:
        args.append("-XMP-dc:Subject=")          # clear first; clear+append in one call is unreliable
    r = subprocess.run(args + [str(p)], capture_output=True, text=True)
    if r.returncode:
        return False, r.stderr.strip()
    if tags:
        r = subprocess.run([exiftool, "-overwrite_original", "-P"] + [f"-XMP-dc:Subject+={t}" for t in tags] + [str(p)],
                           capture_output=True, text=True)
        if r.returncode:
            return False, r.stderr.strip()
    return True, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results"); ap.add_argument("--log"); ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    rp = Path(a.results)
    results = json.loads(rp.read_text(encoding="utf-8"))
    date = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    exiftool = shutil.which("exiftool")
    n = dict(sidecar=0, embedded=0, skipped=0, failed=0)
    log = open(a.log, "a", encoding="utf-8") if a.log else None
    for e in results:
        img = Path(e["file"]) if Path(e["file"]).is_absolute() else rp.parent / e["file"]
        if not img.exists():
            print(f"[warn] not found: {img}"); n["skipped"] += 1; continue
        rating, new_tags = e.get("rating"), e.get("tags")
        orf = has_orf(img)
        xmp = img.with_suffix(".xmp")
        if orf:
            text = xmp.read_text(encoding="utf-8") if xmp.exists() else TEMPLATE.format(date=date)
            old_rating, old_tags = read_sidecar(text)
        else:
            if not exiftool:
                print(f"[error] {img.name}: JPEG-only needs exiftool (or run embed_xmp_fallback.py)"); n["failed"] += 1; continue
            old_rating, old_tags = exif_read(exiftool, img)
        merged = merge(old_tags, new_tags) if new_tags is not None else None
        rec = {"file": img.name, "route": "sidecar" if orf else "embedded",
               "old_rating": old_rating, "old_tags": old_tags, "new_rating": rating, "new_tags": merged}
        if a.dry_run:
            print("[dry]", rec); continue
        if orf:
            xmp.write_text(apply_to_sidecar(text, rating, merged, date), encoding="utf-8")
            n["sidecar"] += 1
        else:
            ok, err = exif_write(exiftool, img, rating, merged)
            if not ok:
                print(f"[error] {img.name}: {err}"); n["failed"] += 1; rec["error"] = err
            else:
                n["embedded"] += 1
        if log:
            log.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("DONE:", n)
    sys.exit(1 if n["failed"] else 0)


if __name__ == "__main__":
    main()
