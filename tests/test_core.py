import json, sys, subprocess
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
from phototriage import batching, brackets, lr, vocab, decisions as D, report, audit

FX = ROOT / "tests" / "fixtures"


def photos():
    return lr.normalize([FX / "selection.json"], [FX / "metadata.json"])


def test_normalize_parses_exposure_and_time():
    ps = photos()
    assert len(ps) == 40 and all(p["time"] for p in ps)
    p = ps[0]
    assert p["exposure_bias"] == 0.0 and p["aperture"] and p["focal_length"] == 15.0


def test_batching_covers_all_once_and_respects_max():
    ps = photos()
    plan = batching.plan_batches(ps, gap=60, max_batch=10, min_batch=3)
    ids = [i for b in plan for i in b["ids"]]
    assert sorted(ids) == sorted(p["id"] for p in ps) and len(ids) == len(set(ids))
    assert all(len(b["ids"]) <= 15 for b in plan)


def test_split_never_cuts_a_tight_burst():
    shots = [{"id": i, "name": f"{i}.jpg", "epoch": float(i)} for i in range(10)]           # burst, 1s apart
    shots += [{"id": 100 + i, "name": f"{100+i}.jpg", "epoch": 30.0 + 10 * 0 + i} for i in range(10)]
    plan = batching.plan_batches(shots, gap=60, max_batch=12, min_batch=3)
    # the loosest internal gap is between the two bursts (10 -> 30), so the cut lands there
    assert [len(b["ids"]) for b in plan] == [10, 10]


def test_small_cluster_merges():
    shots = [{"id": i, "name": f"{i}", "epoch": float(i)} for i in range(8)]
    shots += [{"id": 50 + i, "name": f"x{i}", "epoch": 1000.0 + i} for i in range(2)]
    plan = batching.plan_batches(shots, gap=60, max_batch=30, min_batch=5)
    assert len(plan) == 1


def test_exposure_bracket_detected_and_handheld_zero_ev_not():
    base = {"aperture": 8.0, "focal_length": 24.0}
    br = [dict(id=i, name=f"b{i}.jpg", epoch=100.0 + i, exposure_bias=ev, **base) for i, ev in enumerate([-2, 0, 2])]
    hand = [dict(id=10 + i, name=f"h{i}.jpg", epoch=500.0 + i, exposure_bias=0.0, aperture=8.0, focal_length=fl)
            for i, fl in enumerate([24, 35, 50])]
    s = brackets.detect(br + hand)
    assert len(s) == 1 and s[0]["kind"] == "exposure" and len(s[0]["members"]) == 3


def test_focus_stack_with_composite():
    fr = [dict(id=i, name=f"P{i:03d}.JPG", epoch=10 + i * 0.3, aperture=5.6, focal_length=60, has_raw=True) for i in range(8)]
    fr.append(dict(id=99, name="P008.JPG", epoch=14.0, aperture=5.6, focal_length=60, has_raw=False))
    s = brackets.detect(fr)
    assert len(s) == 1 and s[0]["kind"] == "focus"
    roles = {m["id"]: m["role"] for m in s[0]["members"]}
    assert roles[99] == "composite" and roles[0] == "component"


def test_stack_propagation_same_rating_and_tags():
    stacks = [{"stack_id": "stack_P8", "kind": "focus", "members": [
        {"id": 1, "name": "a", "role": "component"}, {"id": 2, "name": "b", "role": "component"},
        {"id": 3, "name": "c", "role": "composite"}]}]
    decs = {"1": {"id": 1, "rating": 2}, "2": {"id": 2, "rating": 2}, "3": {"id": 3, "rating": 4, "tags": ["owl", "bird"]}}
    ch = D.propagate_stacks(decs, stacks)
    assert {d["rating"] for d in decs.values()} == {4} and decs["1"]["tags"] == ["owl", "bird"] and ch


def test_merge_tags_union_keeps_existing_first():
    assert vocab.merge_tags(["Owl", "bird"], ["owl", "sunrise"]) == ["Owl", "bird", "sunrise"]


def test_tag_check_cap_and_type():
    parents, allt = vocab.load(ROOT / "core" / "lr-keywords.txt")
    r = vocab.check_tags([f"t{i}" for i in range(11)], allt)
    assert any("cap" in p for p in r["problems"]) and "t0" in r["unknown"]
    ok = vocab.check_tags(["owl", "bird", "wildlife photography", "palette-sky"], allt, parents)
    assert ok["palette"] == ["palette-sky"] and not ok["problems"]


def test_rating_calls_overwrite_and_group_one_call_per_value():
    decs = {"1": {"rating": 2}, "2": {"rating": 3}, "3": {"rating": 2}}
    calls = lr.rating_calls(decs)
    assert calls == [{"rating": 2, "photo_ids": [1, 3]}, {"rating": 3, "photo_ids": [2]}]


def test_keyword_calls_merge_never_removes_and_skips_existing():
    decs = {"1": {"tags": ["owl", "bird"], "palette": ["palette-sky"]}, "2": {"tags": ["owl", "bird"], "palette": ["palette-sky"]}}
    calls = lr.keyword_calls(decs, {"1": ["Animals|Birds|bird"], "2": []})
    by = {tuple(c["add_keywords"]): c["photo_ids"] for c in calls}
    assert by[("owl", "palette-sky")] == [1] and by[("bird", "owl", "palette-sky")] == [2]


