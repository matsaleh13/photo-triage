---
name: photo-triage-lightroom
description: Rate (1-5), keyword, palette-tag and geotag photos already in Lightroom Classic via the lightroom MCP, using the shared photo-triage core rules. Interactive (review table + Apply) or autonomous (no approval). Any phase can run alone. Sibling of photo-triage-folder.
---

# photo-triage-lightroom

Thin wrapper over the shared `photo-triage` core. **All judgment rules live in `core/RULES.md`: read it
at the start of every run** (rubric, strict rating-1, merit-only, brackets, tag cap 10, overwrite/merge,
feedback self-check). This file only says how to get photos from Lightroom and write results back.
Sibling: `photo-triage-folder` (pre-Lightroom import folders). Same core, same decisions format.

## Inputs to settle (ask only what is missing; never ask in autonomous mode, pick the sensible default and say so)
- **Mode**: interactive (default) or autonomous ("auto", "just do it", "no review").
- **Phases**: default `batch,brackets,rating,keywords,palette`. `geotag` only when asked or tracks are given.
  Examples: "keywords only" -> `--phases batch,keywords,palette`; "geotag the ones I rated" -> `--phases geotag`;
  "redo ratings" -> `--phases batch,brackets,rating`.
- **Selection**: the photos currently selected in Lightroom (`get_selected_photos`).

## Setup (once per session)
1. Get the core: repo `matsaleh13/photo-triage` (attach with `add_repo` if not present, clone to `/home/claude/photo-triage`).
   Run all commands from `/home/claude/photo-triage/core` as `python3 -m phototriage ...`. Note `git rev-parse --short HEAD` for `--commit`.
2. `RUNS=/home/claude/triage-runs`. If resuming, stage the run folder back from `Photography/triage-runs/<run>` and continue at `status`.
3. Load the lightroom tools (ToolSearch) you will need: get_selected_photos, get_photo_previews, get_photo_metadata, set_rating_and_flag, set_keywords, list_keywords, set_gps, undo_last_step.

## Run
```
python3 -m phototriage init --runs $RUNS --wrapper photo-triage-lightroom --mode <interactive|autonomous> --phases <list> --commit <sha>
```
Prints the run folder (`RUN`). Everything below logs into it automatically.

**1. Read the selection (mechanical).** `get_selected_photos` with include_path, `offset` 0,100,200... while `has_more`; save each raw
result to `$RUN/raw/sel_N.json` (never paste into chat). Then `get_photo_metadata` for every id (100 per call), save to `$RUN/raw/meta_N.json`.
Then `python3 -m phototriage ingest-lr --run $RUN --selection $RUN/raw/sel_*.json --metadata $RUN/raw/meta_*.json`.
Existing ratings, keywords and GPS are recorded for undo. Photos that already have values are NOT skipped (overwrite/merge rules).

**2. Plan (mechanical).** `python3 -m phototriage plan --run $RUN` -> batches (scene batching, same as folder wrapper) + candidate stacks.
Tell the user in one line: total photos, batches, stacks found, phases, mode. Autonomous: then start without waiting.

**3. Self-check.** `python3 -m phototriage feedback --log <feedback-log.json>` (the user's log lives in the Photography project folder; stage it).
Apply the lessons to every batch.

**4. Per batch** (`python3 -m phototriage next --run $RUN --phase rating` gives the next undecided batch; repeat until `batch: null`):
- `get_photo_previews` size 512, <= 10 ids per call, in parallel. **Check that every id came back as an image**; re-fetch dropped ids. Never rate an unseen photo.
  Save previews so ids map to files (`$RUN/prev/<id>.jpg`) when the palette phase is on.
- Rate (and tag, if `keywords` is on) each photo per RULES.md; confirm stacks from `stacks.json` visually; one-sentence reason each.
- Write decisions as JSONL to `$RUN/frag_<batch>.jsonl`, one line per photo: `{"id":..,"name":..,"batch":n,"rating":3,"tags":[..],"reason":".."}`.
  `python3 -m phototriage record --run $RUN --file $RUN/frag_<n>.jsonl --phases rating,keywords`
  (validates, forces identical rating/tags across stacks, prints new vocabulary tags and errors; fix errors and re-record).
- New tags printed under `new_tags`: add them with `vocab-add` unless a synonym exists; report them to the user.
- Palette (if on): `python3 -m phototriage palette --run $RUN --previews $RUN/prev`.

**5. Write.**
- *Interactive*: after all batches (or per batch for big selections) `python3 -m phototriage review --run $RUN [--batch n]`, deliver the HTML with
  SendUserFile (display render). User pastes `APPLY {...}`; save it to `$RUN/apply.txt`, then
  `python3 -m phototriage apply-review --run $RUN --text $RUN/apply.txt --feedback-log <feedback-log.json>`; only then write.
- *Autonomous*: write each batch right after recording it.
- Rating: `python3 -m phototriage payload --run $RUN --phase rating --batch n` -> one `set_rating_and_flag` call per element (rating only, no flags).
- Keywords: first `list_keywords` (paths_only) -> `$RUN/vocab_paths.json` mapping lowercase tag -> existing path, then
  `payload --phase keywords --batch n --vocab-paths $RUN/vocab_paths.json` -> one `set_keywords` call per element (`add_keywords` only; never remove).
- Geotag (on the user's machine, see below) -> `payload --phase geotag` -> one `set_gps` call per element.
- After EVERY write call: save the response to `$RUN/raw/w_*.json` and run
  `python3 -m phototriage verify --run $RUN --phase <p> --batch n --sent '<id list>' --response <file>`; exit 3 means missing/short: retry once, then stop and report the batch and ids.
- Checkpoint: copy `$RUN` to `Photography/triage-runs/` with device_commit_files after each batch (small files) so a lost session can resume.

**6. Geotag phase (runs on the user's own machine, not the sandbox).** `device_request_folder_access` for the repo clone and `Pictures\Import\Loc`;
`device_bash`: `python3 -m phototriage geo --run <RUN> --tracks <Loc> --utc-offset -06:00` (offset or `--tz` per camera clock; ask once if unknown).
Existing GPS is overwritten. Needs `photos.json` with capture times in the run folder on the device.

**7. Finish.** `python3 -m phototriage report --run $RUN`; SendUserFile `ratings.csv` (and summary). One short final message: totals, counts per star,
tags added, new vocabulary, geotag counts, any failed ids, run id. Undo path: `previous-state.json` has the original rating/keywords/GPS per photo;
`undo_last_step` only for the last write.

## Never
- Narrate steps or paste id lists in chat; the run folder is the record.
- Rate unseen photos, drop a stack member out of its stack's rating, exceed 10 content tags, remove existing keywords, write flags.
- Touch the `lightroom-mcp` repo.
