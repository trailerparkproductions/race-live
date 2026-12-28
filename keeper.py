import json, re, subprocess, os, time, datetime, fcntl
from urllib.parse import urlparse, unquote

KDIR = '/workspace/race-live-keeper'
WORKER = 'https://tpp-race-proxy.glenlycx.workers.dev/h/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36'
STATUS = '/workspace/race-live/keeper_status.json'
CREDS_JSON = '/workspace/race-live/test_creds.json'
TVRACER = 'https://tvracer.com/'
HGTV_ID = '175873'
HGTV_NAME = 'HGTV East'
EXCL = ['no event', 'on-board', 'onboard', 'driver tracker', 'tracker', 'tech talk',
        'highlight', 'review', 'press conference', 'qualifying report', 'race report']
DAYS = 'Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday'

def sh(args, cwd=None):
    return subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=cwd, timeout=120)

def fetch(url):
    return sh(['curl', '-sk', '-m', '20', '-A', UA, url]).stdout

def get_creds():
    try:
        d = json.load(open(CREDS_JSON))
        if d.get('u') and d.get('p'):
            return d['u'], d['p']
    except Exception:
        pass
    return None

def note(state, msg):
    try:
        prev = json.load(open(STATUS))
    except Exception:
        prev = {}
    prev['last'] = msg
    prev['at'] = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    prev['fails'] = prev.get('fails', 0) + 1 if state == 'fail' else 0
    try:
        json.dump(prev, open(STATUS, 'w'))
    except Exception:
        pass
    return prev['fails']

def mint(u, p, sid):
    r = sh(['curl', '-sk', '-m', '15', '-A', UA, '-D', '-', '-o', '/dev/null',
            'http://kytv.xyz/%s/%s/%s.m3u8' % (u, p, sid)])
    for line in r.stdout.splitlines():
        if line.lower().startswith('location:'):
            loc = line.split(' ', 1)[1].strip()
            if loc.startswith('http'):
                return loc
    return None

def wurl(loc):
    up = urlparse(loc)
    q = ('?' + up.query) if up.query else ''
    return WORKER + up.netloc + unquote(up.path) + q

def test(url):
    return '#EXTM3U' in fetch(url)

def clean(seg):
    t = re.sub(r'^\s*-\s*', '', seg)
    t = re.sub(r'^\(?[LR]\)?\s*-\s*', '', t)
    t = re.sub(r'\s+', ' ', t).strip(' -,.:;|')
    return t

def okname(t):
    tl = t.lower()
    if len(t) < 4:
        return False
    for e in EXCL:
        if e in tl:
            return False
    return True

def schedule_events():
    try:
        html = fetch(TVRACER)
    except Exception:
        return None
    body = re.sub(r'<[^>]+>', ' ', html)
    body = body.replace('&nbsp;', ' ').replace('&amp;', '&')
    blocks = re.split(r'(?=(?:' + DAYS + r'),\s+[A-Z][a-z]+\s+\d{1,2})', body)
    out = []
    for block in blocks:
        m = re.match(r'((?:' + DAYS + r'),\s+[A-Z][a-z]+\s+\d{1,2})', block)
        if not m:
            continue
        date = m.group(1)
        entries = re.split(r'(?=(?:\d{1,2}:\d{2}\s*(?:am|pm))|\bTBA\b)', block)
        for e in entries:
            if '(L)' in e:
                seg = e[e.rfind('(L)') + 3:]
                seg = re.sub(r'^\s*-\s*', '', seg)
                name = clean(seg)
                if okname(name):
                    out.append({'date': date, 'time': '', 'name': name, 'live': True})
            else:
                tm = re.match(r'(\d{1,2}:\d{2}\s*(?:am|pm))\s*-?\s*', e)
                if tm:
                    name = clean(e[len(tm.group(0)):])
                    if okname(name):
                        out.append({'date': date, 'time': tm.group(1).strip(),
                                    'name': name, 'live': False})
    seen = set()
    res = []
    for s in out:
        k = (s['name'].lower(), s['date'])
        if k in seen:
            continue
        seen.add(k)
        res.append(s)
    return res[:30]

def toks(s):
    stop = {'the', 'and', 'race', 'racing', 'live', 'from', 'with', 'at', 'of', 'in', 'day'}
    return set(w for w in re.findall(r'[a-z0-9]+', s.lower()) if len(w) >= 4 and w not in stop)

def matches(a, b):
    ta, tb = toks(a), toks(b)
    if not ta or not tb:
        return False
    if len(ta & tb) >= 2:
        return True
    for x in ta:
        for y in tb:
            if (x in y or y in x) and min(len(x), len(y)) >= 6:
                return True
    return False

