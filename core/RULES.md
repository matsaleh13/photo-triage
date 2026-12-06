# photo-triage: core rules (single source of truth)

Both wrappers (`photo-triage-folder`, `photo-triage-lightroom`) apply exactly these rules.
Change a rule here and both change. Wrappers must not restate or override rules; they only
say how to read photos in and write results out. Core version: see `phototriage/__init__.py`.

## 1. Phases

Every run selects a subset of phases (`init --phases a,b` or `--skip a,b`). A phase that is
not selected is never executed and never writes anything, so any phase can be re-run alone
on photos processed earlier (e.g. keywords only, geotag only).

| Phase | What | Judgment? | Writes |
|---|---|---|---|
| `batch` | scene batching (section 4) | no (script) | nothing |
| `brackets` | bracket/stack detection (section 5) | no (script) + vision confirm | nothing |
| `rating` | 1-5 per photo (section 2, 3) | yes | rating |
| `keywords` | content tags (section 6) | yes | keywords |
| `palette` | `palette-*` tags from previews | no (script) | keywords |
| `geotag` | GPS from track logs | no (script) | GPS |

Folder-only housekeeping phases (not core): `preview`, `write`, `rejects`, `prefilter`, `cleanup`.

Re-running a single phase on already-processed photos: `rating` needs previews; `keywords`
needs previews; `palette` needs previews; `geotag` needs only capture time. A phase run alone
reads existing decisions for context (stacks, ratings) but never recomputes other phases.

## 2. Rating rubric

| Stars | Meaning |
|---|---|
| 5 | Would definitely frame and share, possibly enter in a competition |
| 4 | Happy to frame or share as is |
| 3 | Enough redeeming qualities that light editing or cropping could make it a 4 |
| 2 | Cannot be improved by editing: no interest, bad composition, blown highlights, missed focus on the main subject, DOF too narrow |
| 1 | Junk (section 3) |

Ask of every frame: *could light editing or a crop make this a 4?* Yes = 3. Flaw baked in = 2.
Score the photo as shot, not its post-editing potential beyond that question.

**Merit only.** Rate every photo strictly on its own merit. Never promote the best frame of a
series and demote the rest; never score down for being a duplicate. Equal quality = equal score.
The only grouping exception is brackets/stacks (section 5).

**Calibration.** Distribution is judged across the FULL set, never forced per batch: 2 is
the most common, long tail through 3/4/5, short tail at 1. 4 is rare, 5 rarer. A batch full
of 4-5s is suspicious; a batch of mostly 2s is normal. Do not inflate to be encouraging. Do
not drift upward in later batches of a run. Judge the JPEG/preview as shot.

**Shot-type weighting.** Wildlife: sharpness + decisive moment. Landscape: light + composition.
Street: moment + authenticity (technical imperfection acceptable). Macro: subject sharpness.
Architecture: composition + light.

## 3. Rating 1 (junk) criteria: strict

Rate 1 only when clearly one of:
- blank/fully obscured (solid white, black or single colour; lens cap; camera in bag)
- grossly over/under-exposed: featureless, no recoverable detail
- unrecognizable subject: smears with no discernible content (blur alone is not enough)
- grossly out of focus: entire frame, no subject resolvable (motion blur, soft background, silhouettes => 2+)

**When in doubt, 2.** In the folder wrapper a 1 moves files to `_rejected/`; in the Lightroom
wrapper it is only a rating (never a flag, never a delete).

## 4. Scene batching (mechanical: `phototriage plan`)

Vision judgment degrades over many unrelated images and comparisons only make sense within a
scene, so every run (both wrappers, any selection size) is split with the same algorithm:
- a pause of >= 60 s (`--gap`) starts a new scene
- scenes over 30 images (`--max-batch`) are split at the loosest internal gap, never through a burst
- scenes under 5 images (`--min-batch`) merge into a neighbour
- capture time is EXIF DateTimeOriginal (folder) / Lightroom dateTimeOriginal (LR); folder falls back to mtime

Each batch is one vision pass (<= ~30 previews, fetched <= 10 per call so none are silently
dropped; every id must come back as an image before it is rated). Duplicate catalog records
(same filename + capture time, different ids) are rated once and mirrored (`duplicates.json`).

## 5. Brackets and stacks (mechanical detection, vision confirms)

Detection is by capture time + exposure metadata (`phototriage plan` -> `stacks.json`).
Handheld runs with 0 EV and varying focal length are not brackets.
- **Exposure / WB bracket**: 2-5 frames within ~5 s, stepped exposure bias, same aperture + focal length.
- **Focus stack**: 5-300 frames in a rapid burst (sub-2 s intervals), same settings. Metadata cannot prove
  focus varies, so these are candidates the vision pass confirms. A frame with no RAW pair that follows the
  burst is the in-camera composite (folder wrapper; the LR wrapper cannot see this, treat all as components).
