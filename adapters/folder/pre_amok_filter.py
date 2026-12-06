#!/usr/bin/env python3
"""
pre_amok_filter.py: Move low-scored photos out of the import folder before running Amok EXIF Sorter.

Reads each .xmp sidecar in the import folder, extracts xmp:Rating, and moves any image
with a rating at or below --max-rating (default 2) to a _low_score/ subfolder. Moves the
full file set: JPG, ORF (if present), and XMP sidecar.

Usage:
    python pre_amok_filter.py <import_folder> [--max-rating N] [--dry-run]

Arguments:
    import_folder   Path to the camera import folder (e.g. ~/OneDrive/Pictures/Import/Olympus)

Options:
    --max-rating N  Move files with rating <= N. Default: 2.
    --dry-run       Print what would be moved without actually moving anything.
    --dest NAME     Name of the destination subfolder. Default: _low_score.

Examples:
    python pre_amok_filter.py ~/OneDrive/Pictures/Import/Olympus
    python pre_amok_filter.py ~/OneDrive/Pictures/Import/Olympus --max-rating 1
    python pre_amok_filter.py ~/OneDrive/Pictures/Import/Olympus --dry-run
"""
import argparse
import re
import shutil
import sys
from pathlib import Path


EXTENSIONS = [".JPG", ".jpg", ".ORF", ".orf", ".xmp", ".XMP"]


def parse_rating(xmp_text: str) -> int | None:
    """Extract xmp:Rating value from XMP sidecar text. Returns None if not found."""
    match = re.search(r"<xmp:Rating>\s*(\d+)\s*</xmp:Rating>", xmp_text)
    if match:
        return int(match.group(1))
    return None


def find_companions(stem: str, import_folder: Path) -> list[Path]:
    """Return all existing files (JPG, ORF, XMP) for a given base filename stem.
    Deduplicates by lowercased name to handle a case-insensitive Windows filesystem
    where *.JPG and *.jpg (etc.) can both report as "existing" for the same physical
    file. NOTE: resolve()-based dedup does NOT work reliably here -- on some mounts
    (e.g. a Cowork device_bash session's view of a Windows-side folder) each case
    variant resolves to a distinct path even though only one physical file exists,
    which caused shutil.move to be called twice on the same file (crash on the
    second call, since the file was already moved under the first name)."""
    seen_names: set[str] = set()
    companions = []
    for ext in EXTENSIONS:
        candidate = import_folder / (stem + ext)
        if candidate.exists():
            key = candidate.name.lower()
            if key not in seen_names:
                seen_names.add(key)
                companions.append(candidate)
    return companions


def main():
    parser = argparse.ArgumentParser(description="Move low-scored photos before Amok EXIF Sorter.")
    parser.add_argument("import_folder", help="Path to the import folder")
    parser.add_argument("--max-rating", type=int, default=2,
                        help="Move files with rating <= this value (default: 2)")
    parser.add_argument("--dest", default="_low_score",
                        help="Destination subfolder name (default: _low_score)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print what would be moved without moving anything")
    args = parser.parse_args()

    import_folder = Path(args.import_folder).expanduser().resolve()
    if not import_folder.is_dir():
        print(f"ERROR: Import folder not found: {import_folder}")
        sys.exit(1)

    dest_folder = import_folder / args.dest
    max_rating = args.max_rating
    dry_run = args.dry_run

    if dry_run:
        print(f"[DRY RUN] Would filter rating <= {max_rating} -> {dest_folder.name}/")
    else:
        print(f"Filtering rating <= {max_rating} -> {dest_folder.name}/")

    # Find all XMP sidecars in the import folder (not in subfolders).
    # Deduplicate by stem (case-insensitive) to handle Windows case-insensitive filesystem
    # where *.xmp and *.XMP globs return the same files.
    seen_stems: set[str] = set()
    xmp_files = []
    for p in sorted(import_folder.glob("*.xmp")) + sorted(import_folder.glob("*.XMP")):
        key = p.stem.lower()
        if key not in seen_stems:
            seen_stems.add(key)
            xmp_files.append(p)

    if not xmp_files:
        print("No XMP sidecar files found. Nothing to filter.")
        print("Tip: Run the ingest workflow (photo-score + write_xmp.py) before this script.")
        sys.exit(0)

    to_move: list[tuple[str, int, list[Path]]] = []
    unrated: list[str] = []
    kept: int = 0

    for xmp_path in xmp_files:
        xmp_text = xmp_path.read_text(encoding="utf-8", errors="replace")
        rating = parse_rating(xmp_text)
        stem = xmp_path.stem

        if rating is None:
            unrated.append(xmp_path.name)
            continue

        if rating <= max_rating:
            companions = find_companions(stem, import_folder)
            to_move.append((stem, rating, companions))
        else:
            kept += 1

    # Report plan
    print(f"\nFound {len(xmp_files)} XMP sidecars:")
    print(f"  Will move : {len(to_move)} (rating <= {max_rating})")
    print(f"  Will keep : {kept} (rating > {max_rating})")
    if unrated:
        print(f"  No rating : {len(unrated)} (skipped — no xmp:Rating tag)")

    if not to_move:
        print("\nNothing to move.")
        return

    if not dry_run:
        print()
        answer = input(f"Move {len(to_move)} images ({sum(len(c) for _, _, c in to_move)} files) to {dest_folder.name}/? [y/N] ").strip().lower()
        if answer != "y":
            print("Aborted.")
            sys.exit(0)

    print()
    if not dry_run:
        dest_folder.mkdir(exist_ok=True)

    moved_files = 0
    for stem, rating, companions in sorted(to_move, key=lambda x: x[0]):
        filenames = [f.name for f in companions]
        print(f"  [rating={rating}] {stem}: {', '.join(filenames)}")
        if not dry_run:
            for src in companions:
                shutil.move(str(src), str(dest_folder / src.name))
                moved_files += 1

    print()
    if dry_run:
        print(f"[DRY RUN] Would have moved {sum(len(c) for _, _, c in to_move)} files "
              f"({len(to_move)} images) to {dest_folder.name}/")
    else:
        print(f"DONE: {moved_files} files ({len(to_move)} images) moved to {dest_folder}/")

    if unrated:
        print(f"\nNote: {len(unrated)} XMP files had no rating and were left in place:")
        for name in unrated:
            print(f"  {name}")


if __name__ == "__main__":
    main()