def cycle():
    creds = get_creds()
    if not creds:
        f = note('fail', 'no Website Account creds')
        return 'NOTIFY: race page lost the Website Account creds' if f >= 3 else 'fail: no creds'
    u, p = creds
    sh(['git', '-C', KDIR, 'fetch', '-q', 'origin', 'live'])
    try:
        pub = json.loads(sh(['git', '-C', KDIR, 'show', 'origin/live:stream.json']).stdout)
    except Exception:
        pub = {}
    pub_events = pub.get('events') or []
    pub_tv = pub.get('tv') or []
    pub_sched = pub.get('schedule') or []
    changed = False

    sched = schedule_events()
    if sched is None:
        sched = pub_sched
    if sched != pub_sched:
        changed = True

    sh(['git', '-C', KDIR, 'fetch', '-q', 'origin', 'main'])
    sh(['git', '-C', KDIR, 'reset', '-q', '--hard', 'origin/main'])
    try:
        data = json.load(open(os.path.join(KDIR, 'stream.json'), errors='ignore'))
    except Exception:
        data = {}
    events = data.get('events') or []
    live_out = []
    if events:
        pv = pub_events[0].get('play', '') if pub_events else ''
        if pv and test(pv):
            live_out = pub_events
        else:
            for ev in events:
                m = re.search(r'/live/[^/]+/[^/]+/(\d+)\.(?:ts|m3u8)', ev.get('url', ''))
                if not m:
                    continue
                sid = m.group(1)
                loc = None
                for tryn in range(3):
                    cand = mint(u, p, sid)
                    if cand and test(wurl(cand)):
                        loc = cand
                        break
                    time.sleep(20)
                if not loc:
                    f = note('fail', 'no live token for %s' % sid)
                    return 'NOTIFY: race page could not mint a fresh link' if f >= 3 else 'fail: mint %s' % sid
                live_out.append({'name': ev.get('name', ''), 'id': sid, 'play': wurl(loc)})
                changed = True
    if live_out != pub_events:
        changed = True

    for s in sched:
        if s.get('live'):
            for ev in live_out:
                if matches(s['name'], ev.get('name', '')):
                    s['play'] = ev.get('play', '')
                    s['id'] = ev.get('id', '')
                    break

    tv_out = pub_tv
    ptv = pub_tv[0].get('play', '') if pub_tv else ''
    if not (ptv and test(ptv)):
        loc = mint(u, p, HGTV_ID)
        if loc and test(wurl(loc)):
            tv_out = [{'name': HGTV_NAME, 'id': HGTV_ID, 'play': wurl(loc)}]
            changed = True
        elif pub_tv:
            tv_out = []
            changed = True
    if tv_out != pub_tv:
        changed = True

    if not changed:
        note('ok', 'idle: all fresh')
        return 'idle: all links still live'

    new = {'updated': datetime.datetime.now().strftime('%Y-%m-%d %I:%M%p et').lower(),
           'events': live_out, 'schedule': sched, 'tv': tv_out, 'creds': {'u': u, 'p': p}}
    with open(os.path.join(KDIR, 'stream.json'), 'w') as fh:
        json.dump(new, fh)
    sh(['git', '-C', KDIR, 'add', 'stream.json'])
    r = sh(['git', '-C', KDIR, 'commit', '-q', '-m', 'events list + tv + fresh links'])
    if r.returncode != 0:
        return 'ok: no change to commit'
    r = sh(['git', '-C', KDIR, 'push', '-f', 'origin', 'HEAD:refs/heads/live'])
    tries = 0
    while r.returncode != 0 and tries < 5:
        tries += 1
        with open('/workspace/race-live/push_err.log', 'a') as el:
            el.write(datetime.datetime.now().strftime('%H:%M') + ' ' + (r.stderr or '')[:300] + '\n')
        time.sleep(15)
        sh(['rm', '-f', os.path.join(KDIR, '.git/index.lock')])
        r = sh(['git', '-C', KDIR, 'push', '-f', 'origin', 'HEAD:refs/heads/live'])
    if r.returncode != 0:
        f = note('fail', 'push failed')
        return 'NOTIFY: race page update failed to publish' if f >= 3 else 'fail: push'
    note('ok', 'ok: %d live, %d sched, %d tv' % (len(live_out), len(sched), len(tv_out)))
    return 'ok: %d live, %d scheduled, %d tv' % (len(live_out), len(sched), len(tv_out))

def main():
    lf = open('/workspace/race-live/keeper.lock', 'w')
    got = False
    for _ in range(10):
        try:
            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
            got = True
            break
        except Exception:
            time.sleep(30)
    if not got:
        print('skip: another run in progress')
        return
    deadline = time.time() + 13 * 60
    n = 0
    while time.time() < deadline:
        n += 1
        print('run %d: %s' % (n, cycle()), flush=True)
        time.sleep(30)
    print('window done')

if __name__ == '__main__':
    main()
