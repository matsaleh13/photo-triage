#!/usr/bin/env python3
"""
geotag.py -- Matches photo capture times against GPS track logs and geotags the matches.
DRY RUN BY DEFAULT: nothing is written unless --apply is given.

Write step (--apply): for stems with an ORF, GPS goes into the existing Lightroom-style
<stem>.xmp sidecar (XMP-exif GPSLatitude/GPSLongitude); for JPEG-only stems it is embedded in
the JPEG (EXIF GPS), because Lightroom ignores sidecars for JPEGs. digiKam-style
<file.ext>.xmp sidecars are ignored. Every file is backed up first to --backup-dir with a
manifest, results are re-read and verified, and --restore puts the backups back. After an
retroactive run, in Lightroom: Metadata > Read Metadata from Files (see SKILL notes).

  python geotag.py --files-from list.txt --emit-tsv out.tsv --tracks <dir> ... [--track-cache c.pkl]
        (selection mode for the Lightroom plugin: writes nothing to images)
  python geotag.py <image_root> [<image_root> ...] --tracks <dir> [<dir> ...]
        [--tz America/Chicago] [--clock-offset SECONDS] [--camera-utc-offset -06:00] [--max-gap 600] [--snap 120]
        [--out report.csv]

- Tracks: top-level *.gpx files in each --tracks dir (GPX 1.0/1.1 <trkpt> with <time>, UTC).
  Points tagged <src>network</src> (coarse cell/wifi fixes) are excluded.
- Images: JPG/ORF/XMP found recursively via exiftool; grouped into one entry per stem.
- Camera time is naive local time; converted using the photo's own offset: OffsetTimeOriginal, else Nikon TimeZone (+1 h if DaylightSavings is on),
  else --tz (default America/Chicago, DST-aware). --camera-utc-offset overrides all of that for the whole run.
  --clock-offset is seconds the camera clock runs AHEAD of true time (subtracted).
- Tracks also come from GPX inside top-level *.zip files (e.g. the Drive download), nested zips included;
  overlapping points are de-duplicated by timestamp.
- Match policy: interpolate between bracketing points if they're <= --max-gap seconds
  apart; else, if the bracketing points are within --stationary-radius m of each other and
  <= --stationary-max-gap s apart (parked/indoors), interpolate ('stationary'); otherwise snap to nearest point if within --snap seconds; else leave untagged.
- Google Timeline (optional): --timeline <Timeline.json> adds the on-device export's breadcrumb points, but only where
  the GPX logger has no point within --timeline-window seconds (default 900); the logger always wins. Report/TSV
  carry a 'source' column (logger | timeline | timeline_visit). Visits (stays with no breadcrumbs) fill what is still
  empty with the visit location, one point per 5 min.
- Output has no coordinates (counts, statuses, gap sizes only).
"""
import argparse, bisect, csv, io, json, math, os, pickle, re, shutil, subprocess, sys, tempfile, time, zipfile
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TRKPT = re.compile(r'<trkpt\b([^>]*)>(.*?)</trkpt>', re.S)
LAT = re.compile(r'lat="([^"]+)"'); LON = re.compile(r'lon="([^"]+)"')
TIME = re.compile(r'<time>([^<]+)</time>'); SRC = re.compile(r'<src>([^<]*)</src>')


def _parse(txt, pts, st):
    for m in TRKPT.finditer(txt):
        attrs, body = m.group(1), m.group(2)
        sr = SRC.search(body)
        if sr and sr.group(1).strip().lower() == 'network':
            st['network_excluded'] += 1; continue
        la, lo, t = LAT.search(attrs), LON.search(attrs), TIME.search(body)
        if not (la and lo and t):
            st['bad'] += 1; continue
        try:
            ts = datetime.fromisoformat(t.group(1).strip().replace('Z', '+00:00')).timestamp()
            pts.append((ts, float(la.group(1)), float(lo.group(1))))
        except ValueError:
            st['bad'] += 1


def _read_zip(zf, pts, st, depth=0):
    for name in zf.namelist():
        low = name.lower()
        if low.endswith('.gpx'):
            st['zip_gpx'] += 1 if depth == 0 else 0
            st['nested_gpx'] += 1 if depth > 0 else 0
            _parse(zf.read(name).decode('utf-8', errors='replace'), pts, st)
        elif low.endswith('.zip') and depth < 2:
            try:
                _read_zip(zipfile.ZipFile(io.BytesIO(zf.read(name))), pts, st, depth + 1)
            except zipfile.BadZipFile:
                st['bad_zip'] += 1


