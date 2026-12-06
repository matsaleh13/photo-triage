"""decisions.jsonl: the single hand-off format between judgment (Claude) and writers.

One JSON object per photo; later lines for the same id merge field-by-field, so phases
can be run at different times (e.g. keywords added a week after ratings).
Fields: id, name, batch, rating (1-5), tags [content tags], palette [palette-* tags],
        geo {lat, lon, source}, stack_id, stack_role, reason, phases [which phases set fields]
"""
import json
from pathlib import Path
from . import vocab


def load(path):
    out = {}
    p = Path(path)
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        cur = out.setdefault(str(r["id"]), {})
        for k, v in r.items():
            if v is not None:
                cur[k] = v
    return out


def append(path, records):
    with open(path, "a", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def propagate_stacks(decs, stacks, photos_by_id=None):
    """RULES 5: every frame in a stack gets the SAME rating and tags. The anchor is the
    composite if present, else the member with the most common (modal) rating. Returns
    list of changes made so the caller can log them."""
    changes = []
    for s in stacks:
        mem = [str(m["id"]) for m in s["members"]]
        have = [m for m in mem if m in decs and "rating" in decs[m]]
        if not have:
            continue
        comp = [str(m["id"]) for m in s["members"] if m["role"] == "composite" and str(m["id"]) in decs and "rating" in decs[str(m["id"])]]
        if comp:
            anchor = decs[comp[0]]["rating"]
        else:
            ratings = [decs[m]["rating"] for m in have]
            anchor = max(set(ratings), key=lambda r: (ratings.count(r), -r))
        tag_src = decs[comp[0]] if comp else decs[have[0]]
        for m in mem:
            d = decs.setdefault(m, {"id": int(m) if m.isdigit() else m})
            before = (d.get("rating"), tuple(d.get("tags", [])))
            d["rating"] = anchor
            if "tags" in tag_src:
                d["tags"] = list(tag_src["tags"])
            d["stack_id"] = s["stack_id"]
            d["stack_role"] = next(x["role"] for x in s["members"] if str(x["id"]) == m)
            if before != (d["rating"], tuple(d.get("tags", []))):
                changes.append({"id": m, "stack_id": s["stack_id"], "from": before[0], "to": anchor})
    return changes


def validate(decs, allt, parents=None, phases=("rating", "keywords")):
    """Return (errors, warnings, new_tags). Errors block writes."""
    errors, warnings, new_tags = [], [], set()
    for k, d in decs.items():
        if "rating" in phases and "rating" in d:
            if not isinstance(d["rating"], int) or not 1 <= d["rating"] <= 5:
                errors.append(f"{k}: rating {d['rating']!r} not an int 1-5")
            if not d.get("reason"):
                warnings.append(f"{k}: no reason recorded")
        if "keywords" in phases and "tags" in d and (d.get("rating", 2) >= 1):
            r = vocab.check_tags(d["tags"], allt, parents)
            for p in r["problems"]:
                (errors if "cap" in p else warnings).append(f"{k}: {p}")
            new_tags.update(r["unknown"])
    return errors, warnings, sorted(new_tags)
