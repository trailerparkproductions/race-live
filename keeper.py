import json, re, subprocess, os, time, datetime, fcntl
from urllib.parse import urlparse, unquote

KDIR = '/workspace/race-live-keeper'
WORKER = 'https://tpp-race-proxy.glenlycx.workers.dev/h/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36'
STATUS = '/workspace/race-live/keeper_status.json'
CREDS_JSON = '/workspace/race-live/test_creds.json'
SET_A = 'https://drive.google.com/uc?export=download&id=1yG8edvyOd17NqwRWyG8clpwnfJbb46w1'
SET_B = 'https://drive.google.com/uc?export=download&id=1_Yvd76W5N03hit327ufAfzzoWTUaPYX8'

def sh(args, cwd=None):
    return subprocess.run(args, capture_output=True, text=True, encoding='utf-8',
                          errors='replace', cwd=cwd, timeout=120)

def fetch(url):
    return sh(['curl', '-sk', '-L', '-m', '30', '-A', UA, url]).stdout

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

def live_racing_entries():
    """Pull the Live Racing group out of the main + secondary playlists."""
    out = []
    for src in (SET_A, SET_B):
        try:
            body = fetch(src)
        except Exception:
            body = ''
        if '#EXTM3U' not in body:
            continue
        lines = body.splitlines()
        for i, ln in enumerate(lines):
            if 'group-title="Live Racing"' in ln:
                name = ln.split(',', 1)[1].strip() if ',' in ln else ''
                url = lines[i + 1].strip() if i + 1 < len(lines) else ''
                m = re.search(r'/live/[^/]+/[^/]+/(\d+)\.(?:ts|m3u8)', url)
                if name and m:
                    out.append({'name': name, 'id': m.group(1)})
    seen = set()
    res = []
    for e in out:
        if e['id'] in seen:
            continue
        seen.add(e['id'])
        res.append(e)
    return res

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
    pub_by_id = {e.get('id'): e for e in pub_events}

    entries = live_racing_entries()
    if not entries:
        entries = [{'name': e.get('name', ''), 'id': e.get('id', '')}
                   for e in pub_events if e.get('id')]
    if not entries:
        f = note('fail', 'no live racing entries found')
        return 'NOTIFY: could not read the Live Racing group off either playlist' if f >= 3 else 'fail: no entries'

    out = []
    for e in entries:
        sid = e['id']
        pe = pub_by_id.get(sid)
        if pe and pe.get('play') and test(pe['play']):
            out.append(pe)
            continue
        loc = None
        for tryn in range(3):
            cand = mint(u, p, sid)
            if cand and test(wurl(cand)):
                loc = cand
                break
            time.sleep(20)
        if not loc:
            if pe and pe.get('play'):
                out.append(pe)
                continue
            note('fail', 'mint failed for %s (%s)' % (sid, e['name']))
            continue
        out.append({'name': e['name'], 'id': sid, 'play': wurl(loc)})

    if not out:
        f = note('fail', 'no playable links')
        return 'NOTIFY: race page could not mint a fresh link' if f >= 3 else 'fail: no playable links'

    if out == pub_events:
        note('ok', 'idle: all fresh')
        return 'idle: all links still live'

    new = {'updated': datetime.datetime.now().strftime('%Y-%m-%d %I:%M%p et').lower(),
           'events': out, 'creds': {'u': u, 'p': p}}
    with open(os.path.join(KDIR, 'stream.json'), 'w') as fh:
        json.dump(new, fh)
    sh(['git', '-C', KDIR, 'add', 'stream.json'])
    r = sh(['git', '-C', KDIR, 'commit', '-q', '-m', 'racing list from playlists + fresh links'])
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
    note('ok', 'ok: %d events' % len(out))
    return 'ok: %d racing events published' % len(out)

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
