#!/usr/bin/env python3
"""Compare two dataset snapshots and report what changed between them.

The national timetable changes twice a year. Every local paper covers it from
the operator's press release; nobody publishes what actually changed, because
doing so needs a measured before and a measured after. This repository has
both: stations.json is versioned, so git is the archive.

    python3 _build/timetable-diff.py --before 2fe5e167
    python3 _build/timetable-diff.py --before HEAD~5 --json _build/data/timetable-diff.json

`--before` takes a git ref (the file path is implied) or a path to a JSON file.
`--after` defaults to the working copy.

Two measures move independently and both are reported:

  fastest   the advertised figure. What listings quote and what changes when an
            operator adds or removes a fast working.
  peak      the median direct service arriving 07:00-09:30. What a commuter
            actually gets, and the one worth leading with - a change that adds
            a single early express moves the first number and not the second.

Structural changes are not timetable changes. If the terminal set differs
between snapshots, every route looks new and the diff is meaningless; that is
reported and the comparison stops rather than publishing nonsense.
"""

import os
import sys
import json
import argparse
import subprocess
import statistics

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIONS_REL = '_build/data/stations.json'
STATIONS = os.path.join(BASE, STATIONS_REL)


class DiffError(Exception):
    pass


def load_snapshot(spec):
    """A dataset from a path or a git ref. Returns (data, label)."""
    if os.path.exists(spec):
        with open(spec, encoding='utf-8') as f:
            return json.load(f), os.path.relpath(spec, BASE)
    ref = spec if ':' in spec else f'{spec}:{STATIONS_REL}'
    try:
        out = subprocess.run(['git', 'show', ref], cwd=BASE, capture_output=True,
                             text=True, check=True).stdout
    except subprocess.CalledProcessError:
        raise DiffError(f"Not a file and not a git ref: {spec}\n"
                        f"Try a commit sha, a tag, or HEAD~N.")
    try:
        return json.loads(out), ref
    except ValueError:
        raise DiffError(f"{ref} is not valid JSON.")


def routes(data):
    """{(station, terminal_code): journey} for every timed pair."""
    out = {}
    for s in data['stations']:
        for code, j in s['journeys'].items():
            if j.get('mins') is not None:
                out[(s['name'], code)] = j
    return out


def terminal_names(data):
    t = data.get('terminals', {})
    return {c: v['name'] if isinstance(v, dict) else str(v) for c, v in t.items()}


def compare(before, after, before_label, after_label):
    bt, at = terminal_names(before), terminal_names(after)
    if set(bt) != set(at):
        only_b, only_a = sorted(set(bt) - set(at)), sorted(set(at) - set(bt))
        raise DiffError(
            "The terminal set differs between snapshots, so this is a structural\n"
            "change rather than a timetable change and every route would look new.\n"
            + (f"  only in {before_label}: {', '.join(only_b)}\n" if only_b else "")
            + (f"  only in {after_label}: {', '.join(only_a)}\n" if only_a else "")
            + "Diff two snapshots that cover the same terminals.")

    rb, ra = routes(before), routes(after)
    sb = {s['name'] for s in before['stations']}
    sa = {s['name'] for s in after['stations']}

    movers = {'fastest': [], 'peak': []}
    unchanged = 0
    for key in sorted(rb.keys() & ra.keys()):
        name, code = key
        jb, ja = rb[key], ra[key]
        moved = False
        for measure, field in (('fastest', 'mins'), ('peak', 'typicalPeakMins')):
            b, a = jb.get(field), ja.get(field)
            if b is None or a is None or b == a:
                continue
            moved = True
            movers[measure].append({
                'station': name, 'terminal': at[code], 'code': code,
                'before': b, 'after': a, 'delta': a - b,
                'direct': ja.get('direct'),
                'tph': ja.get('peakTrainsPerHour'),
            })
        if not moved:
            unchanged += 1

    for v in movers.values():
        v.sort(key=lambda r: (-abs(r['delta']), r['station']))

    by_terminal = {}
    for m in movers['peak']:
        t = by_terminal.setdefault(m['code'], {'code': m['code'], 'name': m['terminal'],
                                               'faster': 0, 'slower': 0, 'deltas': []})
        t['faster' if m['delta'] < 0 else 'slower'] += 1
        t['deltas'].append(m['delta'])
    for t in by_terminal.values():
        t['median_delta'] = statistics.median(t['deltas'])
        del t['deltas']

    def meta(d, label):
        return {'label': label, 'lastReviewed': d.get('lastReviewed'),
                'sampleDays': d.get('sampleDays', []),
                'stations': len(d['stations']), 'routes': len(routes(d))}

    return {
        'before': meta(before, before_label),
        'after': meta(after, after_label),
        'summary': {
            'routes_compared': len(rb.keys() & ra.keys()),
            'unchanged': unchanged,
            'peak_faster': sum(1 for m in movers['peak'] if m['delta'] < 0),
            'peak_slower': sum(1 for m in movers['peak'] if m['delta'] > 0),
            'fastest_faster': sum(1 for m in movers['fastest'] if m['delta'] < 0),
            'fastest_slower': sum(1 for m in movers['fastest'] if m['delta'] > 0),
            'new_routes': len(ra.keys() - rb.keys()),
            'lost_routes': len(rb.keys() - ra.keys()),
            'new_stations': sorted(sa - sb),
            'lost_stations': sorted(sb - sa),
        },
        'movers': movers,
        'by_terminal': sorted(by_terminal.values(),
                              key=lambda t: (-t['median_delta'], t['name'])),
    }


