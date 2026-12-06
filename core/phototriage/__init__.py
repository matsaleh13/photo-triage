"""phototriage: shared core for photo-triage-folder and photo-triage-lightroom."""
VERSION = "1.0.0"
PHASES = ["batch", "brackets", "rating", "keywords", "palette", "geotag"]
# Folder-only housekeeping phases (handled by adapters/folder, not the shared core):
FOLDER_PHASES = ["preview", "write", "rejects", "prefilter", "cleanup"]
