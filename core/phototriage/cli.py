#!/usr/bin/env python3
"""phototriage CLI. Usage: python -m phototriage <command> [...]   (run from core/)

Commands (all operate on a run folder; see audit.py):
  init        create a run                      ingest-lr   normalize Lightroom tool dumps
  ingest-folder  normalize an import folder     export-folder  decisions -> write_xmp results.json
  plan        batches + stacks                  next        next batch needing a phase
  check       validate decisions                record      append decisions (validates, stack-propagates)
  palette     palette tags from preview images  geo         match GPS tracks
  payload     build Lightroom write calls       verify      log a write response
  review      interactive review HTML           apply-review ingest the user's APPLY string
  report      summary + csv + histogram         status      resume info
  feedback    feedback-log self-check           vocab-add   add new tags to lr-keywords.txt
"""
import argparse, json, re, sys
from pathlib import Path
from . import VERSION, PHASES, audit, batching, brackets, decisions as D, vocab, lr, report, feedback, folder

CORE = Path(__file__).resolve().parents[1]
VOCAB = CORE / "lr-keywords.txt"


def _run(a):
    r = audit.Run(a.run)
    if not (r.path / "run.json").exists():
        sys.exit(f"not a run folder: {a.run}")
    return r


def _photos(r):
    return r.read_json("photos.json", [])


def _in_scope(r, phase):
    return phase in r.read_json("run.json")["phases"]


def cmd_init(a):
    phases = [p.strip() for p in a.phases.split(",")] if a.phases else PHASES
    if a.skip:
        phases = [p for p in phases if p not in a.skip.split(",")]
    bad = [p for p in phases if p not in PHASES]
    if bad:
        sys.exit(f"unknown phases {bad}; valid: {PHASES}")
    params = dict(kv.split("=", 1) for kv in (a.param or []))
    r = audit.Run.create(a.runs, a.wrapper, a.mode, phases, params, core_commit=a.commit)
    print(r.path)


def cmd_ingest_lr(a):
    photos = lr.normalize(a.selection, a.metadata or [])
    for p in photos:
        p["has_raw"] = None
    dups = lr.dedupe_catalog_records(photos)
    r = _run(a)
    r.write_json("photos.json", photos)
    r.write_json("duplicates.json", dups)
    r.event("ingest", photos=len(photos), duplicates=len(dups),
            no_time=sum(1 for p in photos if not p["time"]),
            no_exposure=sum(1 for p in photos if p.get("exposure_bias") is None))
    print(json.dumps({"photos": len(photos), "duplicates": len(dups),
                      "already_rated": sum(1 for p in photos if p.get("existing_rating"))}))


def cmd_ingest_folder(a):
    photos = folder.normalize_folder(a.folder, a.files)
    r = _run(a)
    r.write_json("photos.json", photos)
    r.write_json("duplicates.json", [])
    r.event("ingest", folder=a.folder, photos=len(photos),
            mtime_fallback=sum(1 for p in photos if p["time_source"] == "mtime"),
            no_raw=sum(1 for p in photos if not p["has_raw"]))
    print(json.dumps({"photos": len(photos), "no_raw_pair": sum(1 for p in photos if not p["has_raw"])}))


def cmd_export_folder(a):
    r = _run(a)
    n = folder.export_results(D.load(r.path / "decisions.jsonl"), _photos(r), a.out)
    r.event("export_folder", out=a.out, entries=n)
    print(json.dumps({"entries": n, "out": a.out}))


def cmd_plan(a):
    r = _run(a)
    photos = [p for p in _photos(r) if p["id"] not in {d["id"] for d in r.read_json("duplicates.json", [])}]
    plan = batching.plan_batches(photos, a.gap, a.max_batch, a.min_batch, a.target)
    stacks = brackets.detect(photos)
    r.write_json("batches.json", plan); r.write_json("stacks.json", stacks)
    r.event("plan", batches=len(plan), stacks=len(stacks), gap=a.gap, max=a.max_batch, min=a.min_batch, target=a.target)
    print(json.dumps({"batches": [{"batch": b["batch"], "n": len(b["ids"])} for b in plan],
                      "stacks": [{"id": s["stack_id"], "kind": s["kind"], "n": len(s["members"])} for s in stacks]}))