def report(d, limit):
    b, a = d['before'], d['after']
    s = d['summary']
    print(f"\n  before  {b['label']}   reviewed {b['lastReviewed']}  "
          f"{b['stations']} stations, {b['routes']} routes")
    print(f"  after   {a['label']}   reviewed {a['lastReviewed']}  "
          f"{a['stations']} stations, {a['routes']} routes")
    print(f"\n  {s['routes_compared']} routes in both; {s['unchanged']} unchanged")
    print(f"  peak:     {s['peak_faster']:>4} faster  {s['peak_slower']:>4} slower")
    print(f"  fastest:  {s['fastest_faster']:>4} faster  {s['fastest_slower']:>4} slower")
    if s['new_routes'] or s['lost_routes']:
        print(f"  routes:   {s['new_routes']:>4} new     {s['lost_routes']:>4} lost")
    if s['new_stations']:
        print(f"  {len(s['new_stations'])} new stations: "
              f"{', '.join(s['new_stations'][:6])}"
              f"{' ...' if len(s['new_stations']) > 6 else ''}")
    if s['lost_stations']:
        print(f"  {len(s['lost_stations'])} stations gone: "
              f"{', '.join(s['lost_stations'][:6])}"
              f"{' ...' if len(s['lost_stations']) > 6 else ''}")

    for measure in ('peak', 'fastest'):
        rows = d['movers'][measure][:limit]
        if not rows:
            continue
        print(f"\n  biggest {measure} movers:")
        for m in rows:
            arrow = 'faster' if m['delta'] < 0 else 'slower'
            print(f"    {m['station']:<26} {m['terminal']:<17} "
                  f"{m['before']:>3} -> {m['after']:>3}  "
                  f"{m['delta']:+d} {arrow}")

    if d['by_terminal']:
        print("\n  by terminal (peak):")
        for t in d['by_terminal']:
            print(f"    {t['name']:<18} {t['faster']:>3} faster  {t['slower']:>3} slower  "
                  f"median {t['median_delta']:+g}")
    print()


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--before', required=True, help='git ref or path to the earlier dataset')
    p.add_argument('--after', default=STATIONS, help='path to the later dataset')
    p.add_argument('--json', help='write the structured diff here')
    p.add_argument('--limit', type=int, default=15, help='movers to print per measure')
    args = p.parse_args()

    try:
        before, bl = load_snapshot(args.before)
        after, al = load_snapshot(args.after)
        d = compare(before, after, bl, al)
    except DiffError as e:
        print(f"\nERROR: {e}\n", file=sys.stderr)
        return 1

    report(d, args.limit)
    if args.json:
        with open(args.json, 'w') as f:
            json.dump(d, f, indent=1)
        print(f"  wrote {os.path.relpath(args.json, BASE)}\n")
    return 0


if __name__ == '__main__':
    sys.exit(main())
