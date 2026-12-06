#!/usr/bin/env python3
"""
cleanup.py: Post-ingest cleanup — delete _preview/ folder and ingest-results-temp.json.

Usage: python cleanup.py <import_folder> [project_folder]

  import_folder   — e.g. ~/OneDrive/Pictures/Import/Olympus
  project_folder  — optional; defaults to ~/OneDrive/Documents/Claude/Projects/Photography
"""
import os
import sys
import shutil
from pathlib import Path


def main():
    if len(sys.argv) < 2:
        print("Usage: cleanup.py <import_folder> [project_folder]")
        sys.exit(1)

    import_folder = Path(sys.argv[1])
    if len(sys.argv) >= 3:
        project_folder = Path(sys.argv[2])
    else:
        project_folder = Path(os.path.expanduser("~/OneDrive/Documents/Claude/Projects/Photography"))

    preview_folder = import_folder / "_preview"
    temp_results = project_folder / "ingest-results-temp.json"

    if preview_folder.exists():
        shutil.rmtree(str(preview_folder))
        print(f"Deleted {preview_folder}")
    else:
        print(f"[skip] _preview/ not found at {preview_folder}")

    if temp_results.exists():
        temp_results.unlink()
        print(f"Deleted {temp_results}")
    else:
        print("[skip] ingest-results-temp.json not found")

    print("DONE: cleanup complete")


if __name__ == "__main__":
    main()
