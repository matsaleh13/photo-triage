---
name: photo-geotag
description: Geotags photos by matching their capture time against GPS track logs (GPX from the phone loggers in Import/Loc). Use as optional ingest step 7b, or retroactively over images already in the Lightroom library. Dry run by default; --apply writes with backups.
---

# photo-geotag

Matches each photo's capture time to the phone's GPS tracks and writes the location into the image's metadata. One script, `geotag.py`, does both jobs (plus a selection mode used by the Lightroom plugin):

- **New images (ingest step 7b):** run on the import folder after XMP is written, before Amok.
- **Already-imported images:** run on a Library camera folder (`Library/OM-5`), then re-sync Lightroom (see "Lightroom sync").

**Dry run is the default.** Nothing is written unless `--apply` is passed.

## Quick reference

Run from a **Windows shell** (PowerShell, or Claude Code on Windows). exiftool lives on the Windows PATH and is not visible from a Cowork `device_bash` session (isolated Linux VM). Paths below use `$OD = X:\Users\matsa\OneDrive`; adjust to the machine.

```powershell
$P  = "$OD\Documents\Claude\Projects\Photography"
$GT = "$P\skills\photo-geotag\geotag.py"
$LOC = "$OD\Pictures\Import\Loc"

# 1. Dry run over one camera's library (no writes). Report: $P\geotag-dryrun-OM-5.csv
python $GT "$OD\Pictures\Library\OM-5" --tracks $LOC --out "$P\geotag-dryrun-OM-5.csv"

# 2. Small staged write (first 50 matches by capture time), or a date window
python $GT "$OD\Pictures\Library\OM-5" --tracks $LOC --apply --limit 50
python $GT "$OD\Pictures\Library\OM-5" --tracks $LOC --apply --date-from 2025-04-01 --date-to 2025-04-30

# 3. Full write: same command with --apply and no filter. Backups go to $P\geotag-backups\<timestamp>\

# 4. Undo a run
python $GT --restore "$P\geotag-backups\<timestamp>"

# New-import usage (ingest step 7b): point at the import folder instead of Library
python $GT "$OD\Pictures\Import\Olympus" --tracks $LOC --apply
```

A full run takes about 2 minutes for OM-5 (about 13 s loading tracks, about 100 s scanning ~9,000 files with exiftool). The Windows-MCP PowerShell tool times out at 60 s, so from a Claude session start it in the background and poll the log:

