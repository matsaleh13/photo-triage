#!/usr/bin/env python3
"""
photo-preview: downscale import JPGs to _preview/ for efficient Claude processing.

Usage:
  python photo_preview.py <import_folder>
  python photo_preview.py <import_folder> --files P1010056.JPG P1010057.JPG ...

Without --files, generates previews for every JPG in the folder.
"""
import os, sys, argparse
from pathlib import Path
from PIL import Image, ExifTags

MAX_EDGE = 1920
IMAGE_EXTS = {".jpg", ".jpeg"}

def apply_orientation(img):
    try:
        exif = img._getexif()
        if exif:
            for tag, value in exif.items():
                if ExifTags.TAGS.get(tag) == "Orientation":
                    if value == 3: img = img.rotate(180, expand=True)
                    elif value == 6: img = img.rotate(270, expand=True)
                    elif value == 8: img = img.rotate(90, expand=True)
    except Exception:
        pass
    return img

def main():
    parser = argparse.ArgumentParser(description="Downscale JPGs to _preview/ for Claude processing.")
    parser.add_argument("import_folder", help="Camera import folder (e.g. .../Import/Olympus)")
    parser.add_argument("--files", nargs="+", metavar="FILENAME",
                        help="Process only these filenames (names only, not full paths)")
    args = parser.parse_args()

    import_folder = Path(args.import_folder)
    preview_folder = import_folder / "_preview"
    preview_folder.mkdir(exist_ok=True)

    all_jpgs = sorted([
        f for f in import_folder.iterdir()
        if f.suffix.lower() in IMAGE_EXTS and f.is_file()
    ])

    if args.files:
        requested = {n.lower() for n in args.files}
        jpgs = [f for f in all_jpgs if f.name.lower() in requested]
        missing = requested - {f.name.lower() for f in jpgs}
        for m in sorted(missing):
            print(f"[warn] requested file not found: {m}")
    else:
        jpgs = all_jpgs

    if not jpgs:
        print("No JPG files found.")
        sys.exit(0)

    processed = 0
    for src in jpgs:
        out = preview_folder / src.name
        if out.exists():
            print(f"[skip] {src.name} (preview exists)")
            continue
        try:
            img = Image.open(src)
            img = apply_orientation(img)
            if img.mode != "RGB":
                img = img.convert("RGB")
            longest = max(img.width, img.height)
            if longest > MAX_EDGE:
                scale = MAX_EDGE / longest
                img = img.resize(
                    (int(img.width * scale), int(img.height * scale)),
                    Image.LANCZOS
                )
            img.save(out, "JPEG", quality=85)
            print(f"[ok] {src.name}: {img.width}x{img.height}")
            processed += 1
        except Exception as e:
            print(f"[error] {src.name}: {e}")

    print(f"DONE: {processed} previews written to {preview_folder}")

if __name__ == "__main__":
    main()