def test_verify_write():
    ok, u, m = lr.verify_write([1, 2], {"success": True, "updated": 2, "missing": []})
    assert ok and u == 2
    ok, u, m = lr.verify_write([1, 2], {"success": True, "updated": 1, "missing": [2]})
    assert not ok and m == [2]


def test_cli_end_to_end_phase_selection(tmp_path):
    py = [sys.executable, "-m", "phototriage"]
    env = {"PYTHONPATH": str(ROOT / "core")}
    import os; env = {**os.environ, **env}
    def run(*a): return subprocess.run(py + list(a), capture_output=True, text=True, env=env)
    r = run("init", "--runs", str(tmp_path), "--wrapper", "photo-triage-lightroom", "--mode", "autonomous", "--skip", "geotag,palette")
    assert r.returncode == 0, r.stderr
    run_dir = r.stdout.strip()
    meta = json.loads((Path(run_dir) / "run.json").read_text())
    assert meta["phases"] == ["batch", "brackets", "rating", "keywords"]
    r = run("ingest-lr", "--run", run_dir, "--selection", str(FX / "selection.json"), "--metadata", str(FX / "metadata.json"))
    assert json.loads(r.stdout)["photos"] == 40, r.stderr
    r = run("plan", "--run", run_dir, "--max-batch", "15", "--min-batch", "3"); assert r.returncode == 0, r.stderr
    nxt = json.loads(run("next", "--run", run_dir, "--phase", "rating").stdout); assert nxt["batch"] == 1
    recs = [{"id": i, "name": n, "rating": 2, "reason": "test"} for i, n in zip(nxt["ids"], nxt["names"])]
    f = Path(run_dir) / "frag.jsonl"; f.write_text("\n".join(json.dumps(x) for x in recs))
    r = run("record", "--run", run_dir, "--file", str(f), "--phases", "rating"); assert r.returncode == 0, r.stdout + r.stderr
    nxt2 = json.loads(run("next", "--run", run_dir, "--phase", "rating").stdout); assert nxt2["batch"] == 2
    pay = json.loads(run("payload", "--run", run_dir, "--phase", "rating", "--batch", "1").stdout)
    assert pay == [{"rating": 2, "photo_ids": sorted(nxt["ids"])}]
    resp = Path(run_dir) / "resp.json"; resp.write_text(json.dumps({"success": True, "updated": len(nxt["ids"]), "missing": []}))
    r = run("verify", "--run", run_dir, "--phase", "rating", "--sent", json.dumps(nxt["ids"]), "--response", str(resp), "--batch", "1")
    assert json.loads(r.stdout)["ok"]
    assert (Path(run_dir) / "previous-state.json").exists()
    r = run("review", "--run", run_dir, "--batch", "1"); assert (Path(run_dir) / "review.html").exists()
    r = run("report", "--run", run_dir); assert "Ratings" in r.stdout
    ev = [json.loads(l)["type"] for l in (Path(run_dir) / "events.jsonl").read_text().splitlines()]
    assert {"run_start", "ingest", "plan", "record", "payload", "write", "report"} <= set(ev)


def test_palette_from_previews_by_name(tmp_path):
    from PIL import Image
    prev = tmp_path / "prev"; prev.mkdir()
    Image.new("RGB", (60, 60), (30, 90, 200)).save(prev / "P1.JPG")
    import os
    env = {**os.environ, "PYTHONPATH": str(ROOT / "core")}
    py = [sys.executable, "-m", "phototriage"]
    rd = subprocess.run(py + ["init", "--runs", str(tmp_path), "--wrapper", "photo-triage-folder", "--mode", "autonomous"],
                        capture_output=True, text=True, env=env).stdout.strip()
    (Path(rd) / "photos.json").write_text(json.dumps([{"id": "P1.JPG", "name": "P1.JPG", "epoch": 0.0, "time": None}]))
    r = subprocess.run(py + ["palette", "--run", rd, "--previews", str(prev)], capture_output=True, text=True, env=env)
    assert json.loads(r.stdout)["done"] == 1, r.stderr
    d = D.load(Path(rd) / "decisions.jsonl")
    assert d["P1.JPG"]["palette"] and d["P1.JPG"]["palette"][0].startswith("palette-")


def test_geo_matches_and_overwrites(tmp_path):
    gpx = tmp_path / "t.gpx"
    pts = "".join(f'<trkpt lat="30.{i:02d}" lon="-97.{i:02d}"><time>2024-04-13T08:{i:02d}:00Z</time></trkpt>' for i in range(0, 10))
    gpx.write_text(f"<gpx><trk><trkseg>{pts}</trkseg></trk></gpx>")
    from phototriage import geo
    photos = [{"id": 1, "time": "2024-04-13T03:03:30", "existing_gps": [1.0, 2.0]}, {"id": 2, "time": None}]
    found, counts, _ = geo.match_photos(photos, [str(tmp_path)], utc_offset="-05:00", overwrite=True)
    assert "1" in found and abs(found["1"]["geo"]["lat"] - 30.035) < 1e-6 and counts["no_time"] == 1
