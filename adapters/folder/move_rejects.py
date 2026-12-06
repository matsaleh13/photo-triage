#!/usr/bin/env python3
"""
move_rejects.py: Move rejected JPG+ORF pairs to _rejected/ subfolder.

Usage: python move_rejects.py <import_folder> <rejects_json>

  import_folder  — e.g. ~/OneDrive/Pictures/Import/Olympus
  rejects_json   — JSON file containing a list of filenames to reject,
                   e.g. ["P5120049.JPG", "P5120053.JPG"]
"""
import json
import shutil
import sys
from pathlib import Path


def main():
    if len(sys.argv) < 3:
        print("Usage: move_rejects.py <import_folder> <rejects_json>")
        sys.exit(1)

    import_folder = Path(sys.argv[1])
    rejects_json = Path(sys.argv[2])

    rejected_files = json.loads(rejects_json.read_text(encoding="utf-8"))

    if not rejected_files:
        print("No rejects. Nothing to move.")
        return

    rejected_folder = import_folder / "_rejected"
    rejected_folder.mkdir(exist_ok=True)

    moved = 0
    for fname in rejected_files:
        stem = Path(fname).stem
        for ext in [".JPG", ".jpg", ".ORF", ".orf"]:
            src = import_folder / (stem + ext)
            if src.exists():
                shutil.move(str(src), str(rejected_folder / src.name))
                print(f"Moved {src.name} → _rejected/")
                moved += 1

    print(f"DONE: {moved} files moved to {rejected_folder}")


if __name__ == "__main__":
    main()