def cmd_next(a):
    r = _run(a)
    decs = D.load(r.path / "decisions.jsonl")
    field = {"rating": "rating", "keywords": "tags", "palette": "palette", "geotag": "geo"}[a.phase]
    for b in r.read_json("batches.json", []):
        if any(field not in decs.get(str(i), {}) for i in b["ids"]):
            print(json.dumps({"batch": b["batch"], "ids": b["ids"], "names": b["names"]}))
            return
    print(json.dumps({"batch": None}))


def cmd_record(a):
    r = _run(a)
    recs = [json.loads(l) for l in Path(a.file).read_text(encoding="utf-8").splitlines() if l.strip()]
    D.append(r.path / "decisions.jsonl", recs)
    decs = D.load(r.path / "decisions.jsonl")
    ch = D.propagate_stacks(decs, r.read_json("stacks.json", []))
    if ch:
        D.append(r.path / "decisions.jsonl", [decs[c["id"]] for c in ch])
    parents, allt = vocab.load(VOCAB)
    ids = {str(x["id"]) for x in recs}
    errs, warns, new = D.validate({k: v for k, v in decs.items() if k in ids}, allt, parents, a.phases.split(","))
    r.event("record", n=len(recs), stack_changes=len(ch), errors=errs, warnings=warns[:50], new_tags=new)
    print(json.dumps({"recorded": len(recs), "stack_propagated": len(ch), "errors": errs,
                      "warnings": len(warns), "new_tags": new}))
    if errs:
        sys.exit(2)


def cmd_check(a):
    r = _run(a)
    decs = D.load(r.path / "decisions.jsonl")
    parents, allt = vocab.load(VOCAB)
    errs, warns, new = D.validate(decs, allt, parents, a.phases.split(","))
    print(json.dumps({"errors": errs, "warnings": warns[:30], "new_tags": new,
                      "histogram": report.histogram(decs)}, indent=1))


def cmd_palette(a):
    from .palette import extract_palette
    r = _run(a)
    recs, miss = [], []
    for p in _photos(r):
        f = next((c for c in (Path(a.previews) / f"{p['id']}.jpg", Path(a.previews) / str(p["id"]),
                              Path(a.previews) / p["name"]) if c.exists()), None)
        if f is None:
            miss.append(p["id"]); continue
        recs.append({"id": p["id"], "name": p["name"], "palette": extract_palette(f)})
    D.append(r.path / "decisions.jsonl", recs)
    r.event("palette", n=len(recs), missing=miss)
    print(json.dumps({"done": len(recs), "missing_previews": len(miss)}))


def cmd_geo(a):
    from . import geo
    r = _run(a)
    photos = _photos(r)
    found, counts, st = geo.match_photos(photos, a.tracks, a.utc_offset, a.tz, a.clock_offset,
                                         cache=a.cache, overwrite=True)
    D.append(r.path / "decisions.jsonl", [{"id": int(k), **v} for k, v in found.items()])
    r.event("geo", counts=counts, tracks={k: v for k, v in st.items()})
    print(json.dumps({"matched": len(found), "counts": counts}))


def cmd_payload(a):
    r = _run(a)
    decs = D.load(r.path / "decisions.jsonl")
    photos = {str(p["id"]): p for p in _photos(r)}
    batch_ids = None
    if a.batch:
        b = next(b for b in r.read_json("batches.json") if b["batch"] == a.batch)
        batch_ids = {str(i) for i in b["ids"]}
    sel = {k: v for k, v in decs.items() if batch_ids is None or k in batch_ids}
    mirrors = {str(d["id"]): str(d["mirror_of"]) for d in r.read_json("duplicates.json", [])}
    for dup, orig in mirrors.items():                      # duplicate catalog records mirror the original
        if (batch_ids is None or orig in batch_ids) and orig in decs:
            sel[dup] = dict(decs[orig])
    r.save_previous({k: {"rating": photos[k].get("existing_rating", 0),
                         "keywords": photos[k].get("existing_keywords", []),
                         "gps": photos[k].get("existing_gps")} for k in sel if k in photos})
    if a.phase == "rating":
        calls = lr.rating_calls(sel)
    elif a.phase == "keywords":
        ex = {k: photos[k].get("existing_keywords", []) for k in sel if k in photos}
        vp = json.loads(Path(a.vocab_paths).read_text()) if a.vocab_paths else None
        calls = lr.keyword_calls(sel, ex, include_palette=True, vocab_paths=vp)
    elif a.phase == "geotag":
        calls = lr.gps_calls(sel)
    else:
        sys.exit("phase must be rating|keywords|geotag")
    r.event("payload", phase=a.phase, batch=a.batch, calls=len(calls),
            photos=sum(len(c["photo_ids"]) for c in calls))
    print(json.dumps(calls))


