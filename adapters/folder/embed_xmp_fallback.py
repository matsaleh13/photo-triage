#!/usr/bin/env python3
"""Pure-Python embedder for XMP metadata (rating + dc:subject tags) into a JPEG,
as a fallback when exiftool is unavailable. Inserts a standard Adobe XMP APP1
segment right after the JPEG SOI marker (and after an existing APP0/JFIF if present),
matching what exiftool would produce, so Lightroom reads it identically for a
lone JPEG (no ORF pair).
"""
import sys
import xml.sax.saxutils as sx

XMP_SIG = b"http://ns.adobe.com/xap/1.0/\x00"

def build_xmp_packet(rating, tags):
    li = "\n".join(f"     <rdf:li>{sx.escape(t)}</rdf:li>" for t in tags)
    xmp = f"""<?xpacket begin=﻿ id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="photo-ingest-fallback">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:dc="http://purl.org/dc/elements/1.1/">
   <xmp:Rating>{rating}</xmp:Rating>
   <dc:subject>
    <rdf:Bag>
{li}
    </rdf:Bag>
   </dc:subject>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""
    return xmp.encode("utf-8")

def strip_existing_xmp(data):
    """Remove any existing APP1 XMP segment so we don't end up with two."""
    out = bytearray()
    i = 0
    assert data[0:2] == b"\xff\xd8"
    out += data[0:2]
    i = 2
    while i < len(data):
        if data[i] != 0xFF:
            # not a marker, copy rest
            out += data[i:]
            break
        marker = data[i:i+2]
        if marker in (b"\xff\xd8", b"\xff\xd9") or 0xD0 <= data[i+1] <= 0xD7:
            out += marker
            i += 2
            continue
        if data[i+1] == 0xDA:  # SOS -> rest is scan data, copy all
            out += data[i:]
            break
        seglen = (data[i+2] << 8) | data[i+3]
        segdata = data[i+2:i+2+seglen]
        payload = segdata[2:]
        if marker == b"\xff\xe1" and payload.startswith(XMP_SIG):
            # skip this segment (drop existing XMP)
            pass
        else:
            out += data[i:i+2+seglen]
        i += 2 + seglen
    return bytes(out)

def embed(path, rating, tags):
    with open(path, "rb") as f:
        data = f.read()
    assert data[0:2] == b"\xff\xd8", f"{path} is not a JPEG"
    data = strip_existing_xmp(data)

    xmp_packet = build_xmp_packet(rating, tags)
    segment_payload = XMP_SIG + xmp_packet
    seglen = len(segment_payload) + 2
    if seglen > 65535:
        raise ValueError("XMP packet too large for a single APP1 segment")
    app1 = b"\xff\xe1" + seglen.to_bytes(2, "big") + segment_payload

    # Insert right after SOI, and after APP0/JFIF if present (standard placement).
    insert_at = 2
    if data[2:4] == b"\xff\xe0":
        seg2len = (data[4] << 8) | data[5]
        insert_at = 4 + seg2len

    new_data = data[:insert_at] + app1 + data[insert_at:]
    with open(path, "wb") as f:
        f.write(new_data)
    return True

if __name__ == "__main__":
    import json
    results_path = sys.argv[1]
    results = json.load(open(results_path))
    import os
    folder = os.path.dirname(os.path.abspath(results_path))
    for e in results:
        fpath = os.path.join(folder, e["file"])
        embed(fpath, e["rating"], e.get("tags", []))
        print(f"[ok:embedded-fallback] {e['file']}: rating={e['rating']}, tags={e.get('tags',[])}")