- **Rating**: every frame of a stack gets the SAME rating, judged in aggregate as the finished merge.
  Never dock a slice for missed focus/thin DOF; never dock an exposure/WB bracket member for exposure/WB.
  If a composite exists it is rated as a normal image (focus included) and the components follow it.
  If the series would be 1-2 ignoring the de-prioritized factor, all frames are 1-2.
- **Tags**: identical across the stack. `record` enforces both (stack propagation) and logs every change.
- Stack fields on each decision: `stack_id = "stack_<last_frame_stem>"`, `stack_role = component|composite|null`.

## 6. Keywords

- Vocabulary: `core/lr-keywords.txt` (tab-indented, both levels valid). Subject missing from it:
  add it and use it, unless a synonym/plural/parent already exists (then use that). Report every added tag.
- **Max 10 content tags per photo, hard limit.** `palette-*` tags are outside the cap.
- Required: most specific subject(s) + their parent (`owl`+`bird`, `barn`+`building`); exactly one photography-type tag.
- Optional, at most one each: subject colour (single clear dominant subject only), notable light time
  (`sunrise|sunset|night|morning|evening`), action (street only), concept/mood (only if unmistakable).
- Never: invisible subjects, orientation, counts, background weather, guessed names. Fewer is better; when in doubt omit.
- People only when the compositional subject; named only when recognized.
- Palette: up to 3 `palette-<name>` tags per photo from the preview (`phototriage palette`), no vision needed.
- Lightroom: tags are written as keyword paths reused from `list_keywords` (no duplicate top-level keywords).

## 7. Writes: overwrite vs merge (decided 2026-12-06)

| Data | Existing value | Behaviour |
|---|---|---|
| Rating | any | **Overwrite** |
| Keywords | any | **Merge** (union; never remove; skip ones already present) |
| GPS | any | **Overwrite** |

Rating the photos is always the rating phase's decision, so there is no "already rated, skip" rule.
Every write first saves the prior rating/keywords/GPS to `previous-state.json` (first save wins) so a run can be undone.

## 8. Feedback loop (mandatory before presenting or writing ratings)

`phototriage feedback --log feedback-log.json` prints my net bias and past corrections touching
beach / silhouette / sunset / backlit / reflection / bird shots. Read it before rating each run and
recalibrate: attractive background light is not subject merit (recorded over-crediting 2026-05-15, 2026-07-07).
Interactive overrides go back into the log automatically (`apply-review --feedback-log`); never overwrite entries.

## 9. Modes

- **Interactive**: review in checkpoints, not once at the end (decided 2026-12-06). Send a checkpoint
  `review.html` roughly every 100 rated frames (or at the end of the batch that crosses 100), and a final one for
  the remainder; do not rate more than ~100 frames without the user seeing results. Each checkpoint is a NEW page with only
  frames not yet reviewed: build it with `phototriage review --run RUN --previews <preview dir> --new`
  (`apply-review` records what each APPLY covered), and say plainly that it is a new page: file names (never ids), an embedded preview thumbnail
  in every row (so the user never has to look the file up; the `--previews` flag is required, never omit it),
  one dropdown per photo preselected with my rating, editable tag box, Apply at top and bottom, live per-star
  tiles, "N changed" counter. Deliver it with `display: render`. Nothing is written until the user pastes the
  APPLY text (`apply-review`), which logs overrides and feeds the feedback log. Rate the next checkpoint's
  frames while waiting; apply overrides before the write phase.
- **Autonomous**: no approval. Plan the whole selection first, tell the user the plan in one line, then per
  batch: view previews -> record decisions -> payload -> write -> verify -> checkpoint. State lives in the run
  folder, so a compaction or crash resumes with `status` + `next`. Retry a failed write once; if it still fails,
  stop and report the batch and ids. Finish with one short summary.

## 10. Audit trail

Every run has a folder under `runs/` (see `phototriage/audit.py`): `run.json` (core version, wrapper, mode,
phases, params), `events.jsonl` (every step, write call, response, error), `photos.json`, `batches.json`,
`stacks.json`, `decisions.jsonl` (per-photo rating/tags/palette/geo/stack/reason), `previous-state.json`,
`summary.md`, `ratings.csv`. Wrappers must log, not narrate: the record is in the files, not the chat.

## 11. Token discipline

Claude does only what needs eyes: looking at previews, rating, choosing subject tags, confirming brackets.
Everything else is a script call or a Lightroom API call. Never read large JSON dumps into context: save tool
output to a file and let the CLI parse it. Never paste photo lists into chat.
