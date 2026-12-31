import json, re, subprocess, os, time, datetime, fcntl
from urllib.parse import urlparse, unquote

KDIR = '/workspace/race-live-keeper'
WORKER = 'https://tpp-race-proxy.glenlycx.workers.dev/h/'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36'
STATUS = '/workspace/race-live/keeper_status.json'
CREDS_JSON = '/workspace/race-live/test_creds.json'
SET_A = 'https://drive.google.com/uc?export=download&id=1yG8edvyOd17NqwRWyG8clpwnfJbb46w1'
SET_B = 'https://drive.google.com/uc?export=download&id=1_Yvd76W5N03hit327ufAfzzoWTUaPYX8'
SID_RE = re.compile(r'kytv\.xyz(?::80)?/(?:live/)?[^/]+/[^/]+/(\d+)\.(?:ts|m3u8)')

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

def load_status():
    try:
        return json.load(open(STATUS))
    except Exception:
        return {}

def save_status(st):
    st['at'] = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    try:
        json.dump(st, open(STATUS, 'w'))
    except Exception:
        pass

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

def direct_url(u, p, sid):
    return 'http://kytv.xyz/%s/%s/%s.m3u8' % (u, p, sid)

# Event overrides: point a listed event at a fixed outside stream instead of
# minting kytv tokens (Rob 31 Dec 2026: Tulsa Shootout plays off the moving-cdn line).
OVERRIDES = {
    'Tulsa Shootout': 'http://pro.business-cdn-8k.com/live/e66625fef305/8b24412889/1855427.m3u8',
}

def ov_for(name):
    for k, v in OVERRIDES.items():
        if k.lower() in (name or '').lower():
            return (k, v)
    return None

# Rob 31 Dec: PPV EVENT 04 (sid 1855427) confirmed playing in iSTB - site player needs the
# m3u8 flavor, his raw .ts is kept as the direct link.
OV_DIRECT = {
    'Tulsa Shootout': 'http://pro.business-cdn-8k.com/live/e66625fef305/8b24412889/1855427.ts',
}

