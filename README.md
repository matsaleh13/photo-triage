# photo-triage

One core of rules and scripts, two thin Claude skills:

| Skill | Where it works | Reads | Writes |
|---|---|---|---|
| `photo-triage-folder` | pre-Lightroom import folders (Claude Code, Windows) | JPG/ORF files + EXIF | XMP sidecars / embedded metadata, `_rejected/`, `_low_score/` |
| `photo-triage-lightroom` | photos already in Lightroom Classic (lightroom MCP) | catalog selection, previews, metadata | rating, keywords, GPS via the MCP |

Both follow `core/RULES.md` and produce the same per-run audit folder (`runs/<id>/`), so behaviour is identical and troubleshootable.

```
core/        RULES.md (source of truth), phototriage/ (python), lr-keywords.txt, schemas/
adapters/    folder/ (write_xmp, move_rejects, pre_amok_filter, preview, cleanup), geo/ (geotag.py)
skills/      photo-triage-folder, photo-triage-lightroom  (SKILL.md wrappers only)
tests/       pytest, real Lightroom metadata fixtures
docs/        archive notes, design
```

Use: `cd core && python -m phototriage --help`. Tests: `python -m pytest -q`.
Needs Python 3.9+, Pillow (previews, palette); exiftool on PATH only for JPEG-only embedding and folder geotag.

Runs, `feedback-log.json` and `*.pkl` caches are git-ignored. This repo replaces the old `photo-ingest` repo.
