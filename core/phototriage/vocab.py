"""Keyword vocabulary (lr-keywords.txt, tab-indented) + tag rules (RULES.md section 6)."""
import re
from pathlib import Path

TAG_CAP = 10   # content tags per photo; palette-* tags are outside the cap
PHOTO_TYPES = {"wildlife photography", "landscape photography", "architectural photography",
               "street photography", "macro photography", "portrait photography",
               "astrophotography", "abstract photography", "still life photography",
               "urban photography"}


def load(path):
    """Return (parents_by_child, all_tags). Both levels are valid tags."""
    parents, allt, stack = {}, set(), []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        depth = len(raw) - len(raw.lstrip("\t"))
        name = raw.strip()
        stack = stack[:depth]
        if stack:
            parents[name.lower()] = stack[-1]
        stack.append(name)
        allt.add(name.lower())
    return parents, allt


def norm(t):
    return re.sub(r"\s+", " ", t.strip()).lower()


def check_tags(tags, allt, parents=None):
    """Return dict(content=[...], palette=[...], unknown=[...], problems=[...])."""
    content, palette, unknown, problems, seen = [], [], [], [], set()
    for t in tags:
        n = norm(t)
        if not n or n in seen:
            continue
        seen.add(n)
        if n.startswith("palette-"):
            palette.append(n); continue
        content.append(n)
        if n not in allt:
            unknown.append(n)
    if len(content) > TAG_CAP:
        problems.append(f"{len(content)} content tags > cap {TAG_CAP}")
    if not any(c in PHOTO_TYPES for c in content):
        problems.append("no photography-type tag")
    if parents:
        for c in content:
            p = parents.get(c)
            if p and norm(p) not in seen:
                problems.append(f"'{c}' missing parent tag '{p}'")
    return {"content": content, "palette": palette, "unknown": unknown, "problems": problems}


def add_new_tags(path, new_tags, parent_of=None):
    """Append genuinely new tags (caller already ruled out synonyms). Returns tags added."""
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    existing = {norm(l) for l in text.splitlines()}
    added = []
    for t in new_tags:
        if norm(t) in existing:
            continue
        parent = (parent_of or {}).get(t)
        if parent and parent in text:
            lines = text.splitlines()
            for i, l in enumerate(lines):
                if l.strip().lower() == parent.lower():
                    d = len(l) - len(l.lstrip("\t"))
                    j = i + 1
                    while j < len(lines) and (len(lines[j]) - len(lines[j].lstrip("\t"))) > d:
                        j += 1
                    lines.insert(j, "\t" * (d + 1) + t)
                    break
            text = "\n".join(lines) + "\n"
        else:
            text = text.rstrip("\n") + "\n" + t + "\n"
        added.append(t)
    p.write_text(text, encoding="utf-8")
    return added


def merge_tags(existing, new):
    """Union, case-insensitive, existing spellings win, order: existing then new."""
    out, seen = [], set()
    for t in list(existing) + list(new):
        n = norm(t)
        if n and n not in seen:
            seen.add(n); out.append(t)
    return out