def load_tracks(dirs):
    """Top-level *.gpx plus the GPX files inside top-level *.zip (nested zips up to 2 deep)."""
    pts, st = [], Counter()
    for d in dirs:
        d = Path(d)
        for f in sorted(d.glob('*.gpx')):
            try: txt = f.read_text(encoding='utf-8', errors='replace')
            except OSError: continue
            st['files'] += 1; _parse(txt, pts, st)
        for z in sorted(d.glob('*.zip')):
            try: _read_zip(zipfile.ZipFile(z), pts, st)
            except (zipfile.BadZipFile, OSError): st['bad_zip'] += 1
    pts.sort()
    T, LA, LO, last = [], [], [], None
    for ts, la, lo in pts:           # drop duplicate timestamps (overlapping logs / zip copies)
        if ts == last: continue
        T.append(ts); LA.append(la); LO.append(lo); last = ts
    st.update(raw=len(pts), unique=len(T))
    return T, LA, LO, st


def _tl_latlng(txt):
    """Timeline coordinate string -> (lat, lon). Android: '45.4642\u00b0, 9.1900\u00b0'; iOS: 'geo:45.4642,9.1900'."""
    t = txt.replace('\u00b0', '').replace('geo:', '')
    a, b = t.split(',')[:2]
    return float(a), float(b)


def load_timeline(path, cache=None):
    """Google Maps on-device Timeline export (Timeline.json / location-history.json) -> (T, LA, LO, V):
    sorted unique breadcrumb points from every segment's timelinePath, plus V = list of
    (start, end, lat, lon) visit intervals (stays with no breadcrumbs, e.g. 6 h at one place).
    Times carry their own UTC offset in the file."""
    p = Path(path)
    try:
        stt = p.stat(); sig = (str(p), stt.st_size, int(stt.st_mtime))
    except OSError:
        sys.exit(f'--timeline file not found: {path}')
    cpath = f'{cache}.timeline' if cache else None
    if cpath:
        try:
            with open(cpath, 'rb') as fh:
                c = pickle.load(fh)
            if c.get('sig') == sig:
                return c['T'], c['LA'], c['LO'], c['V']
        except Exception:
            pass
    d = json.load(open(p, encoding='utf-8'))
    segs = d.get('semanticSegments', []) if isinstance(d, dict) else d
    pts, V = {}, []
    for sg in segs:
        v = sg.get('visit')
        if v:
            try:
                loc = v['topCandidate']['placeLocation']
                la, lo = _tl_latlng(loc['latLng'] if isinstance(loc, dict) else loc)
                V.append((datetime.fromisoformat(sg['startTime']).timestamp(), datetime.fromisoformat(sg['endTime']).timestamp(), la, lo))
            except (KeyError, ValueError, TypeError):
                pass
        for q in sg.get('timelinePath', []) or []:
            try:
                la, lo = _tl_latlng(q['point'])
                pts[datetime.fromisoformat(q['time']).timestamp()] = (la, lo)
            except (KeyError, ValueError):
                continue
    T = sorted(pts)
    LA = [pts[t][0] for t in T]; LO = [pts[t][1] for t in T]
    if cpath:
        try:
            with open(cpath, 'wb') as fh:
                pickle.dump(dict(sig=sig, T=T, LA=LA, LO=LO, V=V), fh, protocol=4)
        except OSError:
            pass
    return T, LA, LO, V


def merge_timeline(T, LA, LO, TT, TLA, TLO, V, window, step=300):
    """Fill holes in the primary (logger) track with Timeline data. A breadcrumb point is used only when no
    logger point lies within `window` seconds of it, so the logger always wins where it has data. Visit
    intervals then fill what is still empty: a point every `step` s at the visit location wherever no
    point (logger or breadcrumb) is within `step` s. Returns merged (T, LA, LO) and two epoch sets:
    from breadcrumbs, from visits."""
    n = len(T); extra = []
    for t, la, lo in zip(TT, TLA, TLO):
        i = bisect.bisect_left(T, t)
        near = min((abs(T[j] - t) for j in (i - 1, i) if 0 <= j < n), default=float('inf'))
        if near > window: extra.append((t, la, lo))
    allp = sorted(list(zip(T, LA, LO)) + extra)
    T2 = [x[0] for x in allp]
    vis = []
    for st_, en_, la, lo in V:
        t = st_
        while t <= en_:
            i = bisect.bisect_left(T2, t)
            near = min((abs(T2[j] - t) for j in (i - 1, i) if 0 <= j < len(T2)), default=float('inf'))
            if near > step: vis.append((t, la, lo))
            t += step
    vis = sorted(set(vis))
    allp = sorted(allp + vis)
    return ([x[0] for x in allp], [x[1] for x in allp], [x[2] for x in allp],
            {x[0] for x in extra}, {x[0] for x in vis})


