"""Scene batching: one implementation for both wrappers.

Input: list of photo records (dicts) with keys `id`, `name`, `epoch` (float seconds).
Rules (RULES.md section 4): a pause >= gap_threshold starts a new scene; scenes over
max_batch are split at the loosest internal gaps (never through a burst); scenes under
min_batch merge into a neighbour.
"""
DEFAULT_GAP_S = 60.0
DEFAULT_MAX = 30
DEFAULT_MIN = 5


def _cluster(shots, gap):
    clusters, gaps = [[shots[0]]], [0.0]
    for prev, cur in zip(shots, shots[1:]):
        g = cur["epoch"] - prev["epoch"]
        if g >= gap:
            clusters.append([cur]); gaps.append(g)
        else:
            clusters[-1].append(cur)
    return clusters, gaps


def _merge_small(clusters, gaps, min_b, max_b):
    out, out_g = [], []
    cl = [list(c) for c in clusters]
    gl = list(gaps)
    for i, c in enumerate(cl):
        if len(c) < min_b and out and len(out[-1]) + len(c) <= max_b * 1.5:
            out[-1].extend(c)
        elif len(c) < min_b and i + 1 < len(cl) and len(cl[i + 1]) + len(c) <= max_b * 1.5:
            cl[i + 1] = c + cl[i + 1]; gl[i + 1] = gl[i]
        else:
            out.append(c); out_g.append(gl[i])
    return out, out_g


def _split(cluster, max_b):
    n = len(cluster)
    if n <= max_b:
        return [cluster]
    chunks = -(-n // max_b)
    target = -(-n // chunks)
    gaps = sorted(((i, cluster[i]["epoch"] - cluster[i - 1]["epoch"]) for i in range(1, n)),
                  key=lambda x: -x[1])
    cuts = set()
    for k in range(1, chunks):
        # loosest gap within +-target/3 of the ideal position, else nearest
        want = target * k
        window = [g for g in gaps if abs(g[0] - want) <= max(2, target // 3)]
        best = max(window, key=lambda g: g[1]) if window else min(gaps, key=lambda g: abs(g[0] - want))
        cuts.add(best[0])
    out, start = [], 0
    for c in sorted(cuts):
        out.append(cluster[start:c]); start = c
    out.append(cluster[start:])
    return [c for c in out if c]


def plan_batches(photos, gap=DEFAULT_GAP_S, max_batch=DEFAULT_MAX, min_batch=DEFAULT_MIN):
    """Return [{batch, ids, names, start, end, gap_before_s}] covering every photo once."""
    shots = sorted(photos, key=lambda p: (p["epoch"], p["name"]))
    if not shots:
        return []
    clusters, gaps = _cluster(shots, gap)
    clusters, gaps = _merge_small(clusters, gaps, min_batch, max_batch)
    plan = []
    for c, g in zip(clusters, gaps):
        for j, part in enumerate(_split(c, max_batch)):
            plan.append({"batch": len(plan) + 1,
                         "ids": [p["id"] for p in part],
                         "names": [p["name"] for p in part],
                         "start": part[0]["epoch"], "end": part[-1]["epoch"],
                         "gap_before_s": g if j == 0 else 0.0})
    return plan
