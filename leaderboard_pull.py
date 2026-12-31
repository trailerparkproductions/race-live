#!/usr/bin/env python3
# leaderboard_pull.py - reads MyRacePass races-page text on stdin, writes leaderboard.json, pushes it
# to the race-live repo's live branch with a commit message starting "leaderboard".
# The site page leaderboard.html finds the newest such commit and renders its leaderboard.json.
import sys, os, re, json, subprocess, datetime
KDIR = os.path.dirname(os.path.abspath(__file__))
URL_FILE = os.path.join(KDIR, 'leaderboard_url.txt')

def read_url():
    try:
        return open(URL_FILE, encoding='utf-8').read().strip()
    except Exception:
        return 'https://www.myracepass.com/events/620586/races'

POS_RE = re.compile(r'^(\d+(?:\s+(?:DNF|DNS|DQ))?|DNF|DNS|DQ)$')
LAP_RE = re.compile(r'^(\d+)\s+Laps\s*$')
RACE_RE = re.compile(r'^RACE\s+(\d+)\s+\|\s+(\S+)\s*$')
TOP_RE = re.compile(r'^Top\s+(\d+)\s+transfer', re.I)

def parse(text):
    races = []
    cur = None
    in_table = False
    for raw in text.split('\n'):
        ln = raw.strip()
        if not ln:
            continue
        m = LAP_RE.match(ln)
        if m:
            cur = {'laps': int(m.group(1)), 'cls': None, 'race': None, 'round': None,
                   'results': [], 'transfer': None}
            races.append(cur)
            in_table = False
            continue
        if cur is None:
            continue
        if cur['cls'] is None:
            cur['cls'] = ln
            continue
        m = RACE_RE.match(ln)
        if m:
            cur['race'] = int(m.group(1))
            cur['round'] = m.group(2)
            in_table = False
            continue
        if ln.startswith('Finish'):
            in_table = True
            continue
        m = TOP_RE.match(ln)
        if m:
            cur['transfer'] = int(m.group(1))
            continue
        if in_table:
            f = [x.strip() for x in ln.split('\t')]
            while f and f[-1] == '':
                f.pop()
            if len(f) >= 7 and POS_RE.match(f[0]) and f[1].isdigit() and len(f[4]) > 0:
                cur['results'].append({'pos': f[0], 'start': f[1], 'car': f[2],
                                       'driver': f[4], 'home': f[5], 'delta': f[6]})
    return races

def main():
    text = sys.stdin.read()
    races = parse(text)
    # page order is newest-first; keep a bounded window
    races = races[:30]
    good = [r for r in races if r.get('race') is not None and len(r['results']) >= 3]
    if not good:
        print('parse gave nothing usable, not pushing')
        return 1
    now = datetime.datetime.now()
    upd = now.strftime('%Y-%m-%d %I:%M%p ET')
    if upd[5] == '0':
        upd = upd[:5] + upd[6:] if upd[5:6] == '0' else upd
    out = {'updated': upd, 'series': 'Tulsa Shootout', 'track': 'Tulsa Expo Raceway',
           'source': read_url(), 'races': good}
    j = json.dumps(out, ensure_ascii=False, indent=1)
    jpath = os.path.join(KDIR, 'leaderboard.json')
    old = None
    if os.path.exists(jpath):
        try:
            old = open(jpath, encoding='utf-8').read()
        except Exception:
            old = None
    if old == j + '\n':
        print('no change, not pushing')
        return 0
    open(jpath, 'w', encoding='utf-8').write(j + '\n')
    subprocess.run(['git', '-C', KDIR, 'add', '-f', 'leaderboard.json'], check=True)
    msg = 'leaderboard ' + upd
    rc = subprocess.run(['git', '-C', KDIR, 'commit', '-q', '-m', msg]).returncode
    if rc != 0:
        print('commit said nothing to do, no push')
        return 0
    p = subprocess.run(['git', '-C', KDIR, 'push', '-q', 'origin', 'HEAD:live'])
    print('pushed leaderboard.json' if p.returncode == 0 else 'PUSH FAILED rc=%d' % p.returncode)
    return 0 if p.returncode == 0 else 1

sys.exit(main())
