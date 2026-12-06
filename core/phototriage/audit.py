"""Run folders + audit log. Every run is reproducible and undoable.

runs/<run_id>/
  run.json              run id, core version, wrapper, mode, phases, params, source
  events.jsonl          append-only event log (one JSON object per line)
  photos.json           normalized input photos (ids, names, times, exposure, existing state)
  batches.json          batch plan
  stacks.json           detected stacks
  decisions.jsonl       one line per photo (latest wins; see decisions.py)
  previous-state.json   prior rating/keywords/gps per photo touched, for undo
  summary.md, ratings.csv
"""
import json, os, time, uuid
from datetime import datetime, timezone
from pathlib import Path
from . import VERSION


def now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class Run:
    def __init__(self, path):
        self.path = Path(path)

    # -- lifecycle -------------------------------------------------------
    @classmethod
    def create(cls, root, wrapper, mode, phases, params=None, source=None, core_commit=None):
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + wrapper + "-" + mode
        p = Path(root) / run_id
        p.mkdir(parents=True, exist_ok=False)
        r = cls(p)
        r.write_json("run.json", {
            "run_id": run_id, "core_version": VERSION, "core_commit": core_commit,
            "wrapper": wrapper, "mode": mode, "phases": phases, "params": params or {},
            "source": source or {}, "started": now(), "pid": os.getpid()})
        r.event("run_start", phases=phases, mode=mode, wrapper=wrapper)
        return r

    @classmethod
    def latest(cls, root, wrapper=None):
        cands = sorted([d for d in Path(root).iterdir() if d.is_dir() and (d / "run.json").exists()])
        if wrapper:
            cands = [d for d in cands if wrapper in d.name]
        return cls(cands[-1]) if cands else None

    # -- io --------------------------------------------------------------
    def write_json(self, name, obj):
        tmp = self.path / (name + ".tmp")
        tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path / name)

    def read_json(self, name, default=None):
        f = self.path / name
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else default

    def event(self, type_, **data):
        rec = {"ts": now(), "type": type_, **data}
        with open(self.path / "events.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec

    def events(self, type_=None):
        f = self.path / "events.jsonl"
        if not f.exists():
            return []
        out = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
        return [e for e in out if type_ is None or e["type"] == type_]

    # -- undo manifest ---------------------------------------------------
    def save_previous(self, items):
        """items: {id: {rating, keywords, gps}}; first write per id wins (true original state)."""
        prev = self.read_json("previous-state.json", {})
        for k, v in items.items():
            prev.setdefault(str(k), v)
        self.write_json("previous-state.json", prev)

    def phase_status(self):
        """phase -> {batches_done, items_written} derived from events (resume support)."""
        st = {}
        for e in self.events("write"):
            s = st.setdefault(e["phase"], {"calls": 0, "updated": 0, "missing": 0})
            s["calls"] += 1; s["updated"] += e.get("updated", 0); s["missing"] += len(e.get("missing", []))
        return st