def tl_source(t, T, TLS, VIS=frozenset()):
    """'logger', 'timeline' (breadcrumbs) or 'timeline_visit' (stay location) for the points bracketing t."""
    if not TLS and not VIS: return 'logger'
    i = bisect.bisect_left(T, t)
    js = [T[j] for j in (i - 1, i) if 0 <= j < len(T)]
    if any(x in VIS for x in js): return 'timeline_visit'
    return 'timeline' if any(x in TLS for x in js) else 'logger'


def scan_images(roots, exiftool, include_underscore=False):
    """Recursive exiftool scan. Folders whose name starts with '_' (_preview, _rejected, _low_score)
    are skipped unless include_underscore, so ingest-time runs ignore throwaway/culled files."""
    recs, skipped = [], 0
    for root in roots:
        cmd = [exiftool, '-json', '-n', '-r', '-q', '-charset', 'filename=utf8',
               '-ext', 'jpg', '-ext', 'orf', '-ext', 'xmp',
               '-DateTimeOriginal', '-OffsetTimeOriginal', '-Nikon:TimeZone', '-Nikon:DaylightSavings',
               '-GPSLatitude', '-GPSLongitude', str(root)]
        p = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8')
        if p.stdout.strip():
            for r in json.loads(p.stdout):
                try: rel = Path(r['SourceFile']).relative_to(Path(root)).parent.parts
                except ValueError: rel = Path(r['SourceFile']).parent.parts[len(Path(root).parts):]
                if not include_underscore and any(part.startswith('_') for part in rel):
                    skipped += 1; continue
                recs.append(r)
        elif p.returncode:
            sys.exit(f'exiftool failed on {root}: {p.stderr[:300]}')
    return recs, skipped


def group_stems(recs):
    G = {}
    for r in recs:
        p = Path(r['SourceFile']); ext = p.suffix.lower(); style = None
        if ext == '.xmp':
            inner = Path(p.stem)
            if inner.suffix.lower() in ('.jpg', '.orf'): style, stem = 'dotted', inner.stem
            else: style, stem = 'plain', p.stem
        else:
            stem = p.stem
        g = G.setdefault((str(p.parent).lower(), stem.lower()),
                         dict(dir=str(p.parent), stem=stem, jpg=False, orf=False, xmp_plain=False,
                              xmp_dotted=False, dt=None, off=None, gps=False, jpg_path=None, xmp_path=None))
        if ext == '.jpg': g['jpg'] = True; g['jpg_path'] = r['SourceFile']
        elif ext == '.orf': g['orf'] = True
        elif style == 'plain': g['xmp_plain'] = True; g['xmp_path'] = r['SourceFile']
        elif style == 'dotted': g['xmp_dotted'] = True
        if ext in ('.jpg', '.orf') or g['dt'] is None:
            if r.get('DateTimeOriginal') and (g['dt'] is None or ext in ('.jpg', '.orf')):
                g['dt'], g['off'] = str(r['DateTimeOriginal']), camera_offset(r)[0]
        la, lo = r.get('GPSLatitude'), r.get('GPSLongitude')
        if isinstance(la, (int, float)) and isinstance(lo, (int, float)) and (la or lo):
            g['gps'] = True
    return list(G.values())


def parse_offset(txt):
    m = re.fullmatch(r'([+-])(\d\d):(\d\d)', str(txt or '').strip())
    return None if not m else (int(m.group(2)) * 3600 + int(m.group(3)) * 60) * (1 if m.group(1) == '+' else -1)