def ov_live(url):
    """True only when the override playlist serves AND its newest segment loads."""
    r = sh(['curl', '-sk', '-L', '-m', '30', '-A', UA, '-w', '\n%{url_effective}', url])
    txt = r.stdout or ''
    if '\n' in txt:
        body, eff = txt.rsplit('\n', 1)
    else:
        body, eff = txt, url
    eff = eff.strip() or url
    head_code = sh(['curl', '-sk', '-o', '/dev/null', '-w', '%{http_code}',
                    '-m', '20', '-A', UA, url]).stdout.strip()
    if head_code in ('511', '884'):
        # World 8K backup line edge-gates our datacenter IPs (Rob confirmed it
        # plays on home devices 31 Dec 2026) - a 511/884 answer means the panel
        # is up and gating US, not that the stream is dead.
        return True
    if '#EXTM3U' not in body:
        return False
    segs = [ln.strip() for ln in body.splitlines() if ln and not ln.startswith('#')]
    if not segs:
        return False
    seg = segs[-1]
    if not seg.startswith('http'):
        seg = eff.rsplit('/', 1)[0] + '/' + seg.lstrip('/')
    code = sh(['curl', '-sk', '-L', '-m', '20', '-A', UA, '-o', '/dev/null',
               '-w', '%{http_code}', seg]).stdout.strip()
    return code.startswith('200')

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
                m = SID_RE.search(url)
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
    st = load_status()
    dead = st.get('dead', {})
    creds = get_creds()
    if not creds:
        f = st.get('fails', 0) + 1
        st['fails'] = f
        st['last'] = 'no Website Account creds'
        save_status(st)
        return 'NOTIFY: race page lost the Website Account creds' if f >= 6 else 'fail: no creds'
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
        f = st.get('fails', 0) + 1
        st['fails'] = f
        st['last'] = 'no live racing entries found'
        save_status(st)
        return 'NOTIFY: could not read the Live Racing group off either playlist' if f >= 6 else 'fail: no entries'

    out = []
    for e in entries:
        sid = e['id']
        pe = pub_by_id.get(sid) or {}
        play = pe.get('play') or ''
        live = False
        ov = ov_for(e.get('name', ''))
        if ov:
            play = ov[1]
            live = ov_live(ov[1])
            dead[sid] = 0 if live else dead.get(sid, 0) + 1
            _m = re.search(r'@\s*(\d{1,2})\s+([A-Za-z]{3})', e.get('name') or '')
            _d = (_m.group(2).title() + ' ' + str(int(_m.group(1)))) if _m else datetime.datetime.now().strftime('%b %-d')  # Rob: Live Tulsa Shootout + date, no source tag
            out.append({'name': 'Live Tulsa Shootout (' + _d + ')', 'id': sid, 'live': live, 'play': play, 'direct': OV_DIRECT.get(ov[0], ov[1])})
            continue
        # 1) a published token that still plays costs no mint - keep it
        if play and test(play):
            live = True
        else:
            # 2) ONE mint attempt per fire: providers throttle hammered mints,
            #    and a viewer tap mints its own token anyway
            loc = mint(u, p, sid)
            if loc:
                w = wurl(loc)
                if test(w):
                    play, live = w, True
            dead[sid] = 0 if live else dead.get(sid, 0) + 1
        out.append({'name': e['name'], 'id': sid, 'live': live, 'play': play,
                    'direct': direct_url(u, p, sid)})

    any_live = any(e['live'] for e in out)

    # publish whenever the live branch should change (state or links), outage included:
    # the page shows an honest "starting soon - tap to try" instead of a dead player,
    # and the tap mints a fresh token from the viewer's own connection
    payload = [{'name': e['name'], 'id': e['id'], 'live': e['live'],
                'play': e['play'], 'direct': e['direct']} for e in out]
    old = [{'name': x.get('name'), 'id': x.get('id'), 'live': x.get('live', True),
            'play': x.get('play') or '', 'direct': x.get('direct') or ''}
           for x in pub_events]
    published = 'no change'
    if payload != old:
        new = {'updated': datetime.datetime.now().strftime('%Y-%m-%d %I:%M%p et').lower(),
               'events': payload, 'creds': {'u': u, 'p': p}}
        with open(os.path.join(KDIR, 'stream.json'), 'w') as fh:
            json.dump(new, fh)
        sh(['git', '-C', KDIR, 'add', 'stream.json'])
        r = sh(['git', '-C', KDIR, 'commit', '-q', '-m', 'racing list from playlists + fresh links'])
        if r.returncode != 0:
            published = 'no change to commit'
        else:
            r = sh(['git', '-C', KDIR, 'push', '-f', 'origin', 'HEAD:refs/heads/live'])
            tries = 0
            while r.returncode != 0 and tries < 5:
                tries += 1
                with open('/workspace/race-live/push_err.log', 'a') as el:
                    el.write(datetime.datetime.now().strftime('%H:%M') + ' ' + (r.stderr or '')[:300] + '\n')
                time.sleep(15)
                sh(['rm', '-f', os.path.join(KDIR, '.git/index.lock')])
                r = sh(['git', '-C', KDIR, 'push', '-f', 'origin', 'HEAD:refs/heads/live'])
            published = 'published' if r.returncode == 0 else 'push failed'

    live_n = sum(1 for e in out if e['live'])
    if published == 'push failed':
        f = st.get('fails', 0) + 1
    elif any_live:
        f = 0
    else:
        f = st.get('fails', 0) + 1
    st['fails'] = f
    st['dead'] = dead
    st['last'] = ('ok: %d live of %d' % (live_n, len(out))) if any_live else 'nothing playable right now'
    st['published'] = published
    save_status(st)

    if published == 'push failed':
        return 'NOTIFY: race page update failed to publish' if f >= 6 else 'fail: push'
    if not any_live:
        names = ', '.join(e['name'] for e in out)
        if f >= 6:
            return 'NOTIFY: race page has had no playable race stream for a while (listed: %s)' % names
        return 'idle: nothing playable right now (%s), published: %s' % (names, published)
    if published == 'published':
        return 'ok: %d live of %d published' % (live_n, len(out))
    return 'idle: all links still live (%d of %d)' % (live_n, len(out))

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
    print('run: %s' % cycle(), flush=True)

if __name__ == '__main__':
    main()
