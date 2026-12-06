"""Batching: one implementation for both wrappers.

Input: list of photo records (dicts) with keys `id`, `name`, `epoch` (float seconds).
Rules (RULES.md section 4): batches are roughly equal in size (target ~45, loosely 30-55) and are cut at
natural time boundaries (the larger the pause, the better the cut), never inside a burst.
Solved as a small dynamic program: size deviation from the target costs, a cut at a big pause is
cheap, a cut inside a burst is very expensive.
"""
import math

DEFAULT_GAP_S = 10.0     # pauses shorter than this are a burst: never cut here unless unavoidable
DEFAULT_TARGET = 45
DEFAULT_MIN = 30
DEFAULT_MAX = 55
W_SIZE = 60.0            # weight of (size-target)^2 relative to the boundary term
W_SMALL = 3.0            # extra weight when a batch is below the minimum
W_BURST = 25.0           # penalty for cutting inside a burst


def plan_batches(photos, burst_gap=DEFAULT_GAP_S, max_batch=DEFAULT_MAX, min_batch=DEFAULT_MIN,
                 target=DEFAULT_TARGET):
    """Return [{batch, ids, names, start, end, gap_before_s}] covering every photo once."""
    shots = sorted(photos, key=lambda p: (p["epoch"], p["name"]))
    n = len(shots)
    if not n:
        return []
    gap = [0.0] + [shots[i]["epoch"] - shots[i - 1]["epoch"] for i in range(1, n)]
    if n <= max_batch:
        cuts = [0]
    else:
        def cut_cost(j):          # cost of starting a new batch at index j
            if j == 0:
                return 0.0
            c = -math.log1p(max(gap[j], 0.0))
            return c + (W_BURST if gap[j] < burst_gap else 0.0)

        def size_cost(s):
            c = W_SIZE * ((s - target) / target) ** 2
            if s < min_batch:
                c += W_SIZE * W_SMALL * ((min_batch - s) / min_batch) ** 2
            return c

        INF = float("inf")
        dp = [INF] * (n + 1); prev = [0] * (n + 1); dp[0] = 0.0
        for i in range(1, n + 1):
            for j in range(max(0, i - max_batch), i):
                if dp[j] == INF:
                    continue
                c = dp[j] + cut_cost(j) + size_cost(i - j)
                if c < dp[i]:
                    dp[i], prev[i] = c, j
        cuts, i = [], n
        while i > 0:
            i = prev[i]; cuts.append(i)
        cuts.reverse()
    bounds = cuts + [n]
    plan = []
    for a, b in zip(bounds, bounds[1:]):
        part = shots[a:b]
        plan.append({"batch": len(plan) + 1, "ids": [p["id"] for p in part], "names": [p["name"] for p in part],
                     "start": part[0]["epoch"], "end": part[-1]["epoch"], "gap_before_s": gap[a]})
    return plan