def camera_offset(r):
    """UTC offset of the camera clock for one photo, from the photo's own metadata -> (offset_string, kind).
    1. OffsetTimeOriginal (OM-5, TG-6, most modern cameras): kind 'exif'.
    2. Nikon maker notes: TimeZone (+1 h when DaylightSavings is on): kind 'nikon'. Nikon bodies record their
       World Time setting per frame, so a camera moved between zones (or CST -> UTC) is handled per photo.
    3. Neither: (None, 'none'): the caller falls back to --tz (default America/Chicago, DST-aware).
    exiftool may be run with -n, so TimeZone can be minutes (-360) or text ('-06:00'), DaylightSavings 0/1 or 'Yes'/'No'."""
    o = r.get('OffsetTimeOriginal')
    if parse_offset(o) is not None:
        return str(o).strip(), 'exif'
    tzv = r.get('TimeZone')
    if tzv is None or tzv == '':
        return None, 'none'
    if isinstance(tzv, str) and ':' in tzv:
        base = parse_offset(tzv)
        if base is None: return None, 'none'
    else:
        try: base = int(float(tzv)) * 60
        except (TypeError, ValueError): return None, 'none'
    dst = r.get('DaylightSavings')
    on = dst is True or str(dst).strip().lower() in ('1', 'yes', 'true', 'on')
    secs = base + (3600 if on else 0)
    sign = '-' if secs < 0 else '+'
    secs = abs(secs)
    return f'{sign}{secs // 3600:02d}:{secs % 3600 // 60:02d}', 'nikon'


def to_epoch(dt, off, tz, forced=None):
    """Naive camera time -> UTC epoch. Priority: forced offset > per-photo offset (camera_offset: OffsetTimeOriginal or Nikon TimeZone+DST) > tz database."""
    d = datetime.strptime(dt[:19], '%Y:%m:%d %H:%M:%S')
    secs = forced if forced is not None else parse_offset(off)
    if secs is not None:
        return (d - datetime(1970, 1, 1)).total_seconds() - secs
    return d.replace(tzinfo=tz).timestamp()


def match(t, T, LA, LO, max_gap, snap, stat_gap=0, stat_r=0):
    n = len(T)
    if not n: return 'no_coverage', None, None, None, None
    i = bisect.bisect_left(T, t)
    if i < n and T[i] == t: return 'interp', LA[i], LO[i], 0, 0
    prev, nxt = i - 1, i
    if prev >= 0 and nxt < n:
        gap = T[nxt] - T[prev]
        if gap <= max_gap:
            f = (t - T[prev]) / gap
            return 'interp', LA[prev] + f * (LA[nxt] - LA[prev]), LO[prev] + f * (LO[nxt] - LO[prev]), gap, min(t - T[prev], T[nxt] - t)
        if gap <= stat_gap and hav(LA[prev], LO[prev], LA[nxt], LO[nxt]) <= stat_r:
            f = (t - T[prev]) / gap   # long hole, but you were parked/indoors at both ends
            return 'stationary', LA[prev] + f * (LA[nxt] - LA[prev]), LO[prev] + f * (LO[nxt] - LO[prev]), gap, min(t - T[prev], T[nxt] - t)
        near = prev if (t - T[prev]) <= (T[nxt] - t) else nxt
        d = abs(T[near] - t)
        return ('snap', LA[near], LO[near], gap, d) if d <= snap else ('gap', None, None, gap, d)
    near = prev if prev >= 0 else nxt
    d = abs(T[near] - t)
    return ('snap', LA[near], LO[near], None, d) if d <= snap else ('no_coverage', None, None, None, d)


def hav(a, b, c, d):
    p = math.pi / 180
    x = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742000 * math.asin(math.sqrt(x))


