"""Reports: CSV, summary, histogram, interactive review HTML (placeholders, never % formatting)."""
import csv, html, json
from collections import Counter
from pathlib import Path


def histogram(decs):
    c = Counter(d["rating"] for d in decs.values() if "rating" in d)
    n = sum(c.values()) or 1
    return {s: (c.get(s, 0), round(100 * c.get(s, 0) / n, 1)) for s in range(1, 6)}


def write_csv(path, photos, decs):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["filename", "id", "existing_rating", "new_rating", "tags", "palette", "geo", "stack_id", "reason"])
        for p in photos:
            d = decs.get(str(p["id"]), {})
            g = d.get("geo")
            w.writerow([p["name"], p["id"], p.get("existing_rating", ""), d.get("rating", ""),
                        "; ".join(d.get("tags", [])), "; ".join(d.get("palette", [])),
                        f"{g['lat']:.5f},{g['lon']:.5f}" if g else "", d.get("stack_id") or "", d.get("reason", "")])


def write_summary(path, run, photos, decs, writes, notes=()):
    h = histogram(decs)
    meta = run.read_json("run.json")
    lines = [f"# Run {meta['run_id']}", "",
             f"- Wrapper: {meta['wrapper']} ({meta['mode']}), core {meta['core_version']} {meta.get('core_commit') or ''}",
             f"- Phases: {', '.join(meta['phases'])}", f"- Photos in scope: {len(photos)}",
             "- Ratings: " + ", ".join(f"{s}★ {n} ({pct}%)" for s, (n, pct) in h.items()),
             f"- Tagged: {sum(1 for d in decs.values() if d.get('tags'))}, "
             f"palette: {sum(1 for d in decs.values() if d.get('palette'))}, "
             f"geotagged: {sum(1 for d in decs.values() if d.get('geo'))}", ""]
    if writes:
        lines.append("## Writes")
        for ph, s in writes.items():
            lines.append(f"- {ph}: {s['calls']} calls, {s['updated']} updated, {s['missing']} missing")
    for n in notes:
        lines.append(f"- {n}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


REVIEW_TEMPLATE = """<!doctype html><html><head><meta charset="utf-8"><title>__TITLE__</title>
<style>
body{font:14px system-ui,sans-serif;margin:0;padding:0 12px 80px}
.bar{position:sticky;top:0;background:#fff;border-bottom:1px solid #ccc;padding:8px;z-index:5}
.bar.bottom{position:static;margin-top:16px;border-top:1px solid #ccc;border-bottom:0}
.tiles span{display:inline-block;border:1px solid #bbb;border-radius:6px;padding:2px 8px;margin-right:6px}
button{font-size:14px;padding:6px 14px}
table{border-collapse:collapse;width:100%}td{border-bottom:1px solid #eee;padding:4px 6px;vertical-align:top}
tr.changed{background:#fff6d6}.sel{width:48px}.tags{width:100%}
.th{width:360px;max-width:40vw;border-radius:4px;display:block}
.stack{color:#06c;font-size:12px}textarea{width:100%;height:90px;display:none}
</style></head><body>
<div class="bar"><b>__TITLE__</b> &nbsp;<span class="tiles" id="tiles_t"></span>
<span id="chg_t"></span> <button onclick="apply()">Apply</button></div>
<table id="tbl"></table>
<div class="bar bottom"><span class="tiles" id="tiles_b"></span><span id="chg_b"></span>
<button onclick="apply()">Apply</button></div>
<p id="hint" style="display:none">Copy everything in the box below and paste it into the chat.</p>
<textarea id="out" readonly onclick="this.select()"></textarea>
<script>
const ROWS=__ROWS__;
const tbl=document.getElementById('tbl');
ROWS.forEach((r,i)=>{const tr=document.createElement('tr');
 tr.innerHTML='<td>'+(r.img?'<img class="th" src="'+r.img+'"><br>':'')+r.name+(r.stack?'<div class="stack">'+r.stack+'</div>':'')+'</td><td><select class="sel" data-i="'+i+'">'+
 [1,2,3,4,5].map(n=>'<option'+(n==r.rating?' selected':'')+'>'+n+'</option>').join('')+'</select></td>'+
 '<td><input class="tags" data-i="'+i+'" value="'+r.tags.join(', ')+'"></td><td>'+r.reason+'</td>';
 tbl.appendChild(tr);});
function state(){const sels=[...document.querySelectorAll('select')];const tg=[...document.querySelectorAll('.tags')];
 let ch=0;const cnt={1:0,2:0,3:0,4:0,5:0};
 sels.forEach((s,i)=>{const r=ROWS[i];const v=+s.value;cnt[v]++;
  const t=tg[i].value.split(',').map(x=>x.trim()).filter(Boolean).join(', ');
  const c=(v!==r.rating)||(t!==r.tags.join(', '));if(c)ch++;s.closest('tr').className=c?'changed':'';});
 const tiles=[1,2,3,4,5].map(n=>'<span>'+n+'★ '+cnt[n]+'</span>').join('');
 ['t','b'].forEach(k=>{document.getElementById('tiles_'+k).innerHTML=tiles;document.getElementById('chg_'+k).textContent=ch+' changed  ';});}
document.addEventListener('input',state);state();
function apply(){const sels=[...document.querySelectorAll('select')];const tg=[...document.querySelectorAll('.tags')];
 const ratings={},tags={};
 sels.forEach((s,i)=>{const r=ROWS[i];ratings[r.id]=+s.value;
  const t=tg[i].value.split(',').map(x=>x.trim()).filter(Boolean);if(t.join(', ')!==r.tags.join(', '))tags[r.id]=t;});
 const o=document.getElementById('out');o.value='APPLY '+JSON.stringify({run:"__RUN__",ratings:ratings,tags:tags});
 o.style.display='block';document.getElementById('hint').style.display='block';o.focus();o.select();o.scrollIntoView();}
</script></body></html>"""


def _thumb(previews, name, w=480):
    """Base64 JPEG data URI of the preview (None if missing/unreadable)."""
    if not previews:
        return None
    import base64, io
    f = Path(previews) / name
    if not f.exists():
        return None
    try:
        from PIL import Image
        im = Image.open(f); im.thumbnail((w, w)); b = io.BytesIO()
        im.convert("RGB").save(b, "JPEG", quality=72)
        return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()
    except Exception:
        return None


def write_review(path, run_id, title, photos, decs, previews=None):
    rows = []
    for p in photos:
        d = decs.get(str(p["id"]), {})
        if "rating" not in d:
            continue
        rows.append({"id": p["id"], "name": html.escape(p["name"]), "rating": d["rating"],
                     "tags": [html.escape(t) for t in d.get("tags", [])],
                     "reason": html.escape(d.get("reason", "")), "img": _thumb(previews, p["name"]), "stack": d.get("stack_id") or ""})
    out = (REVIEW_TEMPLATE.replace("__TITLE__", html.escape(title)).replace("__RUN__", run_id)
           .replace("__ROWS__", json.dumps(rows)))
    Path(path).write_text(out, encoding="utf-8")
    return len(rows)
