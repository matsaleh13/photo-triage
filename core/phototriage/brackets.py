"""Bracket / stack detection from capture time + exposure metadata (RULES.md section 5).

Records need: id, name, epoch, and optionally exposure_bias (EV), aperture, focal_length,
shutter (seconds), iso, has_raw (folder path: matching ORF exists; None if unknown).

Kinds returned per stack:
  exposure : 2-5 frames within 5 s, stepped exposure bias, same aperture + focal length
  focus    : 5-300 frames in a rapid burst (sub-2 s intervals), same exposure settings,
             focus differs (cannot be seen from metadata, so it is a *candidate*; the
             vision pass confirms) -- composites are frames with has_raw == False that
             follow the burst.
Handheld runs with 0 EV and varying focal length are NOT brackets.
"""
EXPO_WINDOW_S = 5.0
FOCUS_INTERVAL_S = 2.0
FOCUS_MIN = 5


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _same(a, b, tol=0.05):
    a, b = _f(a), _f(b)
    return a is not None and b is not None and abs(a - b) <= tol * max(abs(a), abs(b), 1e-9)


def detect(photos):
    shots = sorted(photos, key=lambda p: (p["epoch"], p["name"]))
    stacks, used = [], set()

    # Exposure (and WB) brackets: stepped EV, same lens settings, close in time.
    i = 0
    while i < len(shots):
        run = [shots[i]]
        j = i + 1
        while j < len(shots) and shots[j]["epoch"] - run[-1]["epoch"] <= EXPO_WINDOW_S \
                and _same(shots[j].get("aperture"), run[0].get("aperture")) \
                and _same(shots[j].get("focal_length"), run[0].get("focal_length")):
            run.append(shots[j]); j += 1
        evs = {round(_f(p.get("exposure_bias")), 2) for p in run if _f(p.get("exposure_bias")) is not None}
        if 2 <= len(run) <= 5 and len(evs) >= 2:
            stacks.append({"kind": "exposure", "members": run})
            used.update(p["id"] for p in run)
            i = j
        else:
            i += 1

    # Focus-stack candidates: long rapid burst, identical exposure settings.
    rest = [p for p in shots if p["id"] not in used]
    run = []
    def flush():
        nonlocal run
        comp = [p for p in run if p.get("has_raw") is False]
        comps = [p for p in run if p.get("has_raw") is not False]
        if len(comps) >= FOCUS_MIN and len(comps) <= 300:
            stacks.append({"kind": "focus", "members": run, "composite_ids": [p["id"] for p in comp]})
        run = []
    for p in rest:
        if run and (p["epoch"] - run[-1]["epoch"] > FOCUS_INTERVAL_S
                    or not _same(p.get("aperture"), run[0].get("aperture"))
                    or not _same(p.get("focal_length"), run[0].get("focal_length"))):
            flush()
        run.append(p)
    flush()

    out = []
    for s in stacks:
        s["members"].sort(key=lambda p: (p["epoch"], p["name"]))
        last = s["members"][-1]
        sid = "stack_" + last["name"].rsplit(".", 1)[0]
        comp = set(s.get("composite_ids", []))
        out.append({"stack_id": sid, "kind": s["kind"],
                    "members": [{"id": p["id"], "name": p["name"],
                                 "role": "composite" if p["id"] in comp else "component"}
                                for p in s["members"]]})
    return out