def cmd_verify(a):
    r = _run(a)
    sent = json.loads(a.sent)
    ok, updated, missing = lr.verify_write(sent, lr.load_dump(a.response))
    r.event("write", phase=a.phase, batch=a.batch, sent=len(sent), updated=updated, missing=missing, ok=ok, tool=a.tool)
    print(json.dumps({"ok": ok, "updated": updated, "missing": missing}))
    if not ok:
        sys.exit(3)


def cmd_review(a):
    r = _run(a)
    decs = D.load(r.path / "decisions.jsonl")
    photos = _photos(r)
    if a.batch:
        ids = {i for b in r.read_json("batches.json") if b["batch"] == a.batch for i in b["ids"]}
        photos = [p for p in photos if p["id"] in ids]
    rv = r.path / "reviewed.json"
    if a.new and rv.exists():
        seen = {str(x) for x in json.loads(rv.read_text(encoding="utf-8"))}
        photos = [p for p in photos if str(p["id"]) not in seen]
    out = a.out or str(r.path / "review.html")
    n = report.write_review(out, r.read_json("run.json")["run_id"], f"Review: {r.path.name}", photos, decs, previews=a.previews)
    r.event("review_built", rows=n, out=out)
    print(out, n)


def _pid(k):
    """Lightroom ids are ints; folder-run ids are file names."""
    return int(k) if str(k).isdigit() else str(k)


def cmd_apply_review(a):
    r = _run(a)
    txt = Path(a.text).read_text(encoding="utf-8").strip() if Path(a.text).exists() else a.text
    decs = D.load(r.path / "decisions.jsonl")
    m = re.search(r"APPLY\s*(\{.*\})", txt, re.S)
    ratings, tags = {}, {}
    if m:
        o = json.loads(m.group(1)); ratings, tags = o.get("ratings", {}), o.get("tags", {})
    else:
        ratings = {k: int(v) for k, v in re.findall(r"(\d+)\s*=\s*([1-5])", txt)}
    ov, recs = [], []
    names = {str(p["id"]): p["name"] for p in _photos(r)}
    for k, v in ratings.items():
        cur = decs.get(str(k), {})
        if cur.get("rating") != v:
            ov.append({"file": names.get(str(k), str(k)), "claude_decision": cur.get("rating"),
                       "user_decision": v, "claude_reason": cur.get("reason", "")})
            recs.append({"id": _pid(k), "rating": v, "reason": (cur.get("reason", "") + " [user override]").strip()})
    for k, t in tags.items():
        recs.append({"id": _pid(k), "tags": t})
    D.append(r.path / "decisions.jsonl", recs)
    rv = r.path / "reviewed.json"
    seen = set(json.loads(rv.read_text(encoding="utf-8"))) if rv.exists() else set()
    rv.write_text(json.dumps(sorted(seen | {str(k) for k in ratings})), encoding="utf-8")
    r.event("apply_review", ratings=len(ratings), overrides=len(ov), tag_edits=len(tags))
    if ov and a.feedback_log:
        feedback.append_overrides(a.feedback_log, r.read_json("run.json")["run_id"], ov)
    print(json.dumps({"ratings_in_apply": len(ratings), "overrides": len(ov), "tag_edits": len(tags)}))


def cmd_report(a):
    r = _run(a)
    decs = D.load(r.path / "decisions.jsonl")
    photos = _photos(r)
    report.write_csv(r.path / "ratings.csv", photos, decs)
    report.write_summary(r.path / "summary.md", r, photos, decs, r.phase_status())
    r.event("report", histogram=report.histogram(decs))
    print((r.path / "summary.md").read_text(encoding="utf-8"))


