"""Feedback-log self-check (RULES 8): surface past corrections relevant to this batch."""
import json
from collections import Counter
from pathlib import Path

HOT_KEYWORDS = ["beach", "silhouette", "sunset", "sunrise", "backlit", "reflection", "bird"]


def load(path):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def lessons(entries, keywords=None, decision_type="score", limit=25):
    kws = [k.lower() for k in (keywords or HOT_KEYWORDS)]
    out = []
    for e in entries:
        if decision_type and e.get("decision_type") != decision_type:
            continue
        blob = " ".join(str(e.get(k, "")) for k in ("claude_reason", "user_reason", "lesson")).lower()
        if any(k in blob for k in kws):
            out.append({"date": e.get("date"), "file": e.get("file"),
                        "claude": e.get("claude_decision"), "user": e.get("user_decision"),
                        "lesson": e.get("lesson")})
    return out[-limit:]


def bias(entries):
    """Mean (claude - user) over numeric score corrections: positive = I over-score."""
    d = []
    for e in entries:
        if e.get("decision_type") == "score":
            try:
                d.append(int(e["claude_decision"]) - int(e["user_decision"]))
            except (KeyError, ValueError, TypeError):
                pass
    return {"n": len(d), "mean_over": round(sum(d) / len(d), 2) if d else None,
            "over_count": sum(1 for x in d if x > 0), "under_count": sum(1 for x in d if x < 0)}


def append_overrides(path, run_id, overrides):
    """overrides: [{file, claude_decision, user_decision, claude_reason}] -> never overwrites."""
    entries = load(path)
    for o in overrides:
        entries.append({"date": run_id[:8], "file": o["file"], "decision_type": "score",
                        "claude_decision": str(o["claude_decision"]), "claude_reason": o.get("claude_reason", ""),
                        "user_decision": str(o["user_decision"]), "user_reason": o.get("user_reason", ""),
                        "lesson": o.get("lesson", "")})
    Path(path).write_text(json.dumps(entries, indent=1, ensure_ascii=False), encoding="utf-8")