```powershell
Start-Process -WindowStyle Hidden -FilePath python -ArgumentList "-u","`"$GT`"","`"<root>`"","--tracks","`"$LOC`"","--out","`"$P\run.csv`"" -RedirectStandardOutput "$P\run.log" -RedirectStandardError "$P\run.err"
```

## Inputs: the tracks

- Source folder: `Pictures/Import/Loc` (the `Loc` import "camera" is the track drop folder, not a camera). Amok may later file tracks elsewhere; pass additional folders to `--tracks` if so.
- Read: top-level `*.gpx` files, plus GPX inside top-level `*.zip` files (including nested zips). So the Google Drive download from GPSLogger can be dropped in as-is, no extraction. Overlapping points are de-duplicated by timestamp.
- Loggers seen: Ultra GPS Logger (2022-09 to 2025-08-29, a fix about every 65 s) and GPSLogger by mendhak (2026-04-25 onward, near-continuous). Both are GPX 1.0 in UTC.
- Excluded: points tagged `<src>network</src>` (coarse cell/wifi fixes).
- Not read: `*.kml`/`*.kmz` (almost all are copies of a GPX; 4 days, `history-2023-05-19` to `05-22`, exist only as Google Timeline exports), subfolders of `Loc`, `poi.gpx` (waypoints).
- **Known hole:** no GPX tracks exist for 2025-08-30 to 2026-04-24. The Google Timeline export (next section) fills it.

## Google Timeline (fills holes in the GPX tracks)

Google Maps now keeps Timeline on the phone only. Export it with Settings > Location > Location services > Timeline > Export Timeline data (Android; iPhone: Maps > profile > Settings > Personal content > Location settings), which gives one JSON file. Current export: `Pictures/Import/Loc/Google maps/Timeline.json` (about 160 MB, 2013-10 to 2026-10, exported 2026-10-04).

- Use: `--timeline <path>` on the CLI. The plugin passes it automatically when the path in Geotag Settings ("Timeline.json (optional)") exists. Re-export from the phone and replace the file to refresh it (the parse is cached in a `.timeline` pickle next to the track cache and rebuilt when the file changes).
- What is read: the `timelinePath` breadcrumb points of every segment (about 540k points, roughly one per 1 to 3 min in the hole), and `visit` intervals (a stay at one place, with no breadcrumbs). Both Android (`"lat°, lng°"`) and iOS (`geo:lat,lng`) coordinate strings parse. Activities and `rawSignals` are not used.
- **The GPX logger always wins.** A breadcrumb point is used only if no logger point lies within `--timeline-window` s (default 900) of it. Visits then fill what is still empty, one point per 5 min at the visit location. Matching then uses the normal policy above.
- Output: the TSV and the CSV report have a `source` column (`logger`, `timeline`, `timeline_visit`); the plugin dialog and dry-run summary print how many photos rely on each.
- Fidelity, measured against the GPX logger where both exist: breadcrumbs 2024-06 to 2025-08 are very close (median 2 to 3 m, p90 about 10 to 20 m). From about 2026-04 on they are noticeably worse (median 12 to 40 m, p90 300 to 490 m), so photos from 2026-03/04 in the hole may be off by a few hundred metres. Visit locations (2024-06 to 2025-08): median 9 m, 98% within 100 m. Timestamps carry their own UTC offset and line up with the logger (a +/-1 h shift made the match much worse).
- Result on the hole (736 OM-5 photos from 2025-10, 2025-12, 2026-01, 2026-03, 2026-04): 688 tagged (367 breadcrumbs, 321 visits), 48 still untagged.
- Privacy: the Timeline file holds your whole movement history, including home and work (`userLocationProfile`). Treat it like the GPX tracks; the report never includes coordinates.

## Matching policy

For each image (one entry per file stem), take `DateTimeOriginal`, convert to UTC, and look up the track:

| Status | Rule |
|--------|------|
| `interp` | Bracketing track points are at most `--max-gap` (600 s) apart: linear interpolation |
| `stationary` | Gap is larger, but both bracketing points are within `--stationary-radius` (100 m) and the gap is at most `--stationary-max-gap` (10800 s): you were parked or indoors, interpolate |
| `snap` | Otherwise, use the nearest point if within `--snap` (120 s) |
| `gap` | Inside the track range but the hole is too large: not tagged |
| `no_coverage` | Outside every track: not tagged |
| `has_gps` | Image (or its sidecar) already has GPS: skipped unless `--force` |

Altitude is not written (phone GPS altitude is noisy).

## Camera clock and timezone (read this before travelling)

The geotagger needs the camera clock's **offset from UTC to be constant and known**, not to match local time.

- Policy: keep the OM-5 on **fixed Central Standard Time (UTC-06:00) all year and do not change it when travelling or at DST**. No offset override is needed: the OM-5 writes `OffsetTimeOriginal = -06:00` in every frame and that is used per photo.
- Do not set the camera to UTC: Amok names files and folders from `DateTimeOriginal`, so anything shot after about 7 PM Central would be filed under the next day.
- Conversion priority: `--camera-utc-offset` (forced onto every photo in the run; avoid it) > the photo's own offset (`OffsetTimeOriginal`, else the Nikon `TimeZone`, plus 1 h when `DaylightSavings` is on) > `--tz` (default America/Chicago, with DST).
- Every OM-5 frame has `OffsetTimeOriginal = -06:00`, even Mar to Nov, so the field cannot tell us whether the clock follows DST. **Verified 2026-10-04 (by eye on the camera):** the OM-5 is set to UTC-6 while Austin is on daylight time (UTC-5), so it is on fixed CST and `--camera-utc-offset -06:00` is correct. That proves today's setting only. Summer 2025 was then checked against the pins: 3 to 4 photos from a Corpus Christi stop in June 2025 where the user was only about 20 minutes landed on the right spot (an hour of clock error would have put them elsewhere), so the clock was on CST that summer too. Backyard shots cannot test the clock, since the pins would land at home either way. If the clock turns out to have followed DST, replace the single override with per-date-range offsets.
- 5 OM-5 frames have no offset at all; they fall back to `--tz` (Chicago, DST-aware), which is an hour off in summer if the camera sits on CST.
- **Nikon D5300 / D70 (found 2026-12-13):** Nikon bodies write `TimeZone` and `DaylightSavings` into the maker notes of every frame, and the tool uses them per photo. D5300 history from its own tags: `-06:00` with DST on from 2022-07 to 2023-07 (UTC-5; the flag stayed on through Dec 2022), `-06:00` with DST off in 2023-02/03 (UTC-6), a UK-zone trip 2022-10-11 to 10-20 (`+00:00`, DST on = UTC+1), and fixed UTC (`+00:00`, DST off) from 2023-08-29 to 2024-10-20. Its 13 untagged frames (2023-04 to 2024-08) fall back to Chicago time. The D70 (247 files) carries neither tag, so it also falls back to Chicago time. TG-6: writes `OffsetTimeOriginal` (`-06:00` on 2,200 frames, `+09:00` on 72 from a Japan trip, none on 753).
- **Do not force one offset on a mixed-camera run.** A forced `--camera-utc-offset` (or the plugin's old fixed offset) is applied to every photo, so on 2026-12-13 it mis-tagged 1,881 D5300 frames (a UTC camera) with `-06:00`, and a second run with `+00:00` then mis-tagged 182 OM-5 frames. Leave it unset; use it only when one camera's stored offsets are known to be wrong.
- Drift: camera clocks wander. Photograph the phone clock at the start of a trip and pass `--clock-offset SECONDS` (camera ahead of true time) if it has drifted.
- The run prints a per-month table of `OffsetTimeOriginal` values; a change in it means the camera setting changed.
- A sanity check, "days with implausible position jumps", counts days where consecutive tagged frames imply more than 70 m/s. It catches gross clock errors only, not a one-hour shift.

## What `--apply` writes

- Image has an ORF (JPG+ORF pair, or ORF only): GPS goes into the existing Lightroom sidecar `<stem>.xmp` (`exif:GPSLatitude`/`GPSLongitude`). Lightroom reads sidecars for raw files. If the sidecar does not exist the stem is skipped (`skip_no_sidecar`).
- JPEG-only image (for example in-camera focus-stack composites): GPS is embedded in the JPEG (EXIF GPS), because Lightroom ignores sidecars for JPEGs.
- Never touched: ORF files, JPEGs of a pair, digiKam-style sidecars (`file.JPG.xmp`, legacy, not part of the process).
- Existing sidecar content (develop settings and so on) is preserved: a test on a real sidecar kept all 357 other tags; exiftool only reformats the XML and changes the toolkit label.
- File modification times are preserved (`-P`). exiftool uses `-overwrite_original`; safety comes from the script's own backups, not `_original` files.
- Every file is copied to `--backup-dir` (default `<project>/geotag-backups/<timestamp>/`) with a `manifest.json` before writing. After writing, all targets are re-read and the coordinates verified; the run reports `verify: N of N re-read OK`.

## Running at import time (step 7b)

- Run it **after step 7 (Write XMP)** so ORF pairs already have their `<stem>.xmp`, and **before Amok**. Amok then carries the sidecars into the Library.
- Folders whose name starts with `_` (`_preview`, `_rejected`, `_low_score`) are **skipped** so throwaway and culled files are never geotagged; add `--include-underscore` to override. The run prints how many files were skipped.
- ORF pairs without a sidecar (for example rejects, if you run it before step 8) are reported as `skip_no_sidecar` and left alone.
- The day's tracks must already be in `Import/Loc` (or a zip in it). If they arrive later, run the script retroactively on the Library instead.
- Tested 2026-10-03 on a simulated import folder (2 pairs, 1 JPEG-only composite, plus `_preview`, `_rejected`, `_low_score` content): 3 stems written, all 6 files in `_` folders skipped and untouched, verify 3 of 3. It has not yet been run on a real import batch.

## Lightroom plugin (geotag the selected photos from inside Lightroom)

`lightroom-plugin/GeotagFromTracks.lrdevplugin` adds three items under **Library > Plug-in Extras** (and File > Plug-in Extras):

- **Geotag Selected Photos from GPS Tracks** runs on whatever is selected (a handful of photos, a collection, a whole folder).
- **Remove GPS from Selected Photos** clears the location in the catalog for the selected photos (asks for confirmation first). This is the way to reverse a run.
- **Geotag Settings...** sets the Python path, the path to `geotag.py`, the tracks folder, an optional forced UTC offset (leave empty: it applies to every photo in the run), an optional exiftool path, and whether to overwrite photos that already have GPS. Defaults match this machine; change them on another PC.

**Install:** Lightroom > File > Plug-in Manager > Add > choose the `GeotagFromTracks.lrdevplugin` folder. Open Geotag Settings once to confirm the paths.

**How it works:** the plugin writes the selected photos' file paths to a temp list and runs `geotag.py --files-from list --emit-tsv out --track-cache cache` (selection mode: matches capture times, writes a TSV, **never touches the image files**). It then sets GPS **in the Lightroom catalog** through the SDK, and adds every photo it tagged to a collection, **Geotag Runs > <date time>**. With "Automatically write changes into XMP" on, Lightroom writes the sidecars or embedded metadata itself, so there is **no Save/Read Metadata step and no clobber risk**. If auto-write is off, run Metadata > Save Metadata to Files afterward; that is safe here because the catalog now holds the GPS.

- First run parses all tracks (about 30 s); the parsed index is cached in the temp folder, so later runs take about a second plus the exiftool read.
- Time comes from the file's EXIF (camera clock + the photo's own offset), not from an edited catalog capture time.
- Photos that already have GPS in the catalog are skipped unless "overwrite" is ticked; videos are skipped.
- Pairs: the photo's master file is the ORF, so the time is read from the ORF.
- To fix up photos the script already wrote to files with `--apply` but the catalog does not know about yet: just select them and run the plugin. The catalog gets the same coordinates, and Read Metadata from Files is not needed.
- Debugging: the last run leaves `%TEMP%\geotag-files.txt` (what was sent), `geotag-out.tsv` (per-photo status and coordinates) and `geotag-run.log` (script output) in the Windows temp folder. If a run fails, the dialog shows the tail of that log. (The plugin also calls `LrLogger`, but no `GeotagFromTracks.log` appeared under `Documents\LrClassicLogs` in testing, so don't rely on it.)
- The menu items appear under **both** Library > Plug-in Extras (Library module only) and File > Plug-in Extras (any module). After editing the plugin files, use Plug-in Manager > Reload Plug-in.
- **Reversing a run:** do **not** rely on Edit > Undo. Lightroom's undo is one linear stack that includes selection changes, so the geotag step gets buried almost immediately. Open the run's collection (Geotag Runs > <date time>), select all, and use Remove GPS from Selected Photos. With auto-write XMP off, follow with Metadata > Save Metadata to Files if the files were already written. (Script runs with `--apply` are reversed with `--restore`, see above.)
- **Status:** works in Lightroom Classic 13. Tested 2026-10-04 on single photos, on a non-contiguous 8-photo selection (7 geotagged, 1 already had GPS), and on the whole `OM-5/2026/07` folder (122 photos: 104 geotagged, 9 no usable track, 9 already had GPS). Remove GPS from Selected Photos (added 2026-10-04) was tested and works (clearing GPS via `setRawMetadata('gps', nil)` is accepted on this build). The per-run `Geotag Runs` collections are created as designed (confirmed 2026-10-04). A Folders-panel count that disagrees with the grid (it showed 335 for 122 photos) is a stale catalog count, not extra photos; Synchronize Folder reported nothing missing.

## Lightroom sync (required for already-imported images, when using the script's --apply)

Lightroom's catalog does not watch files. Changed metadata is only picked up by an explicit read, and **Read Metadata from Files overwrites the catalog's values with the file's values**, so catalog-only edits (ratings, keywords made after import with auto-write to XMP off) would be lost.

1. In Lightroom, select the folders and run **Metadata > Save Metadata to Files**.
2. Run the geotag script (dry run first, then a small `--limit` batch, then everything).
3. In Lightroom, select the same folders and run **Metadata > Read Metadata from Files**. Check the Map module.

New images that are not in the catalog yet need no sync: Amok moves the sidecars and Lightroom reads them on import.

## Privacy

About a third of matched OM-5 photos sit within about 200 m of the house (the loggers record all night), so home photos get precise home coordinates. Every Lightroom export preset used for sharing must have **Metadata > Remove Location Info** ticked. The script's reports and the per-image CSV contain no coordinates.

## Reading the report

The summary prints track stats, stem kinds (`pair`, `jpg_only`, `orf_only`), the offset table, a per-month table (`interp`, `stat`, `snap`, `gap`, `no_cov`, `has_gps`, `no_time`), home-proximity share, flagged days and planned writes. The CSV has one row per stem: `dir, stem, kind, camera_local_time, status, bracket_gap_s, nearest_pt_s, xmp_plain, xmp_dotted, action, source`. `bracket_gap_s` is the size of the hole around the photo; very large values mean the logger was not running.

Timeline validation (2026-10-04, `OM-5/2025/10`, 205 photos from a week at one condo in Corpus Christi): all 205 tagged from Timeline **visit** locations (0 breadcrumbs, 0 gaps), onto two pins about 1 km apart; the Map module put them on the correct condo complex but the wrong unit, which matches the measured visit accuracy (median 9 m). A stay-only trip is the case where visit-only tagging is accurate; on days with movement inside a long visit all shots would share one pin.

OM-5 library geotagged 2026-10-04 with the plugin, in two runs (all counts match the files on disk; Lightroom's Folders-panel counts were inflated by deleted images and are not reliable): `2025` 1,583 photos = 1,357 tagged (1,204 logger, 16 Timeline breadcrumbs, 137 Timeline visits) + 18 no usable track + 2 no capture time + 206 already tagged; `2026` 992 photos = 727 tagged (166 logger, 379 breadcrumbs, 182 visits) + 85 no usable track + 180 already tagged. Spot checks: May 2025 backyard shots cluster at home; June 2025 Corpus Christi checks out; Mar to Apr 2026 neighbourhood-walk shots are only verified to within about half a mile (Timeline breadcrumbs are weaker from 2026-04, see above).

Other cameras: mixed-camera runs are safe now because each photo uses its own offset (see the clock section); leave the plugin's forced offset empty. Run in chunks (a year or a few months) and glance at the Map module after each. Verify a Nikon result against a place you remember before trusting a whole year.

Baseline, OM-5 dry run 2026-10-03: 2,575 stems; 1,494 interpolated, 150 stationary, 4 snapped (1,648 taggable, 64%); 926 untagged (763 in the 2025-08-30 to 2026-04-24 hole, the rest short logger-off periods in Mar, May and Jun 2025 and May and Jul 2026); 0 already tagged; 56 JPEG-only stems; 685 digiKam-style sidecars ignored.

## Other cameras

`Library/` camera folders use model names (`OM-5`, `NIKON D5300`, `NIKON D70`, `TG-6`), not the import-side `Olympus`/`Nikon`. The D5300 and TG-6 have built-in GPS and likely already carry positions (the legacy digiKam database lists about 5,400 such images; not verified against the files), so a run there should mostly report `has_gps`. Each photo's own offset tag is used (see the clock section). Tracks only start in 2022-09, so older frames show `no_coverage`. Do not run on `phone`, `scanner` or `Loc`.

## Known limitations / ideas

- Not yet wired into the `photo-ingest` orchestrator as an automatic step; call it manually at step 7b. Not yet run on a real import batch (see above).
- No KML/KMZ reader (the 4 days `history-2023-05-19` to `05-22` are KML-only, but the Timeline.json export now covers 2013 onward, so use that instead if you need them).
- Timeline `activity` segments and `rawSignals` are ignored; Timeline breadcrumbs can be sparse (gaps over 600 s are not interpolated). A larger `--max-gap` would recover more of the remaining hole photos at the cost of accuracy.
- No pure-Python writer: `--apply` needs exiftool (Windows only). The dry run also needs exiftool for reading.
- No reverse geocoding (city/state fields) and no location keywords; Lightroom's own address lookup can do this once GPS exists.
- A forced `--camera-utc-offset` covers the whole run; per-date-range offsets are not implemented (not needed for the Nikon: its tags change with the setting).