def apply_writes(todo, exiftool, backup_root):
    """todo: [{'target','action','lat','lon'}]. Backs up, writes via one exiftool -@ run, verifies."""
    import tempfile, os, shutil as sh
    backup_root = Path(backup_root); backup_root.mkdir(parents=True, exist_ok=True)
    manifest = []
    for it in todo:
        src = Path(it['target']); rel = Path(*src.parts[1:]) if src.anchor else src
        dst = backup_root / rel; dst.parent.mkdir(parents=True, exist_ok=True)
        sh.copy2(src, dst); manifest.append({'orig': str(src), 'backup': str(dst), 'action': it['action']})
    (backup_root / 'manifest.json').write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    print(f'backed up {len(todo)} files -> {backup_root}')
    lines = []
    for it in todo:
        lat, lon = it['lat'], it['lon']
        if it['action'] == 'sidecar':
            lines += ['-overwrite_original', '-P', f'-XMP:GPSLatitude={lat:.6f}', f'-XMP:GPSLongitude={lon:.6f}']
        else:
            lines += ['-overwrite_original', '-P', f'-GPSLatitude={abs(lat):.6f}', f'-GPSLatitudeRef={"N" if lat >= 0 else "S"}',
                      f'-GPSLongitude={abs(lon):.6f}', f'-GPSLongitudeRef={"E" if lon >= 0 else "W"}']
        lines += [it['target'], '-execute']
    with tempfile.NamedTemporaryFile('w', suffix='.args', delete=False, encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n'); argf = f.name
    p = subprocess.run([exiftool, '-charset', 'filename=utf8', '-@', argf], capture_output=True, text=True, encoding='utf-8')
    os.unlink(argf)
    updated = sum(int(m.group(1)) for m in re.finditer(r'^\s*(\d+) image files updated', p.stdout, re.M))
    print(f'exiftool: {updated} files updated; stderr lines: {len([l for l in p.stderr.splitlines() if l.strip()])}')
    for l in p.stderr.splitlines()[:5]: print('  ', l)
    # verify by re-reading
    with tempfile.NamedTemporaryFile('w', suffix='.args', delete=False, encoding='utf-8') as f:
        f.write('-json\n-n\n-GPSLatitude\n-GPSLongitude\n' + '\n'.join(it['target'] for it in todo) + '\n'); argf = f.name
    v = subprocess.run([exiftool, '-charset', 'filename=utf8', '-@', argf], capture_output=True, text=True, encoding='utf-8')
    os.unlink(argf)
    got = {Path(r['SourceFile']).as_posix().lower(): r for r in json.loads(v.stdout or '[]')}
    bad = []
    for it in todo:
        r = got.get(Path(it['target']).as_posix().lower(), {})
        la, lo = r.get('GPSLatitude'), r.get('GPSLongitude')
        if not (isinstance(la, (int, float)) and isinstance(lo, (int, float)) and abs(la - it['lat']) < 2e-5 and abs(lo - it['lon']) < 2e-5):
            bad.append(it['target'])
    print(f'verify: {len(todo) - len(bad)} of {len(todo)} re-read OK' + (f'; {len(bad)} MISMATCH, e.g. {bad[:3]}' if bad else ''))
    return backup_root


def restore(backup_root):
    man = json.loads((Path(backup_root) / 'manifest.json').read_text(encoding='utf-8'))
    for m in man: shutil.copy2(m['backup'], m['orig'])
    print(f'restored {len(man)} files from {backup_root}')


def load_tracks_cached(dirs, cache):
    """load_tracks() with an optional pickle cache keyed on (path, size, mtime) of every gpx/zip."""
    if not cache:
        return load_tracks(dirs)
    sig = []
    for d in dirs:
        for pat in ('*.gpx', '*.zip'):
            for f in sorted(Path(d).glob(pat)):
                try:
                    stt = f.stat(); sig.append((str(f), stt.st_size, int(stt.st_mtime)))
                except OSError:
                    pass
    try:
        with open(cache, 'rb') as fh:
            c = pickle.load(fh)
        if c.get('sig') == sig:
            return c['T'], c['LA'], c['LO'], c['st']
    except Exception:
        pass
    T, LA, LO, st = load_tracks(dirs)
    try:
        with open(cache, 'wb') as fh:
            pickle.dump(dict(sig=sig, T=T, LA=LA, LO=LO, st=st), fh, protocol=4)
    except OSError:
        pass
    return T, LA, LO, st


def files_mode(a, exiftool, tz, forced):
    """Selection mode (used by the Lightroom plugin): match an explicit list of image files and write
    the results as TSV (path, status, lat, lon, bracket_gap_s). Never writes to any image."""
    if not a.emit_tsv:
        sys.exit('--files-from requires --emit-tsv')
    paths = [l.strip() for l in open(a.files_from, encoding='utf-8-sig') if l.strip()]  # utf-8-sig: tolerate a BOM
    t0 = time.time()
    T, LA, LO, ts = load_tracks_cached(a.tracks, a.track_cache)
    print(f'tracks: {ts["unique"]:,} unique points [{time.time()-t0:.0f}s]')
    TLS, VIS = set(), set()
    if a.timeline:
        TT, TLA, TLO, V = load_timeline(a.timeline, a.track_cache)
        T, LA, LO, TLS, VIS = merge_timeline(T, LA, LO, TT, TLA, TLO, V, a.timeline_window)
        print(f'timeline: {len(TT):,} points + {len(V):,} visits; {len(TLS):,} breadcrumb and {len(VIS):,} visit points fill holes in the logger tracks [{time.time()-t0:.0f}s]')
    with tempfile.NamedTemporaryFile('w', suffix='.args', delete=False, encoding='utf-8') as f:
        f.write('-json\n-n\n-DateTimeOriginal\n-OffsetTimeOriginal\n-Nikon:TimeZone\n-Nikon:DaylightSavings\n' + '\n'.join(paths) + '\n'); argf = f.name
    p = subprocess.run([exiftool, '-charset', 'filename=utf8', '-@', argf], capture_output=True, text=True, encoding='utf-8')
    os.unlink(argf)
    info = {Path(r['SourceFile']).as_posix().lower(): r for r in json.loads(p.stdout or '[]')}
    counts, lines = Counter(), []
    for path in paths:
        r = info.get(Path(path).as_posix().lower(), {})
        dt = r.get('DateTimeOriginal')
        src = ''
        if not dt:
            st, la, lo, gap = 'no_time', None, None, None
        else:
            off, kind = camera_offset(r)
            counts['clock_' + ('forced' if forced is not None else kind)] += 1
            t = to_epoch(str(dt), off, tz, forced) - a.clock_offset
            st, la, lo, gap, _d = match(t, T, LA, LO, a.max_gap, a.snap, a.stationary_max_gap, a.stationary_radius)
            if la is not None: src = tl_source(t, T, TLS, VIS)
        counts[st] += 1
        if src.startswith('timeline'): counts['from_' + src] += 1
        lines.append('\t'.join([path, st, '' if la is None else f'{la:.6f}', '' if lo is None else f'{lo:.6f}',
                               '' if gap is None else str(int(gap)), src]))
    Path(a.emit_tsv).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'files: {len(paths)}  ' + '  '.join(f'{k}={v}' for k, v in sorted(counts.items())))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('roots', nargs='*'); ap.add_argument('--tracks', nargs='*', default=[])
    ap.add_argument('--tz', default='America/Chicago'); ap.add_argument('--clock-offset', type=float, default=0.0)
    ap.add_argument('--max-gap', type=float, default=600); ap.add_argument('--snap', type=float, default=120)
    ap.add_argument('--camera-utc-offset', default=None, help='e.g. -06:00. Optional. Fixed UTC offset applied to EVERY photo in the run, overriding the per-photo offset from the metadata (OffsetTimeOriginal, Nikon TimeZone+DST). Leave unset for mixed-camera runs; use only when stored offsets are known to be wrong for a single camera.')
    ap.add_argument('--stationary-radius', type=float, default=100, help='m: endpoints this close => treated as stationary')
    ap.add_argument('--stationary-max-gap', type=float, default=10800, help='s: longest hole bridged by the stationary rule')
    ap.add_argument('--include-underscore', action='store_true', help='also scan folders starting with _ (_preview, _rejected, _low_score); default: skip them')
    ap.add_argument('--files-from', default=None, help='text file of image paths (one per line): selection mode, requires --emit-tsv; writes nothing to images')
    ap.add_argument('--emit-tsv', default=None, help='with --files-from: output TSV (path, status, lat, lon, bracket_gap_s)')
    ap.add_argument('--timeline', default=None, help='Google Maps on-device Timeline.json: its breadcrumb points fill holes in the GPX logger tracks (logger wins wherever it has data)')
    ap.add_argument('--timeline-window', type=float, default=900, help='s: a Timeline point is used only if no logger point is within this many seconds')
    ap.add_argument('--track-cache', default=None, help='pickle cache of parsed tracks (speeds up repeated runs)')
    ap.add_argument('--apply', action='store_true', help='actually write GPS (default: dry run)')
    ap.add_argument('--force', action='store_true', help='also overwrite images that already have GPS')
    ap.add_argument('--limit', type=int, default=None, help='with --apply: only the first N matches by capture time')
    ap.add_argument('--date-from', default=None); ap.add_argument('--date-to', default=None, help='YYYY-MM-DD, inclusive filters for writes')
    ap.add_argument('--backup-dir', default=None, help='default: <project>/geotag-backups/<timestamp>')
    ap.add_argument('--restore', default=None, help='restore files from a backup dir and exit')
    ap.add_argument('--out', default='geotag-dryrun.csv'); ap.add_argument('--exiftool', default=None)
    a = ap.parse_args()
    if a.restore: return restore(a.restore)
    if not a.tracks or not (a.roots or a.files_from): ap.error('--tracks and image root(s) (or --files-from) are required')
    exiftool = a.exiftool or shutil.which('exiftool') or sys.exit('exiftool not found on PATH')
    tz = ZoneInfo(a.tz)
    forced = None
    if a.camera_utc_offset is not None:
        forced = parse_offset(a.camera_utc_offset)
        if forced is None: sys.exit('--camera-utc-offset must look like -06:00')
    if a.files_from:
        return files_mode(a, exiftool, tz, forced)

    t0 = time.time()
    T, LA, LO, ts = load_tracks(a.tracks)
    print(f'tracks: {ts["files"]} gpx files + {ts["zip_gpx"]} gpx in zips (+{ts["nested_gpx"]} in nested zips), '
          f'{ts["unique"]:,} unique points ({ts["raw"]-ts["unique"]:,} duplicates dropped, {ts["network_excluded"]:,} network fixes excluded, '
          f'{ts["bad"]} unparseable, {ts["bad_zip"]} bad zips), '
          f'{datetime.fromtimestamp(T[0]).date()} .. {datetime.fromtimestamp(T[-1]).date()}  [{time.time()-t0:.0f}s]')
    cells = Counter((round(la, 3), round(lo, 3)) for la, lo in zip(LA, LO))
    home = cells.most_common(1)[0][0]
    TLS, VIS = set(), set()
    if a.timeline:
        t0 = time.time()
        TT, TLA, TLO, V = load_timeline(a.timeline, a.track_cache)
        T, LA, LO, TLS, VIS = merge_timeline(T, LA, LO, TT, TLA, TLO, V, a.timeline_window)
        print(f'timeline: {len(TT):,} breadcrumb points ({datetime.fromtimestamp(TT[0]).date()} .. {datetime.fromtimestamp(TT[-1]).date()}) + {len(V):,} visits; '
              f'{len(TLS):,} breadcrumb and {len(VIS):,} visit points fill holes in the logger tracks [{time.time()-t0:.0f}s]')

    t0 = time.time()
    recs, skipped = scan_images(a.roots, exiftool, a.include_underscore); G = group_stems(recs)
    print(f'images: {len(recs):,} files -> {len(G):,} stems  [{time.time()-t0:.0f}s]' + (f'  ({skipped} files in _-prefixed folders skipped)' if skipped else ''))
    kinds = Counter(('pair' if g['jpg'] and g['orf'] else 'jpg_only' if g['jpg'] else 'orf_only' if g['orf'] else 'xmp_only') for g in G)
    print('stem kinds:', dict(kinds), '| plain .xmp:', sum(g['xmp_plain'] for g in G),
          '| dotted (file.ext.xmp):', sum(g['xmp_dotted'] for g in G),
          '| stems with GPS already:', sum(g['gps'] for g in G))

    audit = defaultdict(Counter)
    for g in G:
        if g['dt']: audit[g['dt'][:7].replace(':', '-')][str(g['off']) if g['off'] else 'none'] += 1
    print('\nOffsetTimeOriginal written by camera, per month:')
    for ym in sorted(audit): print(f'  {ym}: ' + ', '.join(f'{k} x{v}' for k, v in sorted(audit[ym].items())))
    allv = Counter(); [allv.update(c) for c in audit.values()]
    print('  distinct offsets overall:', dict(allv))
    print('  using:', f'forced {a.camera_utc_offset}' if forced is not None else 'per-photo offset (OffsetTimeOriginal, else Nikon TimeZone+DST), else ' + a.tz)

    rows, by_ym, per_day, near_home, todo = [], defaultdict(Counter), defaultdict(list), 0, []
    for g in G:
        kind = 'pair' if g['jpg'] and g['orf'] else 'jpg_only' if g['jpg'] else 'orf_only' if g['orf'] else 'xmp_only'
        la = lo = None; src = ''
        if not g['dt']:
            st, ym, gap, d, local = 'no_time', 'unknown', None, None, ''
        else:
            t = to_epoch(g['dt'], g['off'], tz, forced) - a.clock_offset
            local, ym = g['dt'][:19], g['dt'][:7].replace(':', '-')
            st, la, lo, gap, d = match(t, T, LA, LO, a.max_gap, a.snap, a.stationary_max_gap, a.stationary_radius)
            if st in ('interp', 'snap', 'stationary'):
                src = tl_source(t, T, TLS, VIS)
                per_day[g['dt'][:10]].append((t, la, lo))
                if hav(la, lo, home[0], home[1]) <= 200: near_home += 1
        if g['gps']: st_eff = 'has_gps'
        else: st_eff = st
        by_ym[ym][st_eff] += 1; by_ym[ym]['total'] += 1
        action = ''
        day = (g['dt'] or '')[:10].replace(':', '-')
        in_range = (not a.date_from or day >= a.date_from) and (not a.date_to or day <= a.date_to)
        if st in ('interp', 'snap', 'stationary') and (not g['gps'] or a.force) and in_range:
            if g['orf']:
                action = 'sidecar' if g['xmp_plain'] else 'skip_no_sidecar'
            elif g['jpg']:
                action = 'embed_jpg'
            else:
                action = 'skip_other'
            if action in ('sidecar', 'embed_jpg'):
                tgt = g['xmp_path'] if action == 'sidecar' else g['jpg_path']
                todo.append(dict(target=tgt, action=action, lat=la, lon=lo, dt=g['dt']))
        rows.append([g['dir'], g['stem'], kind, local, st_eff, '' if gap is None else int(gap), '' if d is None else int(d),
                     int(g['xmp_plain']), int(g['xmp_dotted']), action, src])

    tot = Counter()
    for c in by_ym.values(): tot.update(c)
    print('\nmonth      total  interp  stat  snap  gap  no_cov  has_gps  no_time')
    for ym in sorted(by_ym):
        c = by_ym[ym]
        print(f'{ym:9} {c["total"]:6} {c["interp"]:7} {c["stationary"]:5} {c["snap"]:5} {c["gap"]:4} {c["no_coverage"]:7} {c["has_gps"]:8} {c["no_time"]:8}')
    print(f'{"ALL":9} {tot["total"]:6} {tot["interp"]:7} {tot["stationary"]:5} {tot["snap"]:5} {tot["gap"]:4} {tot["no_coverage"]:7} {tot["has_gps"]:8} {tot["no_time"]:8}')
    matched = tot['interp'] + tot['stationary'] + tot['snap']
    cand = tot['total'] - tot['has_gps'] - tot['no_time']
    print(f'\nwould tag {matched:,} of {cand:,} untagged stems ({100*matched/max(cand,1):.0f}%); '
          f'{near_home:,} of the matched sit within ~200 m of the most-logged location ({100*near_home/max(matched,1):.0f}%)')

    if TLS or VIS:
        for k in ('timeline', 'timeline_visit'):
            n_ = sum(1 for r in rows if r[-1] == k and r[4] in ('interp', 'snap', 'stationary'))
            print(f'  of which {n_:,} rely on Timeline {"breadcrumbs" if k == "timeline" else "visit locations"} (lower fidelity than the GPX logger; "source" column in the report)')
    flagged = []
    for day, pl in per_day.items():
        pl.sort(); jumps = 0
        for (t1, a1, b1), (t2, a2, b2) in zip(pl, pl[1:]):
            dist = hav(a1, b1, a2, b2)
            if dist > 500 and dist / max(t2 - t1, 1) > 70: jumps += 1
        if jumps: flagged.append((day, jumps, len(pl)))
    print(f'days with implausible position jumps (possible clock error): {len(flagged)} of {len(per_day)}')
    for day, j, n in sorted(flagged, key=lambda x: -x[1])[:10]: print(f'   {day}: {j} jumps / {n} tagged frames')

    acts = Counter(r[-1] for r in rows if r[-1])
    print('\nplanned writes:', dict(acts), '(digiKam-style sidecars ignored)')
    todo.sort(key=lambda x: x['dt'])
    if a.limit is not None: todo = todo[:a.limit]
    if a.apply:
        if not todo: print('nothing to write')
        else:
            bdir = a.backup_dir or str(Path(__file__).resolve().parents[2] / 'geotag-backups' / time.strftime('%Y%m%d-%H%M%S'))
            print(f'APPLY: writing {len(todo)} files')
            apply_writes(todo, exiftool, bdir)
    with open(a.out, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['dir', 'stem', 'kind', 'camera_local_time', 'status', 'bracket_gap_s', 'nearest_pt_s', 'xmp_plain', 'xmp_dotted', 'action', 'source'])
        w.writerows(rows)
    print(f'\nper-image report (no coordinates): {a.out}')
    print('APPLIED (see above)' if a.apply else 'DRY RUN: no image or sidecar was modified.')


if __name__ == '__main__':
    main()
