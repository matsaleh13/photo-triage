---
name: photo-triage-folder
description: Pre-Lightroom ingest triage of an import folder (JPG+ORF pairs): previews, scene batching, brackets, 1-5 rating, keywords, palette, geotag, XMP/embedded writes, reject moves, pre-Amok filter. Shared core rules with photo-triage-lightroom. Interactive or autonomous; any phase can run alone.
---

# photo-triage-folder

Thin wrapper over the shared `photo-triage` core, for Claude Code on Matthew's Windows machine, **before** Amok EXIF Sorter.
Judgment rules are in `core/RULES.md` (read it first, every run). Sibling: `photo-triage-lightroom` (same core, photos already in Lightroom).

## Paths
`ONEDRIVE=~/OneDrive`; import root `{ONEDRIVE}/Pictures/Import/{camera}`; GPS tracks `{ONEDRIVE}/Pictures/Import/Loc`; feedback log
`{ONEDRIVE}/Documents/Claude/Projects/Photography/feedback-log.json`; repo clone `E:\Dev\GitHub\photo-triage` (core at `core/`, adapters at `adapters/folder`).
Runs go under `E:\Dev\GitHub\photo-triage\runs\` (git-ignored). Run commands from `core/` as `python -m phototriage ...`.

## Phases (select with `--phases` / `--skip`; unselected phases do nothing)
Core: `batch, brackets, rating, keywords, palette, geotag`. Folder housekeeping, in order: `preview` -> core phases -> `write` -> `rejects` -> `prefilter` -> `cleanup`.
Re-running one phase on an already-processed folder is fine (e.g. keywords only: ratings in XMP are left untouched; geotag only: `--phases geotag`).
Write semantics: rating overwrites, keywords merge, GPS overwrites (`write_xmp.py` and `geotag.py --force`).

## Run
```
python -m phototriage init --runs <repo>\runs --wrapper photo-triage-folder --mode <interactive|autonomous> --phases <list> --commit <sha>
```
1. **preview** (if rating/keywords/palette on): `python adapters\folder\photo_preview.py <import_folder>` -> `_preview/`.
2. **ingest**: `python -m phototriage ingest-folder --run RUN --folder <import_folder>` (EXIF time, exposure, has_raw; JPEG-only frames flagged as possible composites).
3. **plan**: `python -m phototriage plan --run RUN` (same scene batching + stack detection as the Lightroom wrapper).
4. **self-check**: `python -m phototriage feedback --log <feedback-log.json>`; apply the lessons.
5. **per batch** (`next --phase rating` until `batch: null`): Read the previews from `_preview/` for the batch's files only; rate and tag per RULES.md;
   write `frag_<n>.jsonl` (`id` = file name) and `python -m phototriage record --run RUN --file frag_<n>.jsonl --phases rating,keywords`.
   New vocabulary: `vocab-add` unless a synonym exists; report it.
6. **palette** (if on): `python -m phototriage palette --run RUN --previews <import_folder>\_preview` (script only, no vision).
7. **interactive**: `review` -> `review.html` -> user pastes `APPLY {...}` -> `apply-review --feedback-log ...`. **autonomous**: continue.
8. **write**: `python -m phototriage export-folder --run RUN --out <import_folder>\results.json`, then
   `python adapters\folder\write_xmp.py <import_folder>\results.json --log RUN\write-log.jsonl` (sidecar for ORF pairs, exiftool-embedded for JPEG-only; falls back to `embed_xmp_fallback.py`).
9. **geotag** (if on): `python adapters\geo\geotag.py <import_folder> --tracks <Loc> --camera-utc-offset -06:00 --force` dry run first; then `--apply`.
10. **rejects**: rating-1 pairs -> `_rejected/` (`adapters\folder\move_rejects.py`). **prefilter**: `adapters\folder\pre_amok_filter.py <import_folder>` (rating <= 2 -> `_low_score/`).
11. **cleanup**: delete `_preview/` (`adapters\folder\cleanup.py`).
12. `python -m phototriage report --run RUN`; write `ingest-report-YYYY-MM-DD-{camera}.md` to the Photography project folder from `summary.md` + `ratings.csv`.

**Before Amok (every time):** move `_rejected/` and `_low_score/` out of the import folder (or delete) *after* step 11 and *immediately before* opening Amok;
Amok recurses into them and would copy rejects into Library. Remind the user as the last line of the final message.

## Never
- Put rejects or low scorers back under the import root before Amok; remove existing keywords; exceed 10 content tags; skip the feedback self-check.
- Rate from anything but the previews you actually looked at.