def cmd_status(a):
    r = _run(a)
    decs = D.load(r.path / "decisions.jsonl")
    meta = r.read_json("run.json")
    print(json.dumps({"run": meta["run_id"], "phases": meta["phases"], "photos": len(_photos(r)),
                      "decided": {"rating": sum("rating" in d for d in decs.values()),
                                  "tags": sum("tags" in d for d in decs.values()),
                                  "palette": sum("palette" in d for d in decs.values()),
                                  "geo": sum("geo" in d for d in decs.values())},
                      "writes": r.phase_status()}, indent=1))


def cmd_feedback(a):
    e = feedback.load(a.log)
    print(json.dumps({"bias": feedback.bias(e),
                      "relevant_lessons": feedback.lessons(e, a.keywords.split(",") if a.keywords else None)}, indent=1))


def cmd_vocab_add(a):
    print(json.dumps(vocab.add_new_tags(VOCAB, a.tags)))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="phototriage", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=VERSION)
    sp = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, *args, run=True):
        p = sp.add_parser(name); p.set_defaults(fn=fn)
        if run: p.add_argument("--run", required=True)
        for spec, kw in args: p.add_argument(spec, **kw)
        return p
    add("init", cmd_init, ("--runs", dict(required=True)), ("--wrapper", dict(required=True)),
        ("--mode", dict(choices=["interactive", "autonomous"], required=True)),
        ("--phases", dict(help="comma list; default all")), ("--skip", dict(help="comma list to omit")),
        ("--param", dict(action="append")), ("--commit", dict()), run=False)
    add("ingest-lr", cmd_ingest_lr, ("--selection", dict(nargs="+", required=True)), ("--metadata", dict(nargs="*")))
    add("ingest-folder", cmd_ingest_folder, ("--folder", dict(required=True)), ("--files", dict(nargs="*")))
    add("export-folder", cmd_export_folder, ("--out", dict(required=True)))
    add("plan", cmd_plan, ("--gap", dict(type=float, default=batching.DEFAULT_GAP_S)),
        ("--max-batch", dict(type=int, default=batching.DEFAULT_MAX)), ("--min-batch", dict(type=int, default=batching.DEFAULT_MIN)),
        ("--target", dict(type=int, default=batching.DEFAULT_TARGET)))
    add("next", cmd_next, ("--phase", dict(required=True, choices=["rating", "keywords", "palette", "geotag"])))
    add("record", cmd_record, ("--file", dict(required=True)), ("--phases", dict(default="rating,keywords")))
    add("check", cmd_check, ("--phases", dict(default="rating,keywords")))
    add("palette", cmd_palette, ("--previews", dict(required=True, help="dir of previews named <id>.jpg or <file name>")))
    add("geo", cmd_geo, ("--tracks", dict(nargs="+", required=True)), ("--utc-offset", dict()),
        ("--tz", dict(default="America/Chicago")), ("--clock-offset", dict(type=float, default=0.0)), ("--cache", dict()))
    add("payload", cmd_payload, ("--phase", dict(required=True)), ("--batch", dict(type=int)), ("--vocab-paths", dict()))
    add("verify", cmd_verify, ("--phase", dict(required=True)), ("--sent", dict(required=True, help="JSON list of ids sent")),
        ("--response", dict(required=True)), ("--batch", dict(type=int)), ("--tool", dict(default="")))
    add("review", cmd_review, ("--batch", dict(type=int)), ("--new", dict(action="store_true", help="only frames not covered by an earlier APPLY (checkpoints)")), ("--out", dict()), ("--previews", dict(help="dir of previews to embed as thumbnails")))
    add("apply-review", cmd_apply_review, ("--text", dict(required=True)), ("--feedback-log", dict()))
    add("report", cmd_report)
    add("status", cmd_status)
    add("feedback", cmd_feedback, ("--log", dict(required=True)), ("--keywords", dict()), run=False)
    add("vocab-add", cmd_vocab_add, ("--tags", dict(nargs="+", required=True)), run=False)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
