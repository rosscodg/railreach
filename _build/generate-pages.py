#!/usr/bin/env python3
"""Generate every RailReach page other than the homepage.

Outputs:
  /terminals/<slug>/   9 terminal pages
  /stations/<slug>/    one page per station
  /terminals/          terminal hub
  /stations/           station hub
  /about/              methodology + provenance
  /sitemap.xml         regenerated with a real lastmod
  /assets/js/*.js

Reads the canonical dataset at _build/data/stations.json and rewrites the
generated regions of index.html from it, so the homepage and the spoke pages
can no longer drift apart.

Run from anywhere:  python3 _build/generate-pages.py
"""

import os
import re
import json
import hashlib
import urllib.parse
import math
import datetime
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pagehash import content_hash          # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = "https://railreach.co.uk"

# BUILD_DATE is when the pages were last generated. It is NOT the right value
# for sitemap lastmod: stamping it on every URL tells search engines that all
# 590 pages changed whenever one stylesheet did. See page_lastmods().
BUILD_DATE = datetime.date.today().isoformat()

# REVIEW_DATE is when the journey times were last checked against timetables.
# It must NOT track the build: a CSS or copy change would otherwise claim a data
# review that never happened. Loaded from stations.json in main(); bump it there
# only when the data has actually been verified.
REVIEW_DATE = BUILD_DATE
GEO_SOURCE = 'unspecified'
GEO_UPDATED = 'unknown'
SAMPLE_DAYS = []
MAX_MINUTES = 90

# The dataset's own name and permanent identifier. DOI is loaded from
# stations.json in main() and is empty until a deposit exists; every use below
# degrades cleanly without one.
DATASET_TITLE = 'UK train journey times to London terminals'
DOI = ''
SOURCE_LABEL = ''
BASIS_LABEL = ''
METHOD_LABEL = ''

# ── Terminal metadata ──────────────────────────────────────────────────────
TERMINAL_META = {
    'KGX': {'slug': 'kings-cross', 'name': 'Kings Cross', 'operators': 'Great Northern, LNER, Hull Trains, Lumo',
            'region': 'Hertfordshire, Cambridgeshire and the East Coast Main Line'},
    'STP': {'slug': 'st-pancras', 'name': 'St Pancras', 'operators': 'Thameslink, East Midlands Railway, Southeastern high speed',
            'region': 'Bedfordshire, the Midlands and, via HS1, the Medway towns'},
    'WAT': {'slug': 'waterloo', 'name': 'Waterloo', 'operators': 'South Western Railway',
            'region': 'Surrey, Hampshire and the South West'},
    'PAD': {'slug': 'paddington', 'name': 'Paddington', 'operators': 'Great Western Railway, Elizabeth line',
            'region': 'the Thames Valley and the West'},
    'LBG': {'slug': 'london-bridge', 'name': 'London Bridge', 'operators': 'Southeastern, Southern, Thameslink',
            'region': 'South East London, Kent and Surrey'},
    'VIC': {'slug': 'victoria', 'name': 'Victoria', 'operators': 'Southeastern, Southern',
            'region': 'Kent, Sussex and the South Coast'},
    'LST': {'slug': 'liverpool-street', 'name': 'Liverpool Street', 'operators': 'Greater Anglia, Elizabeth line',
            'region': 'Essex, Hertfordshire and East Anglia'},
    'EUS': {'slug': 'euston', 'name': 'Euston', 'operators': 'Avanti West Coast, London Northwestern',
            'region': 'the West Coast Main Line, Buckinghamshire and the Midlands'},
    'MYB': {'slug': 'marylebone', 'name': 'Marylebone', 'operators': 'Chiltern Railways',
            'region': 'the Chilterns, Buckinghamshire and Oxfordshire'},
    'FST': {'slug': 'fenchurch-street', 'name': 'Fenchurch Street', 'operators': 'c2c',
            'region': 'East London and South Essex'},
    'MOG': {'slug': 'moorgate', 'name': 'Moorgate', 'operators': 'Great Northern',
            'region': 'the City, and the Hertford loop and Welwyn inner suburbs'},
}

# The 27 towns that had hand-built pages first. They keep prominent placement
# on the homepage and station hub; slugs for all stations come from the data.
FEATURED = [
    'Cambridge', 'Reading', 'Oxford', 'Brighton', 'Guildford', 'Woking',
    'St Albans City', 'Stevenage', 'Milton Keynes Central', 'Chelmsford',
    'Sevenoaks', 'Basingstoke', 'Winchester', 'Watford Junction', 'Swindon',
    'Colchester', 'Ipswich', 'Peterborough', 'Bedford', 'High Wycombe',
    'Tonbridge', 'Tunbridge Wells', 'Crawley', 'Bromley South', 'Richmond',
    'Slough', 'Maidenhead',
]

# Populated from the dataset in main(); every station gets a page.
STATION_SLUGS = {}


# ── Helpers ────────────────────────────────────────────────────────────────
def esc(s):
    return (s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
             .replace('"', '&quot;').replace("'", '&#39;'))


def json_esc(s):
    return json.dumps(s)[1:-1]



def fastest(j):
    """The fastest time, or None where no direct service exists."""
    return j.get('mins')


def has_time(j):
    return j.get('mins') is not None


def sorted_journeys_fn(journeys):
    """Journeys fastest first, with change-required ones last."""
    return sorted(journeys.items(),
                  key=lambda kv: (kv[1].get('mins') is None, kv[1].get('mins') or 0))


def time_cell(j):
    """A journey time for a table cell, or an honest note when there is none."""
    if not has_time(j):
        return '<span class="t-badge t-change">Change required</span>'
    cell = badge(j['mins'])
    if not j.get('direct') and j.get('changeAt'):
        cell += f'<span class="t-via">change at {esc(j["changeAt"])}</span>'
    return cell


def md_direct(j):
    """The fastest-direct column, in markdown."""
    if j.get('direct') and has_time(j):
        return 'same as fastest'
    d = j.get('directMins')
    return f'{d} min' if d is not None else 'no direct service'


def direct_cell(j):
    """The quickest service that does not require changing.

    Blank rather than repeated when the fastest journey is already direct: the
    same number twice in adjacent columns reads as an error.
    """
    if j.get('direct') and has_time(j):
        return '<span class="muted">same as fastest</span>'
    d = j.get('directMins')
    if d is None:
        return '<span class="muted">no direct service</span>'
    return f'{d} min'


def no_direct(j):
    """Reachable, but only by changing."""
    return has_time(j) and j.get('directMins') is None


def typical_cell(j):
    t = j.get('typicalPeakMins')
    if t is None:
        # Peak figures are measured on direct services. Printing "no peak
        # service" for a station that has no direct service at all reads as
        # "you cannot do this in the peak", which is not what we know: we have
        # not measured connections in the peak.
        if no_direct(j):
            return '<span class="muted">direct trains only</span>'
        return '<span class="muted">no peak service</span>'
    gap = t - j['mins']
    cls = ' class="gap-wide"' if gap >= 10 else ''
    return f'<span{cls}>{t} min</span>'


def frequency_cell(j):
    f = j.get('peakTrainsPerHour')
    if f:
        return f'{f}/hr'
    return ('<span class="muted">direct trains only</span>' if no_direct(j)
            else '<span class="muted">&ndash;</span>')


def band(mins):
    return 't-fast' if mins < 30 else 't-mid' if mins < 60 else 't-slow'


def ordinal(n):
    if 10 <= n % 100 <= 20:
        suffix = 'th'
    else:
        suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
    return f"{n}{suffix}"


def badge(mins):
    return f'<span class="t-badge {band(mins)}">{mins} min</span>'


def haversine(lat1, lng1, lat2, lng2):
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2)
    return R * 2 * math.asin(math.sqrt(a))


def faq_ld_from_html(faqs_html):
    items = []
    for m in re.finditer(r'<h3>(.*?)</h3>\s*<p>(.*?)</p>', faqs_html, re.DOTALL):
        items.append({
            "@type": "Question",
            "name": re.sub(r'<[^>]+>', '', m.group(1)),
            "acceptedAnswer": {"@type": "Answer", "text": re.sub(r'<[^>]+>', '', m.group(2))},
        })
    return json.dumps({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": items}, indent=0)


def breadcrumb_ld(trail):
    return json.dumps({
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": name, "item": SITE + path}
            for i, (name, path) in enumerate(trail)
        ],
    }, indent=0)



# ── GEO helpers ────────────────────────────────────────────────────────────
def key_facts(pairs):
    """A compact, dated fact block.

    Language models quote short attributable statements far more readily than
    prose, so the headline numbers are stated once, plainly, with a date.
    """
    rows = '\n'.join(f'<div class="fact"><dt>{k}</dt><dd>{v}</dd></div>' for k, v in pairs)
    return (f'<dl class="key-facts">\n{rows}\n'
            f'<div class="fact"><dt>Data reviewed</dt><dd>{REVIEW_DATE}</dd></div>\n</dl>')


def train_station_ld(name, lat, lng, description, url):
    return {
        "@context": "https://schema.org",
        "@type": "TrainStation",
        "name": name,
        "description": description,
        "url": url,
        "geo": {"@type": "GeoCoordinates", "latitude": lat, "longitude": lng},
        "containedInPlace": {"@type": "Country", "name": "United Kingdom"},
    }


def webpage_ld(name, description, url, about_name):
    return {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "name": name,
        "description": description,
        "url": url,
        "inLanguage": "en-GB",
        "dateModified": REVIEW_DATE,
        "isPartOf": {"@type": "WebSite", "name": "RailReach", "url": SITE + "/"},
        "about": {"@type": "Thing", "name": about_name},
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "isAccessibleForFree": True,
    }


def write_markdown(rel_dir, text):
    """Plain-text alternate.

    Files without YAML front matter are copied verbatim by Jekyll, so these
    are served as-is rather than rendered into HTML.
    """
    outdir = os.path.join(BASE, rel_dir)
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, 'index.md'), 'w') as f:
        f.write(text)


def london(name):
    """"London Waterloo", but "London Bridge" - not "London London Bridge".

    Ten of the eleven terminals read naturally with the city in front of them
    and one does not, which put "London London Bridge" on 1,195 pages,
    including inside FAQPage structured data.
    """
    return name if name.startswith('London') else f'London {name}'


def minutes(n):
    """A count of minutes, said in full.

    Differences read as bare numerals otherwise - "6 longer", "saving 31" -
    which is the sort of thing that reads like a template with the nouns
    knocked out.
    """
    # :g so a median of 5.0 reads "5 minutes" and one of 8.5 keeps its half.
    return f'{n:g} minute' + ('' if n == 1 else 's')


# ── Per-station prose ──────────────────────────────────────────────────────
# A station page used to say one unique sentence and then several hundred
# words that every other station page also said. Measured across a sample of
# 60 pages, 68% of each page's six-word sequences appeared on nearly every
# other page - the profile Google files under "crawled, currently not
# indexed".
#
# The fix is not to paraphrase the template into fake variety. It is to say
# more of what is already known and specific to this station: what the peak
# actually costs, where the change happens, and whether somewhere up the road
# is quicker. Each of these is a number a reader wants and the dataset holds.

def peak_reality(j, terminal_name):
    """What the headline figure means at eight in the morning.

    The fastest service of the day is rarely the one a commuter catches, and
    quoting it alone is the most misleading thing a journey-time site can do.

    peakServices is a three-day total while peakTrainsPerHour is a per-day
    rate, so the two are reported separately rather than divided into each
    other.
    """
    tp = j.get('typicalPeakMins')
    tph = j.get('peakTrainsPerHour')
    n = j.get('peakServices')
    if tp is None or not n:
        return ''
    gap = tp - j['mins']
    if gap > 0:
        lead = (f'That is the quickest train of the day. For a morning arrival the '
                f'median journey is <strong>{tp} minutes</strong>, {minutes(gap)} longer.')
    else:
        lead = (f'The morning peak holds up: the median peak journey into '
                f'{terminal_name} is also {tp} minutes.')
    freq = ''
    if tph:
        freq = (f' That median covers {n} services arriving at {terminal_name} '
                f'between 07:00 and 09:30 across three sampled weekdays, roughly '
                f'{tph:g} an hour.')
    return f'<p>{lead}{freq}</p>\n'


def interchange_note(j, station_name, terminal_name):
    """Name the change, and say what staying on a direct train costs.

    Quoting a one-change time without naming the interchange asks the reader
    to take an unverifiable number on trust, and hides the choice they might
    actually want to make.
    """
    if j.get('direct') or not j.get('changeAt'):
        return ''
    at = esc(j['changeAt'])
    direct = j.get('directMins')
    if direct and direct > j['mins']:
        return (f'<p>The quickest route changes at {at}. A direct train also runs '
                f'and takes {direct} minutes, so the change buys back '
                f'{minutes(direct - j["mins"])}.</p>\n')
    return (f'<p>No direct train runs from {station_name} to {london(terminal_name)}. '
            f'The quickest route changes at {at}.</p>\n')


LOCAL_KM = 20


def faster_nearby(station_name, sdata, stations, fastest_mins):
    """Whether a quicker station is worth the drive.

    The nearby list gives names and distances; this answers the question those
    names are standing in for. A negative answer is worth stating too - it is
    the reason to stay put.
    """
    better = []
    for s2 in stations:
        if s2['name'] == station_name:
            continue
        timed = [(c, j) for c, j in s2['journeys'].items()
                 if j.get('mins') is not None]
        if not timed:
            continue
        code, j = min(timed, key=lambda kv: kv[1]['mins'])
        if fastest_mins is not None and j['mins'] >= fastest_mins:
            continue
        d = haversine(sdata['lat'], sdata['lng'], s2['lat'], s2['lng'])
        if d <= LOCAL_KM:
            better.append((j['mins'], d, s2['name'], TERMINAL_META[code]['name']))
    if not better:
        if fastest_mins is None:
            return ''
        return (f'<p>Nothing within {LOCAL_KM} km of {station_name} reaches a London '
                f'terminal faster, so the {fastest_mins}-minute journey above is the '
                f'best available locally.</p>\n')
    better.sort()
    best, dist, name, term = better[0]
    slug = STATION_SLUGS.get(name)
    link = f'<a href="/stations/{slug}/">{esc(name)}</a>' if slug else esc(name)
    others = (f' It is one of {len(better)} stations within {LOCAL_KM} km that beat '
              f'{station_name}.' if len(better) > 1 else '')
    if fastest_mins is None:
        return (f'<p>The nearest station with a London service is {link}, '
                f'{dist:.0f} km away, reaching {london(term)} in {minutes(best)}.'
                f'{others}</p>\n')
    return (f'<p>{link} is quicker: {dist:.0f} km away and {best} minutes into '
            f'{london(term)}, saving {minutes(fastest_mins - best)} on the journey '
            f'above.{others}</p>\n')


def doi_url():
    """The DOI as a resolvable link, or empty when none is deposited."""
    return f'https://doi.org/{DOI}' if DOI else ''


def dataset_citation(italic=False):
    """The one citation string for the dataset.

    There were four of these, already drifting: two capitalisations of the
    title, one hardcoded year that would have outlived the data, and only one
    of them mentioning the licence. A licence that asks for attribution has to
    say what the attribution is, and say the same thing everywhere it says it.

    The DOI is the point of depositing at all - it resolves after the site
    moves or stops - so it leads the identifier when one exists.
    """
    title = f'<em>{DATASET_TITLE}</em>' if italic else DATASET_TITLE
    where = doi_url() or f'{SITE}/'
    return (f'RailReach ({REVIEW_DATE[:4]}). {title}. Dataset, reviewed '
            f'{REVIEW_DATE}. CC BY 4.0. {where}')


# ── Shared chrome ──────────────────────────────────────────────────────────
# Emitted at the foot of every page that draws a map, immediately before the
# scripts that use it. Kept synchronous and in document order: the init blocks
# below are inline, so they run during parsing and would not see a deferred
# Leaflet. Position, not defer, is what takes it off the critical path.
LEAFLET_JS = '<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>\n'

def head(title, desc, canonical, og_title, og_desc, map_h=None, leaflet=True, md=True):
    mapvar = f'\n<style>:root {{ --map-h: {map_h}; }}</style>' if map_h else ''
    md_tag = (f'\n<link rel="alternate" type="text/markdown" href="{canonical}index.md">'
              if md else '')
    # Only the stylesheet belongs in the head: the map container needs it to
    # paint. leaflet.js is 150KB of render-blocking third-party script that
    # nothing above the fold uses, so it is emitted at the foot instead, just
    # ahead of the code that calls it. See LEAFLET_JS.
    leaflet_tags = ('<link rel="preconnect" href="https://unpkg.com" crossorigin>\n'
                    '<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">\n') if leaflet else ''
    return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<meta name="description" content="{desc}">
<link rel="canonical" href="{canonical}">{md_tag}
<meta property="og:type" content="website">
<meta property="og:url" content="{canonical}">
<meta property="og:title" content="{og_title}">
<meta property="og:description" content="{og_desc}">
<meta property="og:site_name" content="RailReach">
<meta property="og:image" content="{SITE}/og-image.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="{SITE}/og-image.png">
<meta name="theme-color" content="#1e293b">
<link rel="icon" href="/favicon.ico" sizes="32x32">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="manifest" href="/manifest.json">
<script async src="https://www.googletagmanager.com/gtag/js?id=G-HKGQBJT0D3"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments)}}gtag('js',new Date());gtag('config','G-HKGQBJT0D3');</script>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600&display=swap" rel="stylesheet">
{leaflet_tags}<link rel="stylesheet" href="/assets/css/shared.css">{mapvar}
</head>'''


def site_header(active=''):
    def cur(key):
        return ' aria-current="page"' if key == active else ''
    return f'''<a class="skip-link" href="#content">Skip to content</a>
<header class="site-header">
<a class="brand" href="/">Rail<span>Reach</span></a>
<nav class="site-nav" aria-label="Primary">
<a href="/terminals/"{cur('terminals')}>Terminals</a>
<a href="/stations/"{cur('stations')}>Stations</a>
<a href="/about/"{cur('about')}>About the data</a>
</nav>
</header>'''


def crumbs(trail):
    """trail: list of (name, href-or-None); the last item is the current page."""
    parts = [f'<li><a href="{href}">{name}</a></li>' if href else f'<li>{name}</li>'
             for name, href in trail]
    return ('<nav class="crumb-bar" aria-label="Breadcrumb"><ol class="breadcrumb">'
            + ''.join(parts) + '</ol></nav>')


def legend(extra=''):
    # Okabe-Ito. The old green/amber/red collapsed under deuteranopia (green vs
    # red: RGB distance 244 normal, 44 simulated). This set tests at 69 worst
    # case across deuteranopia, protanopia and tritanopia.
    return f'''<div class="legend">
<p class="legend-title">Journey Time</p>
<div class="legend-item"><div class="legend-dot" style="background:#0072B2"></div> <span class="legend-long">Under 30 min</span><span class="legend-short">&lt;30</span></div>
<div class="legend-item"><div class="legend-dot" style="background:#E69F00"></div> <span class="legend-long">30 to 60 min</span><span class="legend-short">30–60</span></div>
<div class="legend-item"><div class="legend-dot" style="background:#D55E00"></div> <span class="legend-long">60 to 90 min</span><span class="legend-short">60–90</span></div>
{extra}<div class="legend-item"><div class="legend-dot" style="background:#111827"></div> <span class="legend-long">London Terminal</span><span class="legend-short">Terminal</span></div>
</div>'''


# The banner at the foot of the map is data, not markup buried in this file.
# _build/data/promos.json holds every banner that has run, exactly one marked
# active, so retiring an advertiser preserves their copy and styling and
# reinstating one is a two-boolean change rather than an exercise in reading
# git history.
PROMOS_PATH = os.path.join(BASE, '_build', 'data', 'promos.json')


def build_promo():
    with open(PROMOS_PATH) as f:
        promos = json.load(f)['promos']
    live = [p for p in promos if p.get('active')]
    if len(live) != 1:
        raise SystemExit(
            "ERROR: {} has {} active promos, expected exactly 1. Refusing to "
            "guess which banner should be published.".format(PROMOS_PATH, len(live)))
    p = live[0]

    if p['variant'] == 'promo-jmi':
        r = p['rating']
        inner = (
            '<div class="promo-brand">\n'
            '<img class="promo-mark" src="{}" alt="{}" width="115" height="23" loading="lazy">\n'
            '<div class="promo-trust"><img class="promo-stars" src="{}" alt="" '
            'width="108" height="20" loading="lazy">'
            '<span class="sr-only">{}</span>'
            '<span class="promo-tp-name" aria-hidden="true">{}</span></div>\n'
            '</div>\n'
            '<div class="promo-body">\n'
            '<div class="promo-headline">{}<span>{}</span>{}</div>\n'
            '<div class="promo-sub">{}</div>\n'
            '</div>\n'
            '<div class="promo-cta">{}</div>'
        ).format(p['wordmark'], esc(p['wordmarkAlt']), r['image'], esc(r['spokenAs']),
                 esc(r['source']), esc(p['headline']), esc(p['headlineEmphasis']),
                 esc(p['headlineTail']), esc(p['sub']), esc(p['cta']))
    else:
        inner = (
            '<div class="promo-logo">{}<span>{}</span></div>\n'
            '<div class="promo-body">\n'
            '<div class="promo-headline">{}</div>\n'
            '<div class="promo-sub">{}</div>\n'
            '</div>\n'
            '<div class="promo-cta">{}</div>'
        ).format(esc(p['logoText']), esc(p['logoSub']), esc(p['headline']),
                 p['sub'], esc(p['cta']))

    # A bare & in an attribute is invalid HTML, so escape whatever the data holds.
    href = p['href'].replace('&amp;', '&').replace('&', '&amp;')
    return ('<div id="promo-banner">\n'
            '<a id="promo-slot-1" href="{}" target="_blank" rel="{}"\n'
            '   aria-label="{}">\n'
            '<div class="{}">\n{}\n</div>\n</a>\n</div>').format(
                href, p['rel'], esc(p['ariaLabel']), p['variant'], inner)


PROMO = None   # populated by main(), before any page is written

# Station named in the correction link, set per page while generating.
REPORT_SUBJECT = ''


def data_note():
    """The provenance line shown on every page.

    A function, not a module-level constant. As a constant its f-string was
    evaluated at import time, when REVIEW_DATE still holds its BUILD_DATE
    default, so every page claimed the timetable was reviewed on the day the
    site was last generated. That went unnoticed while the two dates happened
    to coincide. main() sets REVIEW_DATE from the dataset, so this must not be
    read until after that.
    """
    return ('<div class="data-note"><strong>Data:</strong> journey times are the fastest typical weekday '
            'service on each route, computed from Darwin Timetable Files published by the '
            'Rail Delivery Group under the Open Government Licence. '
            'They exclude engineering works and disruption, and are not live departure times. '
            f'Last reviewed {REVIEW_DATE}. <a href="/about/">Read the full methodology &rarr;</a>'
            f'{_report_link()}</div>')


def _report_link():
    """Route to the correction form, carrying the station where we know it.

    Set by generate_station_page so the reader does not have to retype what
    the page is already about.
    """
    if not REPORT_SUBJECT:
        return ''
    return (' <a href="/about/?station=' + urllib.parse.quote(REPORT_SUBJECT) +
            '#corrections">Report a correction &rarr;</a>')


def site_footer(total):
    return f'''<footer class="site-footer">
<div class="wrap">
<div>
<p><strong>RailReach</strong>: free UK train commute time data.</p>
<p>Journey times from {total} stations to {len(TERMINAL_META)} London terminals, computed from Darwin Timetable Files published by the Rail Delivery Group.</p>
</div>
<div class="footer-links">
<a href="/">Map</a>
<a href="/terminals/">Terminals</a>
<a href="/stations/">Stations</a>
<a href="/about/">About the data</a>
</div>
</div>
</footer>
<script>if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js');</script>
</body></html>'''


# ── Data source ────────────────────────────────────────────────────────────
DATA_PATH = os.path.join(BASE, '_build', 'data', 'stations.json')


def load_data():
    """Load the canonical dataset.

    This replaces the old approach of regex-scraping index.html by hardcoded
    line numbers, which silently produced a stations-data.js full of HTML.
    """
    with open(DATA_PATH) as f:
        data = json.load(f)
    terminals = data['terminals']
    stations = data['stations']
    for s in stations:
        assert s['journeys'], f"{s['name']} has no journeys"
    return terminals, stations


def js_data_block(terminals, stations):
    """Render the dataset as the JS both index.html and spoke pages consume."""
    tlines = ',\n'.join(
        f'  {code}: {{ name: "{t["name"]}", lat: {t["lat"]}, lng: {t["lng"]} }}'
        for code, t in terminals.items())

    slines = []
    for s in stations:
        pub = {c: v for c, v in s['journeys'].items() if v.get('mins') is not None}
        j = ', '.join(
            f'{c}: {{ mins: {v["mins"]}, direct: {str(v["direct"]).lower()}'
            # Only carried when the quickest way needs a change, so the payload
            # does not repeat the headline for the majority that are direct.
            # The direct time is carried whenever one exists, even when it is
            # the same as the headline, because the direct-only view needs it
            # for every station rather than only the ones a change beats.
            + (f', dm: {v["directMins"]}' if v.get('directMins') is not None
               and v['directMins'] != v['mins'] else '')
            # Explicit, rather than inferred from a missing dm: "no direct
            # service" and "direct exists but is slower" need different words.
            + (', nd: 1' if v.get('directMins') is None else '')
            + (f', at: "{json_esc(v["changeAt"])}"' if not v['direct'] and v.get('changeAt') else '')
            + (f', typical: {v["typicalPeakMins"]}' if v.get('typicalPeakMins') else '')
            + (f', tph: {v["peakTrainsPerHour"]}' if v.get('peakTrainsPerHour') else '')
            + ' }'
            for c, v in sorted(pub.items(), key=lambda kv: kv[1]['mins']))
        slines.append(f'  {{ name: "{s["name"]}", lat: {s["lat"]}, lng: {s["lng"]}, '
                      f'slug: "{s["slug"]}", journeys: {{ {j} }} }}')

    return ('const TERMINALS = {\n' + tlines + '\n};\n\nconst STATIONS = [\n'
            + ',\n'.join(slines) + '\n];')


def replace_marked(html, tag, replacement, comment='html'):
    open_m, close_m = (f'<!-- GEN:{tag} -->', f'<!-- /GEN:{tag} -->') if comment == 'html' \
        else (f'/* GEN:{tag} */', f'/* /GEN:{tag} */')
    pattern = re.escape(open_m) + r'.*?' + re.escape(close_m)
    out, n = re.subn(pattern, open_m + '\n' + replacement + '\n' + close_m, html, count=1, flags=re.DOTALL)
    assert n == 1, f"marker '{tag}' not found in index.html"
    return out


MAP_CORE_JS = """// Deprecated: superseded by map-ui.js. Kept as a thin shim so that any page
// still held in an older service-worker cache continues to work.
function getColor(mins) { return window.RR ? RR.colour(mins) : '#0072B2'; }

function initMap(lat, lng, zoom) {
  if (window.RR) return RR.createMap('map', { center: [lat, lng], zoom: zoom });
  var map = L.map('map').setView([lat, lng], zoom);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '&copy; OpenStreetMap contributors', maxZoom: 18
  }).addTo(map);
  return map;
}

function createTerminalMarker(map, lat, lng, popupHtml) {
  return RR.terminalMarker(map, lat, lng, popupHtml);
}

function createStationMarker(map, lat, lng, mins, popupHtml) {
  return RR.stationMarker(map, { lat: lat, lng: lng, name: '' }, mins, popupHtml);
}
"""


def write_shared_js(data_js):
    os.makedirs(os.path.join(BASE, 'assets', 'js'), exist_ok=True)
    for name, content in (('stations-data.js', data_js + '\n'), ('map-core.js', MAP_CORE_JS)):
        path = os.path.join(BASE, 'assets', 'js', name)
        with open(path, 'w') as f:
            f.write(content)
        print(f"  wrote assets/js/{name}")




# ── Asset versioning ───────────────────────────────────────────────────────
# GitHub Pages serves every file with max-age=600 and gives us no control over
# that header. Without a version in the URL a returning visitor can hold the
# previous JS or CSS for up to ten minutes after a deploy while already having
# the new HTML, so fresh markup runs against stale script. Stamping each URL
# with a hash of that file's own contents makes a changed asset a different
# URL, which is fetched immediately, while an unchanged one keeps its URL and
# stays cached.
#
# A query string rather than a hashed filename, deliberately: the file keeps
# its real name on disk, so HTML cached from an earlier build still requests a
# URL that exists and gets the current file, instead of 404ing on a hashed
# filename that has since been replaced.
ASSET_VERSIONS = {}

# Every asset the pages reference. Two are generated during this run, so they
# are hashed from the exact bytes about to be written rather than from whatever
# the previous build happened to leave on disk.
VERSIONED_ASSETS = ('assets/css/shared.css', 'assets/js/map-ui.js',
                    'assets/js/home-map.js', 'assets/js/stations-data.js',
                    'assets/js/map-core.js', 'assets/img/just-move-in-white.svg', 'assets/img/trustpilot-stars.svg')


def compute_asset_versions(data_js):
    generated = {
        'assets/js/stations-data.js': (data_js + '\n').encode(),
        'assets/js/map-core.js': MAP_CORE_JS.encode(),
    }
    for rel in VERSIONED_ASSETS:
        blob = generated.get(rel)
        if blob is None:
            with open(os.path.join(BASE, rel), 'rb') as f:
                blob = f.read()
        ASSET_VERSIONS['/' + rel] = hashlib.sha256(blob).hexdigest()[:8]


ASSET_REF = re.compile(r'(/assets/(?:js|css|img)/[A-Za-z0-9._-]+)(\?v=[0-9a-f]+)?')


def stamp_assets(html):
    """Rewrite every /assets/ reference to carry its content hash.

    Applied at write time rather than in each template, so a reference added
    later cannot quietly miss out. Matching an existing ?v= makes it
    idempotent: index.html is both source and output, so it gets re-stamped in
    place on every build rather than accumulating versions.
    """
    def sub(m):
        path = m.group(1)
        v = ASSET_VERSIONS.get(path)
        return f'{path}?v={v}' if v else path
    return ASSET_REF.sub(sub, html)


def write_html(path, html):
    """Single writer for every generated page, so stamping is unmissable."""
    with open(path, 'w') as f:
        f.write(stamp_assets(html))


# ── Timetable currency ─────────────────────────────────────────────────────
# National Rail changes its timetable twice a year: conventionally the second
# Sunday of December and the third Sunday of May. Dates are computed rather
# than hardcoded so this does not quietly rot. They are the published pattern,
# not a guarantee - confirm against National Rail before a refresh.
def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)   # first Sunday
    return d + datetime.timedelta(weeks=n - 1)


def timetable_changes(around_year):
    dates = []
    for y in (around_year - 1, around_year, around_year + 1):
        dates.append(_nth_sunday(y, 5, 3))    # May change
        dates.append(_nth_sunday(y, 12, 2))   # December change
    return sorted(dates)


def check_timetable_currency(review_date):
    """Warn if the data predates the timetable currently in force.

    The site stamps 'Data reviewed' and schema dateModified on all 358 pages.
    If the underlying times predate a timetable change, those dates assert a
    currency the data does not have, so say so loudly at build time.
    """
    today = datetime.date.today()
    review = datetime.date.fromisoformat(review_date)
    changes = timetable_changes(today.year)
    in_force = max((d for d in changes if d <= today), default=None)
    upcoming = min((d for d in changes if d > today), default=None)

    if in_force and review < in_force:
        print("")
        print("  " + "!" * 68)
        print(f"  ! TIMETABLE CHANGED on {in_force} - data was last reviewed {review}")
        print("  ! The site will claim a freshness the journey times do not have.")
        print("  ! Re-check the times, then bump lastReviewed in")
        print("  ! _build/data/stations.json. See _build/REFRESH.md")
        print("  " + "!" * 68)
        print("")
    else:
        days = (upcoming - today).days if upcoming else None
        print(f"  data reviewed {review}; timetable in force since {in_force}")
        if upcoming:
            print(f"  next timetable change {upcoming} ({days} days) - refresh due then")



def check_prose_figures(stations):
    """Check every journey time quoted in homepage prose against the dataset.

    Written when that prose was hand-maintained and a refresh left it stale.
    sync_index() now regenerates it, so this no longer guards against human
    drift - it guards against the generator, which is a narrower job but not
    an empty one: it is the only thing that would notice sync_index writing a
    figure the dataset does not support.

    Verified to fail by corrupting the dataset and watching it report the
    disagreement, which is the only way left to make it fire.
    """
    path = os.path.join(BASE, 'index.html')
    with open(path) as f:
        html = f.read()

    # Ignore the regions the generator rewrites, and all script blocks.
    for tag in ('lede', 'terminal-cards', 'station-cards', 'data-table'):
        html = re.sub(r'<!-- GEN:%s -->.*?<!-- /GEN:%s -->' % (tag, tag), '', html, flags=re.DOTALL)
    html = re.sub(r'/\* GEN:map-data \*/.*?/\* /GEN:map-data \*/', '', html, flags=re.DOTALL)
    html = re.sub(r'<script.*?</script>', '', html, flags=re.DOTALL)

    # The prose is terminal-specific ("From Victoria: Sevenoaks (30 min)"),
    # so a figure is correct if it matches the time to ANY terminal that
    # station serves. Comparing only against the fastest cries wolf.
    valid = {}
    for s in stations:
        valid[s['name']] = set(j['mins'] for j in s['journeys'].values()
                               if j.get('mins') is not None)

    checked = 0
    mismatches = []
    # Match on the figure, then take the LONGEST station name that ends where
    # it starts. A non-greedy name pattern finds the shortest one instead, and
    # "&" was not even in its character class, so "Hayes & Harlington (16 min)"
    # was read as Harlington - a different station 40 miles away in
    # Bedfordshire - and reported as a 30-minute error on a correct page. A
    # check that cries wolf is worse than no check: it trains you to skip the
    # build output.
    # The page is escaped and the station names are not, so "Hayes &amp;
    # Harlington" never matches "Hayes & Harlington". Unescaping is what makes
    # the 11 ampersand stations checkable at all; without it they are silently
    # skipped, which is how this check reported success on a figure it had
    # never looked at.
    html = html.replace('&amp;', '&').replace('&#38;', '&')

    # Per-terminal times, so "(5 min to St Pancras)" can be checked against
    # St Pancras rather than against every terminal the station serves.
    per_term = {}
    for s2 in stations:
        per_term[s2['name']] = {TERMINAL_META[c]['name']: j['mins']
                                for c, j in s2['journeys'].items()
                                if j.get('mins') is not None}

    # Two forms are in use: "Stevenage (20 min)" and "Kentish Town (5 min to
    # St Pancras)". Only the first was ever matched, so the whole 30-minute
    # FAQ - the most specific prose on the homepage, naming both a time and a
    # terminal - was never checked, and the check reported success without
    # having looked at it.
    by_length = sorted(valid, key=len, reverse=True)
    for m in re.finditer(r'\((\d+) min(?: to ([A-Za-z\'\- ]+?))?\)', html):
        before = html[:m.start()].rstrip()
        name = next((n for n in by_length if before.endswith(n)), None)
        if name is None:
            continue
        mins, term = int(m.group(1)), m.group(2)
        checked += 1
        if term:
            term = term.strip()
            actual = per_term[name].get(term)
            if actual is None:
                mismatches.append((f'{name} to {term}', mins,
                                   ['no service in the data']))
            elif actual != mins:
                mismatches.append((f'{name} to {term}', mins, [actual]))
        elif mins not in valid[name]:
            mismatches.append((name, mins, sorted(valid[name])))

    if mismatches:
        print(f"  WARNING: {len(mismatches)} quoted figure(s) disagree with the data:")
        for name, quoted, actual in mismatches[:12]:
            print(f"    index.html says {name} ({quoted} min); data has {actual}")
        print("    sync_index() writes this prose, so a disagreement here is a")
        print("    generator bug, not a stale edit. Do not patch index.html by hand.")
    else:
        print(f"  {checked} journey times quoted in prose all agree with the data")


# ── Discovery ──────────────────────────────────────────────────────────────
# Mirrors RR.discoveries in assets/js/map-ui.js. Ranked by absolute journey
# time, not minutes per kilometre: that metric rewards being on a fast line,
# and a good ratio is no comfort if the trip still takes 70 minutes.
# Deliberately no "well known" exclusion list. Filtering out promoted towns
# and major cities assumed knowledge we have no basis for: plenty of people
# have no idea where Reading is, still less that it is 23 minutes from
# Paddington. The only exclusions left are places you cannot live in, which is
# a category judgement rather than a guess about the reader.
NOT_A_PLACE_TO_LIVE = {
    'Gatwick Airport', 'Stansted Airport', 'Luton Airport Parkway',
    'Birmingham International', 'Denham Golf Club',
}

CENTRAL = (51.5074, -0.1278)   # Charing Cross
MIN_KM_FROM_LONDON = 20        # inside this ring it is London, not a relocation
MIN_KM_APART = 8               # spread results rather than list one line's stops


def discoveries(stations, code, max_mins, limit=6, exclude=None):
    candidates = []
    for s in stations:
        if s['name'] == exclude or s['name'] in NOT_A_PLACE_TO_LIVE:
            continue
        j = s['journeys'].get(code)
        if not j or j.get('mins') is None or j['mins'] > max_mins:
            continue
        if haversine(CENTRAL[0], CENTRAL[1], s['lat'], s['lng']) < MIN_KM_FROM_LONDON:
            continue
        candidates.append(s)

    candidates.sort(key=lambda s: s['journeys'][code]['mins'])
    picked, coords = [], []
    for s in candidates:
        if len(picked) >= limit:
            break
        if any(haversine(c[0], c[1], s['lat'], s['lng']) < MIN_KM_APART for c in coords):
            continue
        coords.append((s['lat'], s['lng']))
        picked.append(s)
    return picked


def discovery_band(mins):
    """Round a journey time up to a band that reads naturally in a sentence."""
    import math as _m
    return max(30, int(_m.ceil(mins / 15.0) * 15))


# ── Terminal pages ─────────────────────────────────────────────────────────
def generate_terminal_page(code, terminals, stations, total):
    global REPORT_SUBJECT
    REPORT_SUBJECT = ''
    meta = TERMINAL_META[code]
    slug, name, operators = meta['slug'], meta['name'], meta['operators']
    t = terminals[code]

    serving = sorted(
        ((s['name'], s['journeys'][code]['mins'], s['journeys'][code]['direct'],
          s['journeys'][code])
         for s in stations if code in s['journeys']
         and s['journeys'][code].get('mins') is not None
         and s['journeys'][code]['mins'] <= 90),
        key=lambda x: x[1])
    count = len(serving)
    top3 = ', '.join(f"{n} ({m} min)" for n, m, _, _ in serving[:3])
    top5 = ', '.join(n for n, _, _, _ in serving[:5])
    under30 = [n for n, m, _, _ in serving if m < 30]
    under30_names = ', '.join(under30[:6]) if under30 else 'none within 30 minutes'
    fastest = serving[0]
    direct_count = sum(1 for _, _, d, _ in serving if d)

    row_parts = []
    for st_name, st_mins, st_direct, st_j in serving:
        # NOTE: do not name these `slug`/`m` — `slug` is this terminal's own
        # slug and is used below to pick the output directory.
        st_slug = STATION_SLUGS.get(st_name)
        cell = (f'<a href="/stations/{st_slug}/">{esc(st_name)}</a>'
                if st_slug else esc(st_name))
        row_parts.append(f'<tr><td>{cell}</td><td>{time_cell(st_j)}</td>'
                         f'<td>{direct_cell(st_j)}</td>'
                         f'<td>{typical_cell(st_j)}</td>'
                         f'<td>{frequency_cell(st_j)}</td></tr>')
    rows = '\n'.join(row_parts)

    terminal_nav = '\n'.join(
        f'<a class="current" href="/terminals/{m2["slug"]}/">{m2["name"]}</a>' if c2 == code
        else f'<a href="/terminals/{m2["slug"]}/">{m2["name"]}</a>'
        for c2, m2 in TERMINAL_META.items())

    breadth = ("offers unusually broad commuter coverage" if count >= 45
               else "serves a focused commuter corridor")

    faqs_html = f"""<h3>What is the fastest train to {london(name)}?</h3>
<p>The fastest connection is from {fastest[0]}, at {fastest[1]} minutes{" on a direct service" if fastest[2] else ", with one change"}. Services into {name} are operated by {operators}.</p>
<h3>Which commuter towns are within 30 minutes of {name}?</h3>
<p>{len(under30)} stations reach {name} in under 30 minutes, including {under30_names}. These are the shortest commutes available into this terminal.</p>
<h3>How many stations connect to {name}?</h3>
<p>{count} stations have a service to {london(name)} within 90 minutes, and {direct_count} of those are direct trains with no change required.</p>
<h3>What areas does {name} serve?</h3>
<p>{london(name)} primarily serves {meta['region']}. Key commuter destinations on this network include {top5}.</p>
<h3>Is {name} a good terminal to commute into?</h3>
<p>With {count} stations inside 90 minutes and {direct_count} direct services, {name} {breadth}. The quickest option is {fastest[0]} at {fastest[1]} minutes.</p>"""

    page_url = f"{SITE}/terminals/{slug}/"
    page_desc = (f"{count} stations reach {london(name)} within 90 minutes, "
                 f"{direct_count} of them directly. Fastest: {fastest[0]} at {fastest[1]} minutes.")
    ld = json.dumps([
        json.loads(breadcrumb_ld([("RailReach", "/"), ("Terminals", "/terminals/"),
                                  (f"{name} train times", f"/terminals/{slug}/")])),
        webpage_ld(f"{london(name)} train times", page_desc, page_url,
                   f"Train journey times to {london(name)}"),
        train_station_ld(f"{london(name)}", t['lat'], t['lng'], page_desc, page_url),
        json.loads(faq_ld_from_html(faqs_html)),
    ], indent=0)

    facts = key_facts([
        ("Stations within 90 minutes", str(count)),
        ("Direct services", f"{direct_count} of {count}"),
        ("Stations under 30 minutes", str(len(under30))),
        ("Fastest station", f"{fastest[0]}, {fastest[1]} minutes"),
        ("Operators", operators),
        ("Source", "Darwin Timetable Files (Rail Delivery Group), Open Government Licence v3.0"),
    ])

    body = f'''<body>
{site_header('terminals')}
{crumbs([("RailReach", "/"), ("Terminals", "/terminals/"), (f"{name} train times", None)])}
<div class="map-shell" role="region" aria-label="Map of train journey times to {london(name)}">
<a class="skip-map" href="#all-stations">Skip the map and read the journey times as a table</a>
<div id="map"></div>
{legend()}
<div class="station-count" id="station-count"></div>
{PROMO}
</div><!-- /.map-shell -->

<main id="content" class="page-content">
<div class="wrap">
<h1>Train journey times to {london(name)}</h1>
<p class="lede">{count} stations reach {london(name)} within 90 minutes, {direct_count} of them on a direct train. Services are operated by {operators}. The fastest commute is from {fastest[0]} at {fastest[1]} minutes.</p>
{facts}

<h2 id="all-stations">Every station to {name}</h2>
<p class="section-note">Sorted fastest first. Times are the quickest typical weekday service.</p>
<div class="table-scroll">
<table>
<caption>Journey times from {count} stations to {london(name)}</caption>
<thead><tr><th>Station</th><th>Fastest</th><th>Fastest direct</th><th>Typical peak</th><th>Peak trains</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>
</div>

<h2>Frequently asked questions</h2>
{faqs_html}

<h2>Other London terminals</h2>
<p>Compare journey times into each of the nine London main line termini.</p>
<div class="terminal-nav">{terminal_nav}</div>

{data_note()}
</div>
</main>

<script type="application/ld+json">{ld}</script>

{LEAFLET_JS}<script src="/assets/js/stations-data.js"></script>
<script src="/assets/js/map-ui.js"></script>
<script>
const code='{code}';
const t=TERMINALS[code];
const map=RR.createMap('map');
const pts=[[t.lat,t.lng]];
RR.terminalMarker(map,t.lat,t.lng,'<strong>'+RR.london(t.name)+'</strong><br>London terminal');
let count=0;
STATIONS.forEach(function(s){{
  const j=s.journeys[code];
  if(j&&j.mins<=90){{
    RR.stationMarker(map,s,j.mins,RR.stationPopup(s,t.name,j));
    pts.push([s.lat,s.lng]);
    count++;
  }}
}});
document.getElementById('station-count').textContent=count+' stations within 90 min of '+t.name;
RR.fit(map,pts,{{animate:false}});
</script>
{site_footer(total)}'''

    html = head(
        title=f"{london(name)} Train Times &amp; Journey Map | RailReach",
        desc=f"Train journey times to {london(name)} from {count} stations: {top3}. Interactive map, direct and indirect routes, 2026 timetable data.",
        canonical=f"{SITE}/terminals/{slug}/",
        og_title=f"{name} Train Times | RailReach",
        og_desc=f"Journey times to {london(name)} from {count} stations, mapped and ranked.",
        map_h="56vh",
    ) + '\n' + body

    outdir = os.path.join(BASE, 'terminals', slug)
    os.makedirs(outdir, exist_ok=True)
    write_html(os.path.join(outdir, 'index.html'), html)

    md_rows = '\n'.join(
        f"| {n} | {m} min{'' if j.get('direct') else ' (change at ' + str(j.get('changeAt')) + ')'} | "
        f"{md_direct(j)} | {j.get('typicalPeakMins') or '-'} | "
        f"{j.get('peakTrainsPerHour') or '-'} |"
        for n, m, d, j in serving)
    md_faq = re.sub(r'<h3>(.*?)</h3>\s*<p>(.*?)</p>',
                    lambda mm: f"### {re.sub(r'<[^>]+>', '', mm.group(1))}\n\n"
                               f"{re.sub(r'<[^>]+>', '', mm.group(2))}\n",
                    faqs_html, flags=re.DOTALL)
    write_markdown(f'terminals/{slug}', f'''# Train journey times to {london(name)}

{count} stations reach {london(name)} within 90 minutes, {direct_count} of them on a
direct train. Services are operated by {operators}.

- Stations within 90 minutes: {count}
- Direct services: {direct_count} of {count}
- Stations under 30 minutes: {len(under30)}
- Fastest station: {fastest[0]} - {fastest[1]} minutes
- Operators: {operators}
- Source: Darwin Timetable Files (Rail Delivery Group), Open Government Licence v3.0
- Data reviewed: {REVIEW_DATE}

## Every station to {name}

| Station | Fastest | Fastest direct | Typical peak | Peak trains/hr |
| --- | --- | --- | --- |
{md_rows}

## Frequently asked questions

{md_faq}
## About this data

Fastest is the quickest scheduled weekday service; typical peak is the median of
services arriving at the London terminal between 07:00 and 09:30. Computed from
Darwin Timetable Files published by the Rail Delivery Group under the Open
Government Licence. Not live times, and they exclude disruption and engineering
work. Full methodology: {SITE}/about/

Source: RailReach - {page_url}
Licence: CC BY 4.0. Please attribute RailReach and link to {SITE}/
''')
    return count


# ── Station pages ──────────────────────────────────────────────────────────
def generate_station_page(station_name, slug, terminals, stations, total):
    global REPORT_SUBJECT
    REPORT_SUBJECT = station_name
    sdata = next((s for s in stations if s['name'] == station_name), None)
    if not sdata:
        print(f"  WARNING: station '{station_name}' not in data")
        return None

    sorted_journeys = sorted_journeys_list = sorted_journeys_fn(sdata['journeys'])
    timed = [(c, j) for c, j in sorted_journeys if j.get('mins') is not None]
    if not timed:
        # No direct service to any terminal we track. These are real stations
        # with real demand - Henley-on-Thames, Marlow, Windsor - reached by
        # changing at a junction. Say so honestly rather than leaving a stale
        # page on disk, which is what happened the first time this ran.
        return generate_indirect_station_page(station_name, slug, sdata,
                                              sorted_journeys, terminals, stations, total)
    fastest_code, fastest_j = timed[0]

    # Where the quickest terminal runs nothing in the morning peak, say so and
    # name the one a commuter can actually use. Welham Green is 38 minutes to
    # Kings Cross against 39 to Moorgate, but has no peak train to Kings Cross.
    peak_options = [(c, j) for c, j in timed if j.get('peakTrainsPerHour')]
    commuter_code, commuter_j = (peak_options[0] if peak_options else (None, None))
    peak_caveat = ''
    if commuter_code and commuter_code != fastest_code and not fastest_j.get('peakTrainsPerHour'):
        peak_caveat = (' That route runs no train during the morning peak, so the practical '
                       f'commute is {TERMINAL_META[commuter_code]["name"]} in '
                       f'{commuter_j["mins"]} minutes, with '
                       f'{commuter_j["peakTrainsPerHour"]} trains an hour.')
    fastest_name = TERMINAL_META[fastest_code]['name']
    n_terms = len(sorted_journeys)
    plural = 's' if n_terms > 1 else ''
    times_desc = ', '.join(f"{TERMINAL_META[c]['name']} ({j['mins']} min)" for c, j in timed[:3])
    terminal_list = ', '.join(TERMINAL_META[c]['name'] for c, _ in sorted_journeys)
    direct_terminals = [TERMINAL_META[c]['name'] for c, j in timed if j['direct']]
    direct_text = ', '.join(direct_terminals) if direct_terminals else 'none; all routes require a change'

    dists = sorted(
        ((s2['name'], haversine(sdata['lat'], sdata['lng'], s2['lat'], s2['lng']), s2)
         for s2 in stations if s2['name'] != station_name),
        key=lambda x: x[1])[:6]

    nearby_cards = []
    for nb_name, nb_dist, nb_data in dists:
        nb_slug = STATION_SLUGS.get(nb_name)
        meta = f'{nb_dist:.0f} km away'
        if nb_data['journeys']:
            nb_timed = [j for j in nb_data['journeys'].values() if j.get('mins') is not None]
            nb_fast = min(nb_timed, key=lambda j: j['mins']) if nb_timed else None
            if nb_fast:
                meta = f'{badge(nb_fast["mins"])} fastest to London &middot; {nb_dist:.0f} km away'
        if nb_slug:
            nearby_cards.append(f'<li><a class="card" href="/stations/{nb_slug}/">'
                                f'<span class="card-title">{esc(nb_name)}</span>'
                                f'<span class="card-meta">{meta}</span></a></li>')
        else:
            nearby_cards.append(f'<li><span class="card"><span class="card-title">{esc(nb_name)}</span>'
                                f'<span class="card-meta">{meta}</span></span></li>')
    nearby_html = '\n'.join(nearby_cards)
    local_verdict = faster_nearby(station_name, sdata, stations, fastest_j['mins'])

    table_rows = '\n'.join(
        f'<tr><td><a href="/terminals/{TERMINAL_META[c]["slug"]}/">{TERMINAL_META[c]["name"]}</a></td>'
        f'<td>{time_cell(j)}</td><td>{direct_cell(j)}</td>'
        f'<td>{typical_cell(j)}</td><td>{frequency_cell(j)}</td>'
        f'<td>{TERMINAL_META[c]["operators"]}</td></tr>'
        for c, j in sorted_journeys)

    terminal_nav = '\n'.join(f'<a href="/terminals/{m["slug"]}/">{m["name"]}</a>'
                             for m in TERMINAL_META.values())

    verdict = ("an excellent commuter base, with a sub-30-minute journey into central London"
               if fastest_j['mins'] < 30 else
               "a practical commuter choice, with the fastest journey under an hour"
               if fastest_j['mins'] < 60 else
               "a longer commute, typically traded off against more space and lower housing costs")
    simplicity = ("Direct trains keep the journey simple." if fastest_j['direct']
                  else "Most services require one change.")
    direct_answer = (f"Yes. Direct services run to {direct_text}." if direct_terminals
                     else f"No direct service is recorded from {station_name}; all routes into London require one change.")

    faqs_html = f"""<h3>How long does the train from {station_name} to London take?</h3>
<p>The fastest train from {station_name} reaches {london(fastest_name)} in {fastest_j['mins']} minutes. {station_name} connects to {n_terms} London terminal{plural}: {terminal_list}.</p>
<h3>Which London station should I travel to from {station_name}?</h3>
<p>{fastest_name} is the quickest at {fastest_j['mins']} minutes{", on a direct service" if fastest_j['direct'] else ", though it requires a change"}. Direct trains run to {direct_text}.</p>
<h3>Is {station_name} a good commuter town for London?</h3>
<p>At {fastest_j['mins']} minutes to {london(fastest_name)}, {station_name} is {verdict}. {simplicity}</p>
<h3>Are there direct trains from {station_name} to London?</h3>
<p>{direct_answer}</p>
<h3>What are the nearest stations to {station_name}?</h3>
<p>The closest alternatives are {', '.join(n[0] for n in dists[:3])}. These can offer a faster or cheaper route into London depending on where you live.</p>"""

    page_url = f"{SITE}/stations/{slug}/"
    page_desc = (f"{station_name} reaches {london(fastest_name)} in {fastest_j['mins']} minutes, "
                 f"the fastest of {n_terms} London terminal{plural} it serves.")
    ld = json.dumps([
        json.loads(breadcrumb_ld([("RailReach", "/"), ("Stations", "/stations/"),
                                  (f"{station_name} to London", f"/stations/{slug}/")])),
        webpage_ld(f"{station_name} to London train times", page_desc, page_url,
                   f"Train journey times from {station_name} to London"),
        train_station_ld(station_name, sdata['lat'], sdata['lng'], page_desc, page_url),
        json.loads(faq_ld_from_html(faqs_html)),
    ], indent=0)

    facts = key_facts([
        ("Fastest journey to London", f"{fastest_j['mins']} minutes to {fastest_name}"),
        ("Direct service", "Yes" if fastest_j['direct'] else "No, one change required"),
        ("London terminals served", f"{n_terms} ({terminal_list})"),
        ("Operator", TERMINAL_META[fastest_code]['operators']),
        ("Source", "Darwin Timetable Files (Rail Delivery Group), Open Government Licence v3.0"),
    ])

    polylines = '\n'.join(
        "L.polyline([[{},{}],[{},{}]],{{color:RR.colour({}),weight:3,opacity:0.75,{}}}).addTo(map);".format(
            sdata['lat'], sdata['lng'], terminals[c]['lat'], terminals[c]['lng'], j['mins'],
            "" if j['direct'] else "dashArray:'8,6',")
        for c, j in timed)

    def terminal_popup(c, j):
        """The station page's terminal popups, matching the map's layout.

        Same shape as RR.stationPopup on the homepage: the journey time leads,
        any change it depends on sits directly beneath it, and the peak rows
        are omitted where no direct service exists rather than reporting "no
        peak service" for something we have simply not measured.
        """
        html = ('<strong>{}</strong>'
                '<div class="pop-sub">from {}</div>'
                '<div class="pop-hero"><b>{}</b> min</div>').format(
                    json_esc(london(TERMINAL_META[c]['name'])),
                    json_esc(station_name), j['mins'])
        if not j['direct'] and j.get('changeAt'):
            html += '<div class="pop-change">change at {}</div>'.format(json_esc(j['changeAt']))

        rows = ''
        if j.get('directMins') is None:
            rows += '<div><dt>Direct train</dt><dd class="pop-none">none</dd></div>'
        elif not j['direct']:
            rows += '<div><dt>Fastest direct</dt><dd>{} min</dd></div>'.format(j['directMins'])

        if j.get('directMins') is not None:
            typical = j.get('typicalPeakMins')
            if typical is None:
                rows += ('<div><dt>Typical peak</dt>'
                         '<dd class="pop-none">no peak service</dd></div>')
            else:
                gap = ' class="pop-gap"' if typical - j['mins'] >= 10 else ''
                rows += ('<div{}><dt>Typical peak</dt>'
                         '<dd>{} min</dd></div>').format(gap, typical)
            tph = j.get('peakTrainsPerHour')
            if tph:
                rows += '<div><dt>Peak trains</dt><dd>{}/hr</dd></div>'.format(tph)

        if rows:
            html += '<dl class="pop-stats">{}</dl>'.format(rows)
        html += ('<a class="popup-link" href="/terminals/{}/">Terminal guide &rarr;</a>'
                 ).format(TERMINAL_META[c]['slug'])
        return html

    term_markers = '\n'.join(
        "RR.terminalMarker(map,{},{},'{}');".format(
            terminals[c]['lat'], terminals[c]['lng'], terminal_popup(c, j))
        for c, j in timed)

    # Every point the map must frame: the station plus each terminal it reaches.
    fit_points = '[[{},{}],{}]'.format(
        sdata['lat'], sdata['lng'],
        ','.join('[{},{}]'.format(terminals[c]['lat'], terminals[c]['lng'])
                 for c, _ in timed))

    # One section per route, so the page answers "<station> to <terminal>"
    # directly. Separate route pages would be near-duplicates: 345 stations
    # share only 357 journeys, so most towns serve a single terminal.
    route_parts = []
    for c, j in timed:
        tm = TERMINAL_META[c]
        peers = sorted(s2['journeys'][c]['mins'] for s2 in stations
                       if c in s2['journeys'] and s2['journeys'][c].get('mins') is not None)
        rank = peers.index(j['mins']) + 1
        service = ('a direct train with no change'
                   if j['direct'] else 'one change of train en route')
        route_parts.append(
            f'<h2>{station_name} to {tm["name"]}</h2>\n'
            f'<p>The fastest train from {station_name} to {london(tm["name"])} takes '
            f'<strong>{j["mins"]} minutes</strong> and involves {service}. '
            f'The route is operated by {tm["operators"]}. '
            f'That makes {station_name} the {ordinal(rank)} quickest of the {len(peers)} '
            f'stations with a service into {tm["name"]} inside 90 minutes.</p>\n'
            + interchange_note(j, station_name, tm['name'])
            + peak_reality(j, tm['name']))
    route_sections = '\n'.join(route_parts)

    # Acquisition -> discovery. Someone landing here from a search already
    # knows this town; the nearby-stations list only offers its geographic
    # neighbours, which are the places they had already thought of. This
    # surfaces comparable commutes they had not.
    band = discovery_band(fastest_j['mins'])
    finds = discoveries(stations, fastest_code, band, limit=6, exclude=station_name)
    if finds:
        find_cards = '\n'.join(
            '<li><a class="card" href="/stations/{}/">'
            '<span class="card-title">{}</span>'
            '<span class="card-meta">{} to {}{}</span></a></li>'.format(
                f['slug'], esc(f['name']), badge(f['journeys'][fastest_code]['mins']),
                fastest_name,
                ' &middot; direct' if f['journeys'][fastest_code]['direct'] else ' &middot; one change')
            for f in finds)
        discovery_section = f"""<h2 id="discover">Other places within {band} minutes of {fastest_name}</h2>
<p>{station_name} is one of many places you could commute from. These are other options within {band} minutes of {london(fastest_name)}, ranked by journey time and spread across the network rather than clustered on one stretch of line.</p>
<ul class="link-grid">
{find_cards}
</ul>
<p><a href="/?to={fastest_code}&amp;max={min(band, 90)}">See all of them on the map &rarr;</a></p>"""
    else:
        discovery_section = ''

    this_station_legend = ('<div class="legend-item"><div class="legend-dot" '
                           'style="background:#7c3aed"></div> <span class="legend-long">This station</span><span class="legend-short">This stn</span></div>\n')

    body = f'''<body>
{site_header('stations')}
{crumbs([("RailReach", "/"), ("Stations", "/stations/"), (f"{station_name} to London", None)])}
<div class="map-shell" role="region" aria-label="Map of train routes from {station_name} to London">
<a class="skip-map" href="#journey-comparison">Skip the map and read the journey times as a table</a>
<div id="map"></div>
{legend(this_station_legend)}
<div class="station-count" id="station-count"></div>
{PROMO}
</div><!-- /.map-shell -->

<main id="content" class="page-content">
<div class="wrap">
<h1>Train times from {station_name} to London</h1>
<p class="lede">{station_name} connects to {n_terms} London terminal{plural}. The fastest route is {fastest_name} in {fastest_j['mins']} minutes{" on a direct train" if fastest_j['direct'] else ", with one change"}.{peak_caveat}</p>
{facts}

<h2 id="journey-comparison">{station_name} to each London terminal</h2>
<div class="table-scroll">
<table>
<caption>Journey times from {station_name} to London terminals</caption>
<thead><tr><th>London terminal</th><th>Fastest</th><th>Fastest direct</th><th>Typical peak</th><th>Peak trains</th><th>Operator</th></tr></thead>
<tbody>
{table_rows}
</tbody>
</table>
</div>

{route_sections}
<h2>Frequently asked questions</h2>
{faqs_html}

{discovery_section}
<h2>Nearby stations</h2>
<p>Alternative departure points close to {station_name}, for comparing platforms rather than places.</p>
{local_verdict}<ul class="link-grid">
{nearby_html}
</ul>

<h2>All London terminals</h2>
<div class="terminal-nav">{terminal_nav}</div>

{data_note()}
</div>
</main>

<script type="application/ld+json">{ld}</script>

{LEAFLET_JS}<script src="/assets/js/stations-data.js"></script>
<script src="/assets/js/map-ui.js"></script>
<script>
const map=RR.createMap('map');
L.circleMarker([{sdata['lat']},{sdata['lng']}],{{radius:RR.stationRadius()+2,fillColor:RR.COLOURS.focus,color:'#fff',weight:3,opacity:1,fillOpacity:0.95}}).bindPopup('<strong>{json_esc(station_name)}</strong><br>This station').addTo(map);
{term_markers}
{polylines}
document.getElementById('station-count').textContent='{json_esc(station_name)}: {n_terms} London terminal{plural}';
// Fixes the 182 of 357 routes whose destination fell off a 375px screen.
RR.fit(map,{fit_points},{{animate:false}});
</script>
{site_footer(total)}'''

    html = head(
        title=f"{station_name} to London Train Times | RailReach",
        desc=f"Train times from {station_name} to London: {times_desc}. Direct and indirect routes compared on an interactive map. 2026 timetable data.",
        canonical=f"{SITE}/stations/{slug}/",
        og_title=f"{station_name} to London Train Times | RailReach",
        og_desc=f"Journey times from {station_name} to London terminals. {fastest_name} in {fastest_j['mins']} min.",
        map_h="56vh",
    ) + '\n' + body

    outdir = os.path.join(BASE, 'stations', slug)
    os.makedirs(outdir, exist_ok=True)
    write_html(os.path.join(outdir, 'index.html'), html)

    md_rows = '\n'.join(
        f"| {TERMINAL_META[c]['name']} | "
        f"{str(j['mins']) + ' min' if j.get('mins') is not None else 'change required'}"
        f"{'' if j.get('direct') or j.get('mins') is None else ' (change at ' + str(j.get('changeAt')) + ')'} | "
        f"{md_direct(j)} | "
        f"{j.get('typicalPeakMins') or '-'} | {j.get('peakTrainsPerHour') or '-'} | "
        f"{TERMINAL_META[c]['operators']} |"
        for c, j in sorted_journeys)
    md_faq = re.sub(r'<h3>(.*?)</h3>\s*<p>(.*?)</p>',
                    lambda m: f"### {re.sub(r'<[^>]+>', '', m.group(1))}\n\n"
                              f"{re.sub(r'<[^>]+>', '', m.group(2))}\n",
                    faqs_html, flags=re.DOTALL)
    write_markdown(f'stations/{slug}', f'''# Train times from {station_name} to London

{station_name} connects to {n_terms} London terminal{plural}. The fastest route is \
{fastest_name} in {fastest_j['mins']} minutes\
{" on a direct train" if fastest_j['direct'] else ", with one change"}.

- Fastest journey to London: {fastest_j['mins']} minutes to {fastest_name}
- Direct service: {"Yes" if fastest_j['direct'] else "No - one change required"}
- London terminals served: {n_terms} ({terminal_list})
- Operator: {TERMINAL_META[fastest_code]['operators']}
- Source: Darwin Timetable Files (Rail Delivery Group), Open Government Licence v3.0
- Data reviewed: {REVIEW_DATE}

## {station_name} to each London terminal

| London terminal | Fastest | Fastest direct | Typical peak | Peak trains/hr | Operator |
| --- | --- | --- | --- | --- |
{md_rows}

## Frequently asked questions

{md_faq}
## About this data

Fastest is the quickest scheduled weekday service; typical peak is the median of
services arriving at the London terminal between 07:00 and 09:30. Computed from
Darwin Timetable Files published by the Rail Delivery Group under the Open
Government Licence. Not live times, and they exclude disruption and engineering
work. Full methodology: {SITE}/about/

Source: RailReach - {page_url}
Licence: CC BY 4.0. Please attribute RailReach and link to {SITE}/
''')
    return fastest_j['mins'], fastest_name



def generate_indirect_station_page(station_name, slug, sdata, sorted_journeys,
                                   terminals, stations, total):
    """A station with no direct service to any terminal we cover.

    The timetable can confirm no direct train exists; it cannot compute the
    interchange without a routing engine. So the page says exactly that, and
    names the terminal the station is associated with, rather than publishing
    a number nobody has verified.
    """
    codes = [c for c, _ in sorted_journeys]
    names = ', '.join(london(TERMINAL_META[c]['name']) for c in codes)
    primary = codes[0] if codes else 'PAD'
    tm = TERMINAL_META[primary]

    dists = sorted(
        ((s2['name'], haversine(sdata['lat'], sdata['lng'], s2['lat'], s2['lng']), s2)
         for s2 in stations if s2['name'] != station_name),
        key=lambda x: x[1])[:6]
    nearby_cards = []
    for nb_name, nb_dist, nb in dists:
        timed_nb = [j for j in nb['journeys'].values() if j.get('mins') is not None]
        meta = f'{nb_dist:.0f} km away'
        if timed_nb:
            meta = (f'{badge(min(j["mins"] for j in timed_nb))} fastest to London '
                    f'&middot; {nb_dist:.0f} km away')
        nearby_cards.append(
            f'<li><a class="card" href="/stations/{nb["slug"]}/">'
            f'<span class="card-title">{esc(nb_name)}</span>'
            f'<span class="card-meta">{meta}</span></a></li>')

    local_verdict = faster_nearby(station_name, sdata, stations, None)

    faqs_html = f"""<h3>Is there a direct train from {station_name} to London?</h3>
<p>No. Across three midweek days of timetable data there is no direct service from {station_name} to any London terminal RailReach covers. Reaching London means changing, usually at the nearest junction on the main line.</p>
<h3>Which London terminal does {station_name} connect towards?</h3>
<p>Services from {station_name} feed towards {names}, operated by {tm['operators']}. The connecting journey time depends on the change and is not published here, because it has not been measured.</p>
<h3>Why does RailReach not give a journey time for {station_name}?</h3>
<p>Every time on this site is computed from published timetables. A journey involving a change requires routing across services, which this dataset does not do, so no figure is given rather than an estimated one.</p>"""

    ld = json.dumps([
        json.loads(breadcrumb_ld([("RailReach", "/"), ("Stations", "/stations/"),
                                  (f"{station_name} to London", f"/stations/{slug}/")])),
        webpage_ld(f"{station_name} to London train times",
                   f"{station_name} has no direct service to a London terminal; a change is required.",
                   f"{SITE}/stations/{slug}/", f"Train services from {station_name} to London"),
        train_station_ld(station_name, sdata['lat'], sdata['lng'],
                         f"{station_name} railway station", f"{SITE}/stations/{slug}/"),
        json.loads(faq_ld_from_html(faqs_html)),
    ], indent=0)

    facts = key_facts([
        ("Direct service to London", "None found in the timetable"),
        ("Connects towards", names),
        ("Operator", tm['operators']),
        ("Source", "Darwin Timetable Files (Rail Delivery Group), Open Government Licence v3.0"),
    ])

    body = f"""<body>
{site_header('stations')}
{crumbs([("RailReach", "/"), ("Stations", "/stations/"), (f"{station_name} to London", None)])}
<div class="map-shell" role="region" aria-label="Map showing {station_name}">
<a class="skip-map" href="#journey-comparison">Skip the map and read the detail as text</a>
<div id="map"></div>
{legend(this_station_legend_html())}
<div class="station-count" id="station-count"></div>
{PROMO}
</div><!-- /.map-shell -->

<main id="content" class="page-content">
<div class="wrap">
<h1>Train times from {station_name} to London</h1>
<p class="lede">{station_name} has no direct train to a London terminal. Reaching London requires a change, and RailReach does not publish a time for journeys it has not measured.</p>
{facts}

<h2 id="journey-comparison">{station_name} to London</h2>
<div class="table-scroll">
<table>
<caption>Services from {station_name} towards London</caption>
<thead><tr><th>London terminal</th><th>Direct service</th><th>Operator</th></tr></thead>
<tbody>
{chr(10).join(f'<tr><td>{TERMINAL_META[c]["name"]}</td><td><span class="t-badge t-change">Change required</span></td><td>{TERMINAL_META[c]["operators"]}</td></tr>' for c in codes)}
</tbody>
</table>
</div>

<h2>Frequently asked questions</h2>
{faqs_html}

<h2>Nearby stations</h2>
<p>Stations near {station_name} with a direct London service.</p>
{local_verdict}<ul class="link-grid">
{chr(10).join(nearby_cards)}
</ul>

{data_note()}
</div>
</main>

<script type="application/ld+json">{ld}</script>
{LEAFLET_JS}<script src="/assets/js/stations-data.js"></script>
<script src="/assets/js/map-ui.js"></script>
<script>
const map=RR.createMap('map');
L.circleMarker([{sdata['lat']},{sdata['lng']}],{{radius:RR.stationRadius()+2,fillColor:RR.COLOURS.focus,color:'#fff',weight:3,opacity:1,fillOpacity:0.95}}).bindPopup('<strong>{json_esc(station_name)}</strong><br>No direct London service').addTo(map);
document.getElementById('station-count').textContent='{json_esc(station_name)}: no direct London service';
RR.fit(map,[[{sdata['lat']},{sdata['lng']}]],{{maxZoom:12,animate:false}});
</script>
{site_footer(total)}"""

    html = head(
        title=f"{station_name} to London Train Times | RailReach",
        desc=f"{station_name} has no direct train to a London terminal. Which terminal it connects towards, the operator, and nearby stations that do have a direct service.",
        canonical=f"{SITE}/stations/{slug}/",
        og_title=f"{station_name} to London | RailReach",
        og_desc=f"No direct London service from {station_name}; a change is required.",
        map_h="56vh",
    ) + '\n' + body

    outdir = os.path.join(BASE, 'stations', slug)
    os.makedirs(outdir, exist_ok=True)
    write_html(os.path.join(outdir, 'index.html'), html)

    write_markdown(f'stations/{slug}', f"""# Train times from {station_name} to London

{station_name} has no direct train to a London terminal. Reaching London requires a
change, and no journey time is published because none has been measured.

- Direct service to London: none found in the timetable
- Connects towards: {names}
- Operator: {tm['operators']}
- Source: Darwin Timetable Files (Rail Delivery Group), Open Government Licence v3.0
- Data reviewed: {REVIEW_DATE}

Source: RailReach - {SITE}/stations/{slug}/
Licence: CC BY 4.0. Please attribute RailReach and link to {SITE}/
""")
    return None


def this_station_legend_html():
    return ('<div class="legend-item"><div class="legend-dot" '
            'style="background:#7c3aed"></div> <span class="legend-long">This station</span>'
            '<span class="legend-short">This stn</span></div>\n')


# ── Hub pages ──────────────────────────────────────────────────────────────
def generate_terminal_hub(stations, counts, total):
    global REPORT_SUBJECT
    REPORT_SUBJECT = ''
    cards, rows = [], []
    for code, meta in TERMINAL_META.items():
        serving = sorted(
            ((s['name'], s['journeys'][code]['mins'])
             for s in stations if code in s['journeys'] and s['journeys'][code].get('mins') is not None
         and s['journeys'][code]['mins'] <= 90),
            key=lambda x: x[1])
        fastest = serving[0] if serving else ('None', 0)
        under30 = sum(1 for _, m in serving if m < 30)
        cards.append(
            f'<li><a class="card" href="/terminals/{meta["slug"]}/">'
            f'<span class="card-title">{meta["name"]}</span>'
            f'<span class="card-meta">{counts[code]} stations within 90 min &middot; {under30} under 30 min<br>'
            f'{meta["operators"]}</span></a></li>')
        rows.append(
            f'<tr><td><a href="/terminals/{meta["slug"]}/">{meta["name"]}</a></td>'
            f'<td>{counts[code]}</td><td>{under30}</td>'
            f'<td>{esc(fastest[0])} {badge(fastest[1])}</td><td>{meta["operators"]}</td></tr>')

    faqs_html = f"""<h3>How many main line terminals does London have?</h3>
<p>London has {len(TERMINAL_META)} main line railway terminals: {', '.join(m['name'] for m in TERMINAL_META.values())}. Each serves a different part of the country, and most commuter towns are tied to just one or two of them.</p>
<h3>Which London terminal has the most commuter stations?</h3>
<p>Waterloo has the widest commuter catchment, with {counts['WAT']} stations reaching it within 90 minutes, followed by Victoria ({counts['VIC']}) and Kings Cross ({counts['KGX']}).</p>
<h3>Which London terminal should I commute into?</h3>
<p>That is usually decided by where you live rather than by preference. Each town sits on a line into one or two specific terminals. The table above shows the catchment of each, and every terminal page lists its stations in full.</p>"""

    ld = json.dumps([
        json.loads(breadcrumb_ld([("RailReach", "/"), ("Terminals", "/terminals/")])),
        json.loads(faq_ld_from_html(faqs_html)),
        {"@context": "https://schema.org", "@type": "ItemList",
         "name": "London main line rail terminals",
         "itemListElement": [
             {"@type": "ListItem", "position": i + 1, "name": m['name'],
              "url": f"{SITE}/terminals/{m['slug']}/"}
             for i, m in enumerate(TERMINAL_META.values())]},
    ], indent=0)

    html = head(
        title=f"London Rail Terminals | Train Times to All {len(TERMINAL_META)} London Termini | RailReach",
        desc=f"Compare all {len(TERMINAL_META)} London terminals: how many stations reach each within 90 minutes, which operators run them, and the fastest commute into every terminus.",
        canonical=f"{SITE}/terminals/",
        og_title="London Rail Terminals | RailReach",
        og_desc=f"All {len(TERMINAL_META)} London terminals compared by commuter catchment.",
        md=False,
        leaflet=False,
    ) + f'''
<body>
{site_header('terminals')}
{crumbs([("RailReach", "/"), ("Terminals", None)])}
<main id="content" class="page-content">
<div class="wrap">
<h1>London main line rail terminals</h1>
<p class="lede">London has {len(TERMINAL_META)} main line terminals, each serving a different slice of the country. Together they connect {total} stations to the capital within 90 minutes.</p>

<h2>All {len(TERMINAL_META)} terminals</h2>
<ul class="link-grid">
{chr(10).join(cards)}
</ul>

<h2>Commuter catchment compared</h2>
<div class="table-scroll">
<table>
<caption>London terminals ranked by the number of stations within 90 minutes</caption>
<thead><tr><th>Terminal</th><th>Stations within 90 min</th><th>Under 30 min</th><th>Fastest station</th><th>Operators</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody>
</table>
</div>

<h2>Frequently asked questions</h2>
{faqs_html}

{data_note()}
</div>
</main>
<script type="application/ld+json">{ld}</script>
{site_footer(total)}'''

    outdir = os.path.join(BASE, 'terminals')
    os.makedirs(outdir, exist_ok=True)
    write_html(os.path.join(outdir, 'index.html'), html)
    print("  wrote terminals/index.html")


# ── Commute-time pages ─────────────────────────────────────────────────────
# "30 minute commute to London" is how people search when deciding where to
# live, and the site had no page answering it: the data was only reachable by
# working the map's filter. Three pages, not thirty, because each is a
# genuinely different answer while a per-terminal grid of them would be padding.
COMMUTE_BANDS = [
    (30, 'Thirty minutes is the shortest commute most people find outside inner '
         'London, and usually the most expensive per square foot.'),
    (45, 'Forty-five minutes opens up most of the inner commuter belt while '
         'staying under an hour on the train.'),
    (60, 'An hour on the train is where the commuter belt really widens, and '
         'where house prices fall away fastest.'),
]


def _band_links(current):
    """Cross-links between the commute-time bands.

    Someone who finds 30 minutes too restrictive wants 45 next, and that is a
    better next click than the back button.
    """
    parts = []
    for cap, _framing in COMMUTE_BANDS:
        if cap == current:
            parts.append('<strong>' + str(cap) + ' minutes</strong>')
        else:
            parts.append('<a href="/' + str(cap) + '-minute-commute-to-london/">'
                         + str(cap) + ' minutes</a>')
    return ('Commutes within: ' + ' &middot; '.join(parts)
            + ' &middot; <a href="/best-commuter-towns-to-london/">Best commuter towns</a>')


# ── Best commuter towns ────────────────────────────────────────────────────
# Every other ranking of commuter towns uses the fastest train of the day.
# That is the estate agent's number: a single early express is no use if the
# train you can actually catch takes twenty minutes longer. This page ranks on
# the median peak journey instead, which is the measure the site already
# publishes and nobody else does, and shows the gap between the two.
BEST_MIN_TPH = 2.0        # fewer than two trains an hour in the peak is not a commute
BEST_MIN_KM = 20          # inside this ring it is London, not a move
BEST_LIST = 50


def _km(a, b):
    R = 6371
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = math.radians(b[0] - a[0]), math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def _best_towns(stations):
    """Towns ranked by the journey a commuter actually gets in the peak."""
    central = (51.5074, -0.1278)
    rows = []
    for s in stations:
        dist = _km(central, (s['lat'], s['lng']))
        if dist < BEST_MIN_KM:
            continue
        best = None
        for code, j in s['journeys'].items():
            tp, tph = j.get('typicalPeakMins'), j.get('peakTrainsPerHour')
            if tp is None or not tph or tph < BEST_MIN_TPH:
                continue
            if best is None or tp < best[0]:
                best = (tp, code, j)
        if best:
            tp, code, j = best
            rows.append({'name': s['name'], 'slug': s['slug'], 'typical': tp,
                         'fastest': j['mins'], 'tph': j['peakTrainsPerHour'],
                         'code': code, 'direct': j.get('direct'),
                         'changeAt': j.get('changeAt'), 'km': round(dist)})
    rows.sort(key=lambda r: (r['typical'], r['name']))
    return rows


PEAK_GAP_SLUG = 'peak-commute-penalty'

# Filled by peak_gaps(), so the page can say what it left out and why rather
# than quietly reporting a smaller number than the site's station count.
PEAK_GAP_EXCLUDED = {'thin': 0, 'indirect': 0}


def peak_gaps(stations):
    """How much longer the morning peak takes than the timetable's best train.

    Restricted to journeys whose fastest service is itself direct, and that is
    the whole methodological point. "Typical peak" is the median of DIRECT
    services arriving 07:00-09:30, while "fastest" allows one change. Comparing
    the two across a route where the quickest option involves a change measures
    the change, not the peak: it put Higham at +39 minutes, when 42 is a
    one-change time and 81 is the direct median. Like for like, the worst is
    +31.

    One row per station, taking its quickest direct route, plus a per-terminal
    breakdown.
    """
    rows, thin, indirect = [], 0, 0
    for s2 in stations:
        best = None
        had_route = False
        for code, j in s2['journeys'].items():
            tp, m = j.get('typicalPeakMins'), j.get('mins')
            if tp is None or m is None:
                continue
            if not j.get('direct'):
                continue
            had_route = True
            # A median over two trains a day is an anecdote, and this page
            # ranks on that median. Chestfield & Swalecliffe led the table at
            # +31 on six services across three days - two a day, one of which
            # is the only stopping service to St Pancras in the peak. The
            # figure is correct and it is not a statistic.
            #
            # The bar is BEST_MIN_TPH, already declared on the commuter-towns
            # ranking as the point below which a service is not a commute.
            # One standard, applied twice, beats a second one invented here.
            if not j.get('peakTrainsPerHour') or j['peakTrainsPerHour'] < BEST_MIN_TPH:
                continue
            if best is None or m < best['fastest']:
                best = {'name': s2['name'], 'slug': s2['slug'], 'fastest': m,
                        'typical': tp, 'gap': tp - m, 'code': code,
                        'tph': j.get('peakTrainsPerHour')}
        if best:
            rows.append(best)
        elif had_route:
            thin += 1
        else:
            indirect += 1
    rows.sort(key=lambda r: (-r['gap'], r['name']))
    PEAK_GAP_EXCLUDED.update(thin=thin, indirect=indirect)
    return rows


def peak_gap_stats(rows):
    """The figures the page quotes, computed once so prose and tables agree."""
    gaps = sorted(r['gap'] for r in rows)
    n = len(gaps)
    bands = [(0, 0), (1, 4), (5, 9), (10, 14), (15, 99)]
    return {
        'n': n,
        'slower': sum(1 for g in gaps if g > 0),
        'same': sum(1 for g in gaps if g == 0),
        'faster': sum(1 for g in gaps if g < 0),
        # The true median, not the upper-middle element: on an even count
        # those differ, and Euston's 26 routes read as +9 rather than +8.5.
        'median': statistics.median(gaps),
        'mean': sum(gaps) / n,
        'max': gaps[-1],
        'ten_plus': sum(1 for g in gaps if g >= 10),
        'fifteen_plus': sum(1 for g in gaps if g >= 15),
        'bands': [(lo, hi, sum(1 for g in gaps if lo <= g <= hi)) for lo, hi in bands],
    }


def generate_best_towns(terminals, stations, total):
    global REPORT_SUBJECT
    REPORT_SUBJECT = ''
    rows = _best_towns(stations)
    if not rows:
        return
    slug = 'best-commuter-towns-to-london'
    top = rows[:BEST_LIST]

    # The finding: where the advertised time most overstates the real journey.
    # Direct-only, because the peak median counts direct services alone - see
    # peak_gaps(). Nothing enforced that before and the table was correct by
    # luck: one data refresh could have put a one-change time in it.
    # Direct rows only, because the peak median counts direct services alone
    # and comparing it against a one-change fastest measures the change rather
    # than the peak - see peak_gaps(). Computed on each town's own ranked
    # route, so the terminal named here is the one named in the ranking; taking
    # the station's quickest direct route instead put Chatham in this table
    # against St Pancras while the ranking listed it against London Bridge.
    town_gaps = [dict(r, gap=r['typical'] - r['fastest'])
                 for r in rows if r['direct']]
    gaps = sorted((g for g in town_gaps if g['gap'] > 0),
                  key=lambda g: -g['gap'])[:12]

    # Best town for each terminal, which is the question most people arrive with.
    per_term = {}
    for r in rows:
        if r['code'] not in per_term or r['typical'] < per_term[r['code']]['typical']:
            per_term[r['code']] = r

    def town_link(r):
        return '<a href="/stations/' + r['slug'] + '/">' + esc(r['name']) + '</a>'

    rank_rows = '\n'.join(
        '<tr><td>' + str(i + 1) + '</td><td>' + town_link(r) + '</td>'
        '<td><strong>' + str(r['typical']) + ' min</strong></td>'
        '<td>' + str(r['fastest']) + ' min</td>'
        '<td>' + str(r['tph']) + '/hr</td>'
        '<td>' + TERMINAL_META[r['code']]['name'] + '</td>'
        '<td>' + ('Direct' if r['direct'] else 'Change') + '</td></tr>'
        for i, r in enumerate(top))

    gap_rows = '\n'.join(
        '<tr><td>' + town_link(r) + '</td>'
        '<td>' + str(r['fastest']) + ' min</td>'
        '<td><strong>' + str(r['typical']) + ' min</strong></td>'
        '<td class="gap-wide">+' + str(r['gap']) + ' min</td>'
        '<td>' + TERMINAL_META[r['code']]['name'] + '</td></tr>'
        for r in gaps)

    term_rows = '\n'.join(
        '<tr><td><a href="/terminals/' + TERMINAL_META[c]['slug'] + '/">'
        + TERMINAL_META[c]['name'] + '</a></td><td>' + town_link(r) + '</td>'
        '<td>' + str(r['typical']) + ' min</td><td>' + str(r['tph']) + '/hr</td></tr>'
        for c, r in sorted(per_term.items(), key=lambda kv: kv[1]['typical']))

    worst = gaps[0] if gaps else None
    first = top[0]
    # A median is always at least the minimum, so "the typical journey is
    # longer than the fastest" is arithmetic, not a finding. What is worth
    # reporting is how big the gap is, and it varies enormously.
    spread = sorted(g['gap'] for g in town_gaps)
    gap_10 = sum(1 for g in spread if g >= 10)
    gap_15 = sum(1 for g in spread if g >= 15)
    gap_med = spread[len(spread) // 2]
    gap_max = spread[-1]
    faqs_html = (
        '<h3>What makes a good commuter town?</h3>\n'
        '<p>For the journey itself: a short typical peak time, several trains an hour so '
        'a missed one is not a disaster, and a direct service. This page ranks on the '
        'first and reports the other two. It deliberately says nothing about house '
        'prices, schools or how pleasant a place is to live.</p>\n'
        '<h3>Why rank on the typical peak rather than the fastest train?</h3>\n'
        '<p>Because the fastest train of the day is not the one most people catch. '
        + (('A median is always at least as long as the quickest service, so some gap is '
            'arithmetic. What matters is its size: across these ' + str(len(rows))
            + ' towns the median gap is ' + str(gap_med) + ' minutes, but ' + str(gap_10)
            + ' towns are ten minutes or worse. ' + esc(worst['name'])
            + ' is the widest: a fastest service of '
            + str(worst['fastest']) + ' minutes into ' + TERMINAL_META[worst['code']]['name']
            + ', against a median peak journey of ' + str(worst['typical']) + '.') if worst else '')
        + '</p>\n'
        '<h3>Which town has the shortest real commute?</h3>\n'
        '<p>' + esc(first['name']) + ', at ' + str(first['typical']) + ' minutes into '
        + TERMINAL_META[first['code']]['name'] + ' in the morning peak, with '
        + str(first['tph']) + ' trains an hour.</p>\n'
        '<h3>How were these measured?</h3>\n'
        '<p>From Darwin timetable files published by the Rail Delivery Group, across '
        'three midweek days. The typical peak figure is the median journey time of '
        'direct services arriving at the London terminal between 07:00 and 09:30. Towns '
        'qualify if they are more than ' + str(BEST_MIN_KM) + 'km from central London and '
        'have at least ' + str(int(BEST_MIN_TPH)) + ' peak trains an hour.</p>')

    ld = json.dumps([
        json.loads(breadcrumb_ld([("RailReach", "/"),
                                  ("Best commuter towns", "/" + slug + "/")])),
        json.loads(faq_ld_from_html(faqs_html)),
        {"@context": "https://schema.org", "@type": "ItemList",
         "name": "Best commuter towns to London, ranked by typical peak journey time",
         "itemListElement": [
             {"@type": "ListItem", "position": i + 1, "name": r['name'],
              "url": SITE + "/stations/" + r['slug'] + "/"}
             for i, r in enumerate(top)]},
    ], indent=0)

    # Just the ranked towns, so the page carries a few KB of data rather than
    # the 122KB the full map needs.
    pins = ',\n'.join(
        '{n:"' + json_esc(r['name']) + '",s:"' + r['slug'] + '",la:' + str(
            next(x['lat'] for x in stations if x['name'] == r['name'])) + ',ln:' + str(
            next(x['lng'] for x in stations if x['name'] == r['name'])) + ',t:' + str(
            r['typical']) + ',f:' + str(r['fastest']) + ',h:' + str(r['tph'])
        + ',d:"' + json_esc(TERMINAL_META[r['code']]['name']) + '"}'
        for r in top)
    map_js = (
        'var TOWNS=[' + pins + '];\n'
        'var m=RR.createMap("map");\n'
        'var pts=TOWNS.map(function(t){return [t.la,t.ln];});\n'
        'TOWNS.forEach(function(t){\n'
        '  RR.stationMarker(m,{name:t.n,lat:t.la,lng:t.ln,slug:t.s},t.t,\n'
        '    "<strong>"+RR.esc(t.n)+"</strong>"+\n'
        '    "<div class=\'pop-sub\'>to "+RR.esc(t.d)+"</div>"+\n'
        '    "<div class=\'pop-hero\'><b>"+t.t+"</b> min typical peak</div>"+\n'
        '    "<dl class=\'pop-stats\'><div><dt>Fastest</dt><dd>"+t.f+" min</dd></div>"+\n'
        '    "<div><dt>Peak trains</dt><dd>"+t.h+"/hr</dd></div></dl>"+\n'
        '    "<a class=\'popup-link\' href=\'/stations/"+t.s+"/\'>Journey guide &rarr;</a>");\n'
        '});\n'
        'RR.fit(m,pts,{maxZoom:10});\n')

    body = (
        '\n<body>\n' + site_header('') + '\n'
        + crumbs([("RailReach", "/"), ("Best commuter towns", None)]) + '\n'
        '<main id="content" class="page-content">\n<div class="wrap">\n'
        '<h1>Best commuter towns to London</h1>\n'
        '<p class="lede">' + str(len(rows)) + ' towns ranked by the commute you actually '
        'get, not the fastest train of the day. Every other ranking uses the quickest '
        'service on the timetable; this one uses the median journey arriving in London '
        'between 07:00 and 09:30, because that is the train people catch.</p>\n'
        '<p class="lede-links">This is a ranking. The '
        '<a href="/">interactive map</a> is the tool: all ' + str(total)
        + ' stations, filterable by terminal and journey time.</p>\n\n'

        '<h2>How far the advertised time is from the real one</h2>\n'
        '<p>Property listings and town guides quote the fastest service of the day. A '
        'median is always at least as long as the quickest, so the question is not '
        'whether there is a gap but how wide it is, and that varies enormously. Across '
        'these ' + str(len(rows)) + ' towns it runs from nothing to ' + str(gap_max)
        + ' minutes, with a median of ' + str(gap_med) + '. In ' + str(gap_10)
        + ' towns, about a quarter of them, the typical peak journey is at least ten '
        'minutes longer than the figure in the listings; in ' + str(gap_15)
        + ' it is fifteen minutes or more. These are the widest.</p>\n'
        '<div class="table-scroll">\n<table>\n'
        '<caption>Towns where the advertised fastest journey most overstates the peak commute</caption>\n'
        '<thead><tr><th>Town</th><th>Advertised fastest</th><th>Typical peak</th>'
        '<th>Difference</th><th>Terminal</th></tr></thead>\n'
        '<tbody>\n' + gap_rows + '\n</tbody>\n</table>\n</div>\n\n'

        '<h2>The ' + str(len(top)) + ' shortest real commutes, mapped</h2>\n'
        '<p class="section-note">Coloured by typical peak journey time. '
        'The <a href="/">full map</a> covers all ' + str(total) + ' stations.</p>\n'
        '<div class="embed-map"><div id="map"></div></div>\n'
        '<p class="cta-line embed-cta"><a class="btn-primary" href="/">'
        'Explore all ' + str(total) + ' stations &rarr;</a></p>\n\n'
        '<h2>The full ranking</h2>\n'
        '<p class="section-note">Ranked by typical peak journey time. Fastest is shown '
        'alongside so the difference is visible.</p>\n'
        '<div class="table-scroll">\n<table>\n'
        '<caption>Commuter towns ranked by typical peak journey time into London</caption>\n'
        '<thead><tr><th>#</th><th>Town</th><th>Typical peak</th><th>Fastest</th>'
        '<th>Peak trains</th><th>Terminal</th><th>Direct?</th></tr></thead>\n'
        '<tbody>\n' + rank_rows + '\n</tbody>\n</table>\n</div>\n\n'

        '<h2>Best town for each London terminal</h2>\n'
        '<p>If your office fixes which terminal you arrive at, this is the shortest real '
        'commute into each one.</p>\n'
        '<div class="table-scroll">\n<table>\n'
        '<caption>Shortest typical peak commute into each London terminal</caption>\n'
        '<thead><tr><th>Terminal</th><th>Town</th><th>Typical peak</th><th>Peak trains</th></tr></thead>\n'
        '<tbody>\n' + term_rows + '\n</tbody>\n</table>\n</div>\n\n'

        '<h2>What this ranking does not tell you</h2>\n'
        '<p>Only the journey. Not house prices, not schools, not council tax, not whether '
        'you can get a seat, and not what a season ticket costs. A town near the top of '
        'this table may be expensive precisely because the commute is good. Journey time '
        'is one input into where to live, and this page measures that one well rather '
        'than several badly.</p>\n'
        '<p>Peak figures describe direct services. Fares and crowding are not in the '
        'timetable feed, so they are not estimated here.</p>\n\n'

        '<h2>Citing this ranking</h2>\n'
        '<p>The underlying dataset is published under a '
        '<a href="https://creativecommons.org/licenses/by/4.0/" rel="license noopener" target="_blank">'
        'Creative Commons Attribution 4.0</a> licence, as '
        '<a href="/data/journey-times.csv">CSV</a> and '
        '<a href="/data/journey-times.json">JSON</a>. Journalists and researchers are '
        'welcome to reuse it with a link to RailReach. The '
        '<a href="/about/">methodology</a> sets out exactly how each figure is measured '
        'and where it should not be relied on.</p>\n'
        '<p class="cite-block">RailReach, &ldquo;Best commuter towns to London&rdquo;, '
        + REVIEW_DATE + '. ' + SITE + '/' + slug + '/</p>\n\n'

        '<h2>Frequently asked questions</h2>\n' + faqs_html + '\n\n'
        '<p class="cta-line">See these towns on the '
        '<a href="/">interactive map</a>, or browse by '
        '<a href="/30-minute-commute-to-london/">commute length</a>.</p>\n'
        + data_note() + '\n</div>\n</main>\n'
        '<script type="application/ld+json">' + ld + '</script>\n'
        + LEAFLET_JS
        + '<script src="/assets/js/map-ui.js"></script>\n'
        '<script>' + map_js + '</script>\n'
        + site_footer(total))

    html = head(
        title="Best Commuter Towns to London 2026 | Ranked by Real Peak Journey Time",
        desc="The " + str(len(rows)) + " best commuter towns to London, ranked by the journey "
             "you actually get in the morning peak rather than the fastest train of the day. "
             "Measured from 2026 timetables.",
        canonical=SITE + "/" + slug + "/",
        og_title="Best commuter towns to London, ranked by real journey time",
        og_desc="Ranked on the median peak commute, not the fastest train of the day. "
                + str(len(rows)) + " towns, measured from 2026 timetable data.",
        map_h="420px", md=False, leaflet=True,
    ) + body

    outdir = os.path.join(BASE, slug)
    os.makedirs(outdir, exist_ok=True)
    write_html(os.path.join(outdir, 'index.html'), html)
    print("  wrote /" + slug + "/ (" + str(len(rows)) + " towns ranked, "
          + str(len(gaps)) + " gap rows)")
    return slug


def generate_peak_gap(terminals, stations, total):
    """The one statistic this site has that nobody else publishes.

    Every property listing and town guide quotes the fastest train of the day.
    Nothing quotes the one people actually catch, because computing it needs
    the whole timetable rather than a single best-case lookup. This page is
    that comparison, and it is the page most likely to be worth citing.
    """
    global REPORT_SUBJECT
    REPORT_SUBJECT = ''
    slug = PEAK_GAP_SLUG
    rows = peak_gaps(stations)
    if not rows:
        return
    st = peak_gap_stats(rows)
    worst = rows[:25]

    def town_link(r):
        return '<a href="/stations/' + r['slug'] + '/">' + esc(r['name']) + '</a>'

    worst_rows = '\n'.join(
        '<tr><td>' + town_link(r) + '</td>'
        '<td>' + str(r['fastest']) + ' min</td>'
        '<td><strong>' + str(r['typical']) + ' min</strong></td>'
        '<td class="gap-wide">+' + str(r['gap']) + ' min</td>'
        '<td><a href="/terminals/' + TERMINAL_META[r['code']]['slug'] + '/">'
        + TERMINAL_META[r['code']]['name'] + '</a></td></tr>'
        for r in worst)

    def band_label(lo, hi):
        if lo == hi:
            return 'No difference'
        if hi >= 99:
            return str(lo) + ' minutes or more'
        return str(lo) + ' to ' + str(hi) + ' minutes'

    band_rows = '\n'.join(
        '<tr><td>' + band_label(lo, hi) + '</td><td>' + str(n) + '</td>'
        '<td>' + ('%.0f' % (100.0 * n / st['n'])) + '%</td></tr>'
        for lo, hi, n in st['bands'])

    # Per terminal, over every direct route rather than one row per station:
    # the question is which approaches into London degrade, and a terminal with
    # 136 measured routes should not be represented by 30 of them.
    per_term = {}
    for s2 in stations:
        for code, j in s2['journeys'].items():
            if not j.get('direct'):
                continue
            tp, m = j.get('typicalPeakMins'), j.get('mins')
            if tp is None or m is None:
                continue
            per_term.setdefault(code, []).append(tp - m)
    term_stats = []
    for code, v in per_term.items():
        term_stats.append((statistics.median(v), sum(v) / len(v), len(v), code))
    term_stats.sort(key=lambda t: (-t[0], -t[1]))
    term_rows = '\n'.join(
        '<tr><td><a href="/terminals/' + TERMINAL_META[c]['slug'] + '/">'
        + TERMINAL_META[c]['name'] + '</a></td>'
        '<td><strong>+' + ('%g' % med) + ' min</strong></td>'
        '<td>+' + ('%.1f' % mean) + ' min</td><td>' + str(n) + '</td>'
        '<td>' + TERMINAL_META[c]['operators'] + '</td></tr>'
        for med, mean, n, c in term_stats)

    top = rows[0]
    headline = (str(st['slower']) + ' of ' + str(st['n'])
                + ' direct commuter routes into London are slower in the morning '
                'peak than the fastest train the timetable advertises. None are faster.')

    faqs_html = (
        '<h3>How much longer does a London commute take in rush hour?</h3>\n'
        '<p>On the median route, ' + minutes(st['median']) + ' longer than the fastest '
        'train of the day. That is the middle of a wide spread: ' + str(st['same'])
        + ' routes match their best train in the peak, while ' + str(st['ten_plus'])
        + ' lose ten minutes or more and ' + str(st['fifteen_plus']) + ' lose fifteen '
        'or more. The widest is ' + esc(top['name']) + ', at +' + str(top['gap'])
        + '.</p>\n'
        '<h3>Why is the advertised journey time different from the real one?</h3>\n'
        '<p>Because the advertised figure is the quickest service of the day, and that '
        'train is usually not one you can commute on. It may be a single fast working, '
        'or run outside the peak, or skip the stops that make the peak services slower. '
        'The figure on this page is the median of direct trains arriving in London '
        'between 07:00 and 09:30, which is the service a commuter actually boards.</p>\n'
        '<h3>Which London terminal has the worst peak penalty?</h3>\n'
        '<p>' + TERMINAL_META[term_stats[0][3]]['name'] + ', at a median of +'
        + str(term_stats[0][0]) + ' minutes across ' + str(term_stats[0][2])
        + ' measured routes. Terminals with few routes are noisier than the large ones: '
        'read the count column alongside the median.</p>\n'
        '<h3>Does this account for delays?</h3>\n'
        '<p>No, and that matters. Every figure here is scheduled time from published '
        'timetables. Actual performance is worse again, because cancellations and '
        'delays fall hardest on exactly the peak services measured here. Treat this as '
        'the gap that exists even when everything runs to plan.</p>\n'
        '<h3>How was this measured?</h3>\n'
        '<p>From Darwin timetable files published by the Rail Delivery Group under the '
        'Open Government Licence, across ' + str(len(SAMPLE_DAYS)) + ' midweek days '
        '(' + ', '.join(SAMPLE_DAYS) + '). For each station the quickest direct route '
        'into a London terminal is compared with the median direct service arriving '
        'there between 07:00 and 09:30. Routes whose quickest option requires a change '
        'are excluded, because the peak median counts direct services only and '
        'comparing the two would measure the change rather than the peak. Routes with '
        'fewer than ' + ('%g' % BEST_MIN_TPH) + ' peak trains an hour are excluded too, '
        'because a median over a handful of services is not one.</p>')

    ld = json.dumps([
        json.loads(breadcrumb_ld([("RailReach", "/"),
                                  ("Peak commute penalty", "/" + slug + "/")])),
        json.loads(faq_ld_from_html(faqs_html)),
        {"@context": "https://schema.org", "@type": "Dataset",
         "name": "The peak commute penalty: advertised against actual London train times",
         "description": headline,
         "url": SITE + "/" + slug + "/",
         "license": "https://creativecommons.org/licenses/by/4.0/",
         "isAccessibleForFree": True,
         "creator": {"@type": "Organization", "name": "RailReach", "url": SITE + "/"},
         "dateModified": REVIEW_DATE,
         "distribution": [
             {"@type": "DataDownload", "encodingFormat": "text/csv",
              "contentUrl": SITE + "/data/journey-times.csv"},
             {"@type": "DataDownload", "encodingFormat": "application/json",
              "contentUrl": SITE + "/data/journey-times.json"}]},
    ], indent=0)

    body = (
        '\n<body>\n' + site_header('') + '\n'
        + crumbs([("RailReach", "/"), ("Peak commute penalty", None)]) + '\n'
        '<main id="content" class="page-content">\n<div class="wrap">\n'
        '<h1>The peak commute penalty</h1>\n'
        '<p class="lede">' + headline + ' The median route loses '
        + minutes(st['median']) + '; ' + str(st['fifteen_plus'])
        + ' lose fifteen or more.</p>\n'
        '<p class="lede-links">Every property listing quotes the fastest train of the '
        'day. This is what the same journey costs at eight in the morning, measured '
        'across ' + str(st['n']) + ' stations. Browse the '
        '<a href="/">interactive map</a> or the '
        '<a href="/best-commuter-towns-to-london/">town ranking</a>.</p>\n\n'

        '<h2>The finding</h2>\n'
        '<p>For every station with a direct London service running at least '
        + ('%g' % BEST_MIN_TPH) + ' trains an hour in the peak, RailReach holds two '
        'numbers: the quickest direct train of the day, which is the figure that ends '
        'up in listings, and the median direct train arriving in London between 07:00 '
        'and 09:30, which is the one a commuter catches. Comparing them across '
        + str(st['n']) + ' stations:</p>\n'
        '<ul class="finding-list">\n'
        '<li><strong>' + str(st['slower']) + ' of ' + str(st['n'])
        + '</strong> routes are slower in the peak than advertised.</li>\n'
        '<li><strong>None</strong> are faster.</li>\n'
        '<li>The median penalty is <strong>' + minutes(st['median'])
        + '</strong>; the mean is ' + ('%.1f' % st['mean']) + '.</li>\n'
        '<li><strong>' + str(st['fifteen_plus']) + ' stations</strong> lose fifteen '
        'minutes or more. The worst is ' + esc(top['name']) + ', advertised at '
        + str(top['fastest']) + ' minutes into '
        + london(TERMINAL_META[top['code']]['name']) + ' and typically taking '
        + str(top['typical']) + '.</li>\n'
        '</ul>\n'
        '<p>A median is always at least as long as the minimum, so some gap is '
        'arithmetic rather than a finding. What is worth reporting is the size, and '
        'the spread.</p>\n'
        '<div class="table-scroll">\n<table>\n'
        '<caption>How far the typical peak journey exceeds the advertised fastest</caption>\n'
        '<thead><tr><th>Difference</th><th>Stations</th><th>Share</th></tr></thead>\n'
        '<tbody>\n' + band_rows + '\n</tbody>\n</table>\n</div>\n\n'

        '<h2>Where the gap is widest</h2>\n'
        '<p>The twenty-five stations whose advertised journey most overstates the '
        'commute. Each links to its own page, where the peak figure sits beside the '
        'frequency it is drawn from.</p>\n'
        '<div class="table-scroll">\n<table>\n'
        '<caption>Stations ranked by the gap between advertised and typical peak journey time</caption>\n'
        '<thead><tr><th>Station</th><th>Advertised fastest</th><th>Typical peak</th>'
        '<th>Difference</th><th>Terminal</th></tr></thead>\n'
        '<tbody>\n' + worst_rows + '\n</tbody>\n</table>\n</div>\n\n'

        '<h2>By London terminal</h2>\n'
        '<p>Measured across every direct route into each terminal, not one row per '
        'station, so a terminal with many routes is represented by all of them. The '
        'count column matters: a median over twenty-six routes is a much weaker claim '
        'than one over a hundred and thirty-six.</p>\n'
        '<div class="table-scroll">\n<table>\n'
        '<caption>Median and mean peak penalty by London terminal</caption>\n'
        '<thead><tr><th>Terminal</th><th>Median penalty</th><th>Mean</th>'
        '<th>Routes measured</th><th>Operators</th></tr></thead>\n'
        '<tbody>\n' + term_rows + '\n</tbody>\n</table>\n</div>\n\n'

        '<h2>What this does not measure</h2>\n'
        '<p>Scheduled time only. Delays and cancellations are not in the timetable '
        'feed, so the real gap is wider than this page reports: disruption falls '
        'hardest on the peak services measured here, not on the off-peak fast train '
        'that sets the advertised figure.</p>\n'
        '<p>Nor does it measure crowding, whether you get a seat, or what a season '
        'ticket costs. It is one comparison, made carefully, between two numbers drawn '
        'from the same timetable.</p>\n'
        '<p>Two exclusions, both of which shrink the table and are worth stating '
        'rather than burying. Routes whose quickest option involves a change are out: '
        'the peak median counts direct services only, so including them would compare '
        'a changed journey against a direct one and report the change as a peak '
        'penalty. That drops '
        + str(PEAK_GAP_EXCLUDED['indirect']) + ' stations.</p>\n'
        '<p>Routes with fewer than ' + ('%g' % BEST_MIN_TPH) + ' trains an hour in the '
        'peak are also out, dropping a further '
        + str(PEAK_GAP_EXCLUDED['thin']) + '. This page ranks on a median, and a median '
        'over two trains a day is an anecdote wearing a statistic\u2019s clothes. An '
        'earlier version of this table was led by a station whose figure rested on six '
        'services across three days; the number was correct and it should not have been '
        'the headline. The threshold is the one the '
        '<a href="/best-commuter-towns-to-london/">town ranking</a> already uses for the '
        'same reason.</p>\n'
        '<p>Between them the two exclusions leave ' + str(st['n']) + ' of the '
        + str(total) + ' stations on the site.</p>\n\n'

        '<h2>Citing this analysis</h2>\n'
        '<p>The underlying dataset is published under a '
        '<a href="https://creativecommons.org/licenses/by/4.0/" rel="license noopener" target="_blank">'
        'Creative Commons Attribution 4.0</a> licence, as '
        '<a href="/data/journey-times.csv">CSV</a> and '
        '<a href="/data/journey-times.json">JSON</a>; both carry the fastest, fastest '
        'direct and typical peak figures this page compares, so the analysis can be '
        'reproduced in full. Journalists and researchers are welcome to reuse it with '
        'a link to RailReach. The <a href="/about/">methodology</a> sets out how each '
        'figure is measured and where it should not be relied on.</p>\n'
        '<p class="cite-block">RailReach, &ldquo;The peak commute penalty&rdquo;, '
        + REVIEW_DATE + '. ' + SITE + '/' + slug + '/</p>\n\n'

        '<h2>Frequently asked questions</h2>\n' + faqs_html + '\n\n'
        '<p class="cta-line">See the '
        '<a href="/best-commuter-towns-to-london/">towns ranked by real peak time</a>, '
        'or explore all ' + str(total) + ' stations on the '
        '<a href="/">map</a>.</p>\n'
        + data_note() + '\n</div>\n</main>\n'
        '<script type="application/ld+json">' + ld + '</script>\n'
        + site_footer(total))

    html = head(
        title="The Peak Commute Penalty | Advertised vs Real London Train Times",
        desc=headline + " Median penalty " + minutes(st['median'])
             + ", measured from 2026 timetables across " + str(st['n']) + " stations.",
        canonical=SITE + "/" + slug + "/",
        og_title="The peak commute penalty: what London trains really take at 8am",
        og_desc=headline,
        md=False,
        leaflet=False,
    ) + body

    outdir = os.path.join(BASE, slug)
    os.makedirs(outdir, exist_ok=True)
    write_html(os.path.join(outdir, 'index.html'), html)
    print("  wrote /" + slug + "/ (" + str(st['n']) + " stations, median +"
          + ('%g' % st['median']) + ", " + str(st['fifteen_plus']) + " at 15+)")
    return slug


# ── Timetable change page ──────────────────────────────────────────────────
# Built only when _build/data/timetable-diff.json exists, which is the output
# of timetable-diff.py. No diff, no page: a timetable-change story with
# nothing measured behind it is the kind of thing this site exists not to
# publish.
TIMETABLE_DIFF = os.path.join(BASE, '_build', 'data', 'timetable-diff.json')
TIMETABLE_SLUG = 'timetable-change'


def _season(iso):
    """"December 2026" from an ISO date, for a page title people will search."""
    y, m = int(iso[:4]), int(iso[5:7])
    names = ('January', 'February', 'March', 'April', 'May', 'June', 'July',
             'August', 'September', 'October', 'November', 'December')
    return f'{names[m - 1]} {y}'


def generate_timetable_change(terminals, stations, total):
    """What the timetable change actually did, station by station.

    The twice-yearly change is covered everywhere from the operator's press
    release and nowhere from measurement, because measuring it needs a
    before and an after. stations.json is versioned, so git is the archive.
    """
    global REPORT_SUBJECT
    REPORT_SUBJECT = ''
    if not os.path.exists(TIMETABLE_DIFF):
        return None
    with open(TIMETABLE_DIFF) as f:
        d = json.load(f)

    after_rev = d['after'].get('lastReviewed') or REVIEW_DATE
    before_rev = d['before'].get('lastReviewed') or ''
    season = _season(after_rev)
    slug = TIMETABLE_SLUG
    sm = d['summary']
    peak = d['movers']['peak']
    fast = d['movers']['fastest']

    if not peak and not fast and not sm['new_routes']:
        print(f"  skipped /{slug}/ (diff shows no change worth a page)")
        return None

    def link(m):
        sl = STATION_SLUGS.get(m['station'])
        nm = esc(m['station'])
        return f'<a href="/stations/{sl}/">{nm}</a>' if sl else nm

    def rows(movers, n=25):
        return '\n'.join(
            '<tr><td>' + link(m) + '</td>'
            '<td><a href="/terminals/' + TERMINAL_META[m['code']]['slug'] + '/">'
            + TERMINAL_META[m['code']]['name'] + '</a></td>'
            '<td>' + str(m['before']) + ' min</td>'
            '<td><strong>' + str(m['after']) + ' min</strong></td>'
            '<td class="gap-wide">' + ('%+d' % m['delta']) + ' min</td></tr>'
            for m in movers[:n])

    faster = [m for m in peak if m['delta'] < 0]
    slower = [m for m in peak if m['delta'] > 0]

    term_rows = '\n'.join(
        '<tr><td><a href="/terminals/' + TERMINAL_META[t['code']]['slug'] + '/">'
        + TERMINAL_META[t['code']]['name'] + '</a></td>'
        '<td>' + str(t['faster']) + '</td><td>' + str(t['slower']) + '</td>'
        '<td class="gap-wide">' + ('%+g' % t['median_delta']) + ' min</td></tr>'
        for t in d['by_terminal'])

    headline = (
        f"{len(faster)} commuter routes into London got quicker in the "
        f"{season} timetable and {len(slower)} got slower, measured on the "
        f"service a commuter actually catches."
    )

    faqs_html = (
        f'<h3>Did the {season} timetable change make my commute faster?</h3>\n'
        f'<p>Across {sm["routes_compared"]} routes measured both before and after, '
        f'{len(faster)} improved in the morning peak and {len(slower)} got worse. '
        f'{sm["unchanged"]} were unchanged. Find your station in the tables above, '
        f'or on its own page.</p>\n'
        f'<h3>Why does this differ from the operator’s announcement?</h3>\n'
        f'<p>Operators describe what they have added. This compares the whole '
        f'timetable before against the whole timetable after, including the '
        f'services that were removed or retimed, and reports the median peak '
        f'journey rather than the fastest train of the day.</p>\n'
        f'<h3>How was this measured?</h3>\n'
        f'<p>Two measured snapshots of the same {len(TERMINAL_META)} London '
        f'terminals, computed from Darwin timetable files published by the Rail '
        f'Delivery Group. Before: {", ".join(d["before"]["sampleDays"]) or "earlier sample"}. '
        f'After: {", ".join(d["after"]["sampleDays"]) or "current sample"}. Scheduled '
        f'times only, so this is what the timetable promises, not what ran.</p>')

    ld = json.dumps([
        json.loads(breadcrumb_ld([("RailReach", "/"),
                                  (f"{season} timetable change", f"/{slug}/")])),
        json.loads(faq_ld_from_html(faqs_html)),
        webpage_ld(f"{season} timetable change: what moved", headline,
                   f"{SITE}/{slug}/", "London commuter journey times before and after"),
    ], indent=0)

    def table(title, note, caption, movers, head):
        if not movers:
            return ''
        return ('<h2>' + title + '</h2>\n<p>' + note + '</p>\n'
                '<div class="table-scroll">\n<table>\n<caption>' + caption + '</caption>\n'
                '<thead><tr>' + head + '</tr></thead>\n<tbody>\n'
                + rows(movers) + '\n</tbody>\n</table>\n</div>\n\n')

    head_cols = ('<th>Station</th><th>Terminal</th><th>Before</th><th>After</th>'
                 '<th>Change</th>')

    body = (
        '\n<body>\n' + site_header('') + '\n'
        + crumbs([("RailReach", "/"), (f"{season} timetable change", None)]) + '\n'
        '<main id="content" class="page-content">\n<div class="wrap">\n'
        '<h1>' + season + ' timetable change: what actually moved</h1>\n'
        '<p class="lede">' + headline + '</p>\n'
        '<p class="lede-links">Measured before and after from the same source, '
        'across ' + str(sm['routes_compared']) + ' routes. Browse the '
        '<a href="/">map</a> or see how far advertised times sit from real ones on '
        'the <a href="/' + PEAK_GAP_SLUG + '/">peak penalty</a> page.</p>\n\n'

        '<h2>The change in one table</h2>\n'
        '<div class="table-scroll">\n<table>\n'
        '<caption>Routes measured before and after the ' + season + ' change</caption>\n'
        '<thead><tr><th>Measure</th><th>Quicker</th><th>Slower</th><th>Unchanged</th></tr></thead>\n'
        '<tbody>\n'
        '<tr><td>Typical peak journey</td><td>' + str(sm['peak_faster']) + '</td>'
        '<td>' + str(sm['peak_slower']) + '</td><td>' + str(sm['unchanged']) + '</td></tr>\n'
        '<tr><td>Fastest advertised</td><td>' + str(sm['fastest_faster']) + '</td>'
        '<td>' + str(sm['fastest_slower']) + '</td><td></td></tr>\n'
        '</tbody>\n</table>\n</div>\n'
        '<p>The two rows move independently, and the first is the one that matters. '
        'Adding a single early express improves the advertised figure and changes '
        'nothing about the 08:10.</p>\n\n'

        + table('Where the peak got worse',
                'Ranked by how much longer the median peak journey now takes.',
                'Routes whose typical peak journey got longer', slower, head_cols)
        + table('Where the peak got better',
                'The improvements, on the same measure.',
                'Routes whose typical peak journey got shorter', faster, head_cols)
        + ('<h2>By London terminal</h2>\n'
           '<p>Net effect on each approach into London.</p>\n'
           '<div class="table-scroll">\n<table>\n'
           '<caption>Peak journey changes by terminal</caption>\n'
           '<thead><tr><th>Terminal</th><th>Routes quicker</th><th>Routes slower</th>'
           '<th>Median change</th></tr></thead>\n<tbody>\n' + term_rows
           + '\n</tbody>\n</table>\n</div>\n\n' if term_rows else '')

        + ('<h2>New routes</h2>\n<p>' + str(sm['new_routes'])
           + ' station-to-terminal pairs are timed in this release that were not '
           'before. That can mean a genuinely new service or simply one that now '
           'falls inside the 90-minute threshold.</p>\n\n' if sm['new_routes'] else '')

        + '<h2>What this does and does not show</h2>\n'
        '<p>Scheduled times, before and after, from the same source and the same '
        'method. It is what the timetable promises, not what ran: delays, '
        'cancellations and engineering work are not in the feed, and a change that '
        'looks small here can feel large on a platform.</p>\n'
        '<p>Both snapshots are midweek samples. A route whose service pattern varies '
        'through the week is represented by those days and no others.</p>\n\n'

        '<h2>Citing this comparison</h2>\n'
        '<p>Both datasets are published under a '
        '<a href="https://creativecommons.org/licenses/by/4.0/" rel="license noopener" target="_blank">'
        'Creative Commons Attribution 4.0</a> licence, as '
        '<a href="/data/journey-times.csv">CSV</a> and '
        '<a href="/data/journey-times.json">JSON</a>. Journalists are welcome to '
        'reuse this with a link to RailReach, and the '
        '<a href="/about/">methodology</a> sets out how each figure is measured.</p>\n'
        '<p class="cite-block">RailReach, &ldquo;' + season + ' timetable change: what '
        'actually moved&rdquo;, ' + after_rev + '. ' + SITE + '/' + slug + '/</p>\n\n'

        '<h2>Frequently asked questions</h2>\n' + faqs_html + '\n\n'
        + data_note() + '\n</div>\n</main>\n'
        '<script type="application/ld+json">' + ld + '</script>\n'
        + site_footer(total))

    html = head(
        title=season + " Timetable Change | What Changed for London Commuters",
        desc=headline + " Measured before and after from Rail Delivery Group "
             "timetable data.",
        canonical=SITE + "/" + slug + "/",
        og_title=season + " timetable change: what actually moved",
        og_desc=headline,
        md=False, leaflet=False,
    ) + body

    outdir = os.path.join(BASE, slug)
    os.makedirs(outdir, exist_ok=True)
    write_html(os.path.join(outdir, 'index.html'), html)
    print(f"  wrote /{slug}/ ({season}: {len(faster)} quicker, {len(slower)} slower"
          f"{', ' + str(sm['new_routes']) + ' new routes' if sm['new_routes'] else ''})")
    return slug


def generate_commute_pages(terminals, stations, total):
    """A page per journey-time band, listing everywhere inside it."""
    global REPORT_SUBJECT
    REPORT_SUBJECT = ''
    written = []
    for cap, framing in COMMUTE_BANDS:
        rows = []
        for s in stations:
            best = None
            for code, j in s['journeys'].items():
                m = j.get('mins')
                if m is None or m > cap:
                    continue
                if best is None or m < best[0]:
                    best = (m, code, j)
            if best:
                rows.append((best[0], s['name'], best[1], best[2]))
        rows.sort(key=lambda r: (r[0], r[1]))
        if not rows:
            continue

        by_term = {}
        for mins, name, code, j in rows:
            by_term.setdefault(code, []).append((mins, name))

        slug = str(cap) + '-minute-commute-to-london'
        direct_n = sum(1 for r in rows if r[3].get('direct'))
        fastest = rows[0]

        table = '\n'.join(
            '<tr><td><a href="/stations/' + STATION_SLUGS[name] + '/">' + esc(name) + '</a></td>'
            + '<td>' + badge(mins) + '</td><td>' + TERMINAL_META[code]['name'] + '</td>'
            + '<td>' + ('Direct' if j.get('direct')
                        else 'Change at ' + esc(str(j.get('changeAt') or 'one station'))) + '</td></tr>'
            for mins, name, code, j in rows)

        term_sections = '\n'.join(
            '<h3>' + TERMINAL_META[c]['name'] + ' <span class="muted">' + str(len(v))
            + (' stations' if len(v) != 1 else ' station') + '</span></h3>\n<p>'
            + ', '.join(esc(n) + ' (' + str(m) + ' min)' for m, n in sorted(v)[:12])
            + (' and more.' if len(v) > 12 else '.') + '</p>'
            for c, v in sorted(by_term.items(), key=lambda kv: -len(kv[1])))

        faqs_html = (
            '<h3>How many places are within a ' + str(cap) + ' minute commute to London?</h3>\n'
            '<p>' + str(len(rows)) + ' stations reach a London terminal in ' + str(cap)
            + ' minutes or less on a weekday, across ' + str(len(by_term)) + ' of the '
            + str(len(TERMINAL_META)) + ' main line terminals. ' + str(direct_n)
            + ' of them are direct, with no change of train.</p>\n'
            '<h3>Which is the fastest?</h3>\n'
            '<p>' + esc(fastest[1]) + ', at ' + str(fastest[0]) + ' minutes into '
            + TERMINAL_META[fastest[2]]['name'] + '.</p>\n'
            '<h3>Are these times realistic?</h3>\n'
            '<p>They are the quickest scheduled weekday journey, so a best case rather '
            'than a typical morning. Each station page shows the typical peak time '
            'alongside, which is the more useful number when judging a daily commute.</p>')

        ld = json.dumps([
            json.loads(breadcrumb_ld([("RailReach", "/"),
                                      (str(cap) + " minute commute", "/" + slug + "/")])),
            json.loads(faq_ld_from_html(faqs_html)),
            {"@context": "https://schema.org", "@type": "ItemList",
             "name": "Stations within a " + str(cap) + " minute commute of London",
             "itemListElement": [
                 {"@type": "ListItem", "position": i + 1, "name": n,
                  "url": SITE + "/stations/" + STATION_SLUGS[n] + "/"}
                 for i, (_, n, _, _) in enumerate(rows[:100])]},
        ], indent=0)

        body = (
            '\n<body>\n' + site_header('') + '\n'
            + crumbs([("RailReach", "/"), (str(cap) + " minute commute", None)]) + '\n'
            '<main id="content" class="page-content">\n<div class="wrap">\n'
            '<h1>' + str(cap) + ' minute commute to London</h1>\n'
            '<p class="lede">' + str(len(rows)) + ' stations reach a London terminal within '
            + str(cap) + ' minutes on a weekday. ' + framing
            + ' Times are the fastest scheduled service, measured from published timetables.</p>\n\n'
            '<h2>Every station within ' + str(cap) + ' minutes</h2>\n'
            '<p class="section-note">Ranked by journey time. ' + str(direct_n) + ' of the '
            + str(len(rows)) + ' are direct.</p>\n'
            '<div class="table-scroll">\n<table>\n'
            '<caption>Stations within a ' + str(cap) + ' minute commute of London</caption>\n'
            '<thead><tr><th>Station</th><th>Fastest</th><th>To terminal</th><th>Direct?</th></tr></thead>\n'
            '<tbody>\n' + table + '\n</tbody>\n</table>\n</div>\n\n'
            '<h2>By London terminal</h2>\n' + term_sections + '\n\n'
            '<h2>Frequently asked questions</h2>\n' + faqs_html + '\n\n'
            '<p class="cta-line">' + _band_links(cap) + '</p>\n'
            '<p class="cta-line"><a href="/">See these stations on the map &rarr;</a></p>\n'
            + data_note() + '\n</div>\n</main>\n'
            '<script type="application/ld+json">' + ld + '</script>\n'
            + site_footer(total))

        html = head(
            title=str(cap) + " Minute Commute to London | " + str(len(rows)) + " Places to Live | RailReach",
            desc="Every station within a " + str(cap) + " minute train commute of London: "
                 + str(len(rows)) + " places ranked by journey time, with the terminal each "
                 "reaches and whether the train is direct.",
            canonical=SITE + "/" + slug + "/",
            og_title=str(cap) + " minute commute to London | RailReach",
            og_desc=str(len(rows)) + " stations within " + str(cap)
                    + " minutes of a London terminal, ranked by journey time.",
            md=False, leaflet=False,
        ) + body

        outdir = os.path.join(BASE, slug)
        os.makedirs(outdir, exist_ok=True)
        write_html(os.path.join(outdir, 'index.html'), html)
        written.append((slug, len(rows)))
        print("  wrote /" + slug + "/ (" + str(len(rows)) + " stations)")
    return written


def generate_station_hub(page_info, total):
    global REPORT_SUBJECT
    REPORT_SUBJECT = ''
    """page_info: {station_name: (fastest_mins, fastest_terminal)}"""
    ordered = sorted(page_info.items(), key=lambda kv: kv[1][0])
    featured = sorted(((n, v) for n, v in page_info.items() if n in FEATURED),
                      key=lambda kv: kv[1][0])
    cards = '\n'.join(
        f'<li><a class="card" href="/stations/{STATION_SLUGS[name]}/">'
        f'<span class="card-title">{esc(short_name(name))}</span>'
        f'<span class="card-meta">{badge(mins)} to {term}</span></a></li>'
        for name, (mins, term) in featured)

    rows = '\n'.join(
        f'<tr><td><a href="/stations/{STATION_SLUGS[name]}/">{esc(name)}</a></td>'
        f'<td>{badge(mins)}</td><td>{term}</td></tr>'
        for name, (mins, term) in ordered)

    fastest = ordered[0]
    under30 = [n for n, (m, _) in ordered if m < 30]

    faqs_html = f"""<h3>Which commuter towns are closest to London by train?</h3>
<p>Of the towns with a full RailReach guide, {len(under30)} are within 30 minutes of a London terminal: {', '.join(under30)}. The quickest is {fastest[0]} at {fastest[1][0]} minutes into {fastest[1][1]}.</p>
<h3>How do I compare two commuter towns?</h3>
<p>Each station page lists every London terminal that town can reach, the journey time, whether the train is direct, and the operator, so two towns can be compared on identical measures.</p>
<h3>Does RailReach cover every UK station?</h3>
<p>RailReach covers the {total} stations that reach a London main line terminal within 90 minutes, and every one has its own journey guide. Stations beyond that threshold are outside a practical daily commute and are not included.</p>"""

    ld = json.dumps([
        json.loads(breadcrumb_ld([("RailReach", "/"), ("Stations", "/stations/")])),
        json.loads(faq_ld_from_html(faqs_html)),
        {"@context": "https://schema.org", "@type": "ItemList",
         "name": "London commuter station guides",
         "itemListElement": [
             {"@type": "ListItem", "position": i + 1, "name": name,
              "url": f"{SITE}/stations/{STATION_SLUGS[name]}/"}
             for i, (name, _) in enumerate(ordered)]},
    ], indent=0)

    html = head(
        title="Commuter Stations to London | Journey Times by Town | RailReach",
        desc=f"Every one of {len(ordered)} stations within 90 minutes of London, ranked by journey time: fastest terminal, direct services and nearby alternatives.",
        canonical=f"{SITE}/stations/",
        og_title="Commuter Stations to London | RailReach",
        og_desc="London commuter towns ranked by fastest train journey time.",
        md=False,
        leaflet=False,
    ) + f'''
<body>
{site_header('stations')}
{crumbs([("RailReach", "/"), ("Stations", None)])}
<main id="content" class="page-content">
<div class="wrap">
<h1>London commuter stations</h1>
<p class="lede">A journey guide for every one of the {len(ordered)} stations that reach a London terminal within 90 minutes, ranked by fastest route. The <a href="/">interactive map</a> shows the same data geographically.</p>

<h2>Popular commuter towns</h2>
<p>The most searched destinations, ranked by fastest journey into London.</p>
<ul class="link-grid">
{cards}
</ul>

<h2>Commutes by journey time</h2>
<p>Every station within a set commute of London, ranked: <a href="/30-minute-commute-to-london/">30 minutes</a>, <a href="/45-minute-commute-to-london/">45 minutes</a> or <a href="/60-minute-commute-to-london/">60 minutes</a>. Or see the <a href="/best-commuter-towns-to-london/">best commuter towns ranked by real peak journey time</a>.</p>

<h2>Every station, ranked</h2>
<p class="section-note">All {len(ordered)} stations with a journey into London under 90 minutes.</p>
<div class="station-filter" id="station-filter" hidden>
<label for="station-filter-input">Find a station</label>
<input type="search" id="station-filter-input" placeholder="Station or terminal, e.g. Reading" autocomplete="off" spellcheck="false">
<p class="station-filter-count" id="station-filter-count" role="status" aria-live="polite"></p>
</div>
<p class="station-filter-empty" id="station-filter-empty" hidden>No station matches that. Try part of the name, or the name of the London terminal.</p>
<div class="table-scroll">
<table id="station-table">
<caption>Commuter towns ranked by fastest journey into London</caption>
<thead><tr><th>Station</th><th>Fastest journey</th><th>To terminal</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>
</div>
{STATION_FILTER_JS}

<h2>Frequently asked questions</h2>
{faqs_html}

{data_note()}
</div>
</main>
<script type="application/ld+json">{ld}</script>
{site_footer(total)}'''

    outdir = os.path.join(BASE, 'stations')
    os.makedirs(outdir, exist_ok=True)
    write_html(os.path.join(outdir, 'index.html'), html)
    print("  wrote stations/index.html")


def generate_about(stations, counts, total, n_station_pages):
    global REPORT_SUBJECT
    REPORT_SUBJECT = ''
    op_list = sorted({o.strip() for m in TERMINAL_META.values() for o in m['operators'].split(',')})
    pairs = sum(len(s['journeys']) for s in stations)
    direct = sum(1 for s in stations for j in s['journeys'].values() if j.get('direct'))

    faqs_html = f"""<h3>Where does RailReach get its journey times?</h3>
<p>Times are computed from Darwin Timetable Files, published by the Rail Delivery Group through the Rail Data Marketplace under the Open Government Licence, covering {', '.join(op_list[:6])} and others. Journeys were measured across three midweek days and matched to stations by TIPLOC.</p>
<h3>Are these live train times?</h3>
<p>No. RailReach is a planning tool, not a live departure board. Times do not account for engineering works, strikes or day-to-day disruption. Check National Rail or your operator before travelling.</p>
<h3>What is the difference between fastest and typical peak?</h3>
<p>The quickest journey a commuter could reasonably expect on a normal weekday, rather than a one-off record time or an average across all services. Off-peak and weekend journeys are often slower.</p>
<h3>What counts as a direct train?</h3>
<p>A service running from the origin station to the London terminal without requiring the passenger to change trains. Where a change is needed, the time includes a realistic interchange allowance and the route is marked accordingly.</p>
<h3>Why is the cut-off 90 minutes?</h3>
<p>Ninety minutes each way is the practical outer limit of a daily commute for most people. Stations beyond that threshold are excluded from the dataset.</p>
<h3>Can I reuse this data?</h3>
<p>Yes. The journey time dataset is published under a Creative Commons Attribution 4.0 licence. Please credit RailReach and link back to this site.</p>"""

    ld = json.dumps([
        json.loads(breadcrumb_ld([("RailReach", "/"), ("About the data", "/about/")])),
        json.loads(faq_ld_from_html(faqs_html)),
        {"@context": "https://schema.org", "@type": "Dataset",
         "name": "UK Train Journey Times to London Terminals 2026",
         "description": f"Journey times from {total} UK stations to {len(TERMINAL_META)} London terminals, computed from Darwin Timetable Files published by the Rail Delivery Group.",
         "url": f"{SITE}/about/",
         "license": "https://creativecommons.org/licenses/by/4.0/",
         "creator": {"@type": "Organization", "name": "RailReach", "url": SITE + "/"},
         "temporalCoverage": "2026",
         "dateModified": REVIEW_DATE,
         "spatialCoverage": {"@type": "Place", "name": "England and Wales"},
         "isAccessibleForFree": True,
         "keywords": ["train journey times", "London commute", "commuter towns",
                      "rail timetable", "United Kingdom", "peak journey time"],
         # Without distribution the schema announces a dataset and then gives
         # no way to fetch it: Google Dataset Search and every data-aware
         # crawler read this field to find the actual files. They existed and
         # were linked only from prose.
         "distribution": [
             {"@type": "DataDownload", "encodingFormat": "application/json",
              "contentUrl": f"{SITE}/data/journey-times.json",
              "name": "Journey times, JSON"},
             {"@type": "DataDownload", "encodingFormat": "text/csv",
              "contentUrl": f"{SITE}/data/journey-times.csv",
              "name": "Journey times, CSV"},
             {"@type": "DataDownload", "encodingFormat": "text/markdown",
              "contentUrl": f"{SITE}/llms-full.txt",
              "name": "Full dataset as plain text"},
         ],
         "measurementTechnique": METHOD_LABEL or
             "Computed from published Darwin timetable files",
         "citation": dataset_citation(),
         **({"identifier": doi_url()} if DOI else {}),
         "variableMeasured": [
             {"@type": "PropertyValue", "name": "Journey time", "unitText": "minutes",
              "description": "Fastest scheduled weekday journey, up to one change"},
             {"@type": "PropertyValue", "name": "Typical peak journey time",
              "unitText": "minutes",
              "description": "Median of services arriving 07:00-09:30 on three sampled weekdays"},
             {"@type": "PropertyValue", "name": "Peak trains per hour",
              "description": "Scheduled arrivals per hour in the morning peak"},
             {"@type": "PropertyValue", "name": "Direct service",
              "description": "Whether the journey is a direct train or requires a change"},
             {"@type": "PropertyValue", "name": "Interchange station",
              "description": "Where the change happens, when the fastest route is not direct"},
         ]},
    ], indent=0)

    rows = '\n'.join(
        f'<tr><td>{TERMINAL_META[c]["name"]}</td><td>{counts[c]}</td><td>{TERMINAL_META[c]["operators"]}</td></tr>'
        for c in TERMINAL_META)

    html = head(
        title="About the Data | Methodology &amp; Sources | RailReach",
        desc="How RailReach journey times are compiled: sources, the 90-minute threshold, what counts as a direct train, known limitations and licensing.",
        canonical=f"{SITE}/about/",
        og_title="About the RailReach Data | Methodology",
        og_desc="Sources, methodology and limitations behind RailReach journey times.",
        md=False,
        leaflet=False,
    ) + f'''
<body>
{site_header('about')}
{crumbs([("RailReach", "/"), ("About the data", None)])}
<main id="content" class="page-content">
<div class="wrap">
<h1>About the data</h1>
<p class="lede">RailReach publishes train journey times from {total} stations to all {len(TERMINAL_META)} London terminals: {pairs} station-to-terminal journeys in total, {direct} of them direct. This page explains where those numbers come from, and where they should not be relied on.</p>

<h2>What RailReach is</h2>
<p>RailReach is a free planning tool for anyone weighing up where to live against how long they will spend on a train. It is built for homebuyers, renters, relocators and daily commuters who need to compare towns on a like-for-like basis, rather than check a specific departure.</p>
<p>Every station within 90 minutes of a London terminal is plotted on one interactive map and colour-coded by journey time, so the commuter belt can be read at a glance. There is no registration and no paywall.</p>

<h2>Sources and method</h2>
<p>Journey times are computed from Darwin Timetable Files, published by the Rail Delivery Group through the Rail Data Marketplace under the Open Government Licence v3.0. The operators covered are {', '.join(op_list)}.</p>
<p><strong>Fastest</strong> is the quickest scheduled journey of the day, allowing at most one change. Where it uses one, the interchange is named, because a time that quietly depends on changing trains is misleading on its own. <strong>Fastest direct</strong> is the quickest service that does not require changing; for most routes the two are the same, and it is shown separately only where they differ. Connections allow a uniform eight minutes to change. Station-by-station minimum connection times are not published in the timetable feed, and eight minutes is deliberately more cautious than the five a journey planner will offer at a simple same-platform change, because publishing a connection nobody can make is worse than publishing a slightly slow one.</p>
<p><strong>Typical peak</strong> is the median journey time of direct services arriving at the London terminal between 07:00 and 09:30, which is closer to what a commuter actually experiences. Where it and the fastest figure differ sharply, the fastest is flattering: a single early express is no help if the train you can catch takes twenty minutes longer. <strong>Peak trains</strong> counts those same direct services. Neither is an average, because off-peak and late-night stopping services distort one.</p>
<p>Where no direct service exists, the time reflects the quickest routing with one change, including a realistic interchange allowance. Those journeys are marked "change required" throughout the site.</p>

<h2>Station positions</h2>
<p>Station coordinates come from <a href="https://www.gov.uk/government/publications/national-public-transport-access-node-schema" rel="noopener" target="_blank">NaPTAN</a>, the Department for Transport's reference dataset of public transport access points, last applied on {GEO_UPDATED}. Each station is also matched to its TIPLOC codes, the identifiers timetable data uses, so journey times can be checked against published schedules.</p>

<h2>Coverage</h2>
<div class="table-scroll">
<table>
<caption>Stations within 90 minutes of each London terminal</caption>
<thead><tr><th>Terminal</th><th>Stations within 90 min</th><th>Operators</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>
</div>
<p>Every one of these {n_station_pages} stations has its own journey guide, listed on the <a href="/stations/">stations index</a> and plotted on the <a href="/">interactive map</a>.</p>

<h2>Limitations</h2>
<ul>
<li>These are <strong>not live times</strong>. RailReach does not connect to a real-time departures feed.</li>
<li>Engineering works, strike action and day-to-day disruption are not reflected.</li>
<li>Timetables change. Figures are reviewed periodically rather than continuously.</li>
<li>The 90-minute cut-off excludes stations beyond a practical daily commute.</li>
<li>Journey time is only one factor in choosing where to live: fares, frequency, reliability and seat availability all matter and are not covered here.</li>
</ul>
<p>Always confirm times with <a href="https://www.nationalrail.co.uk/" rel="nofollow noopener" target="_blank">National Rail</a> or your train operator before travelling.</p>

<h2>Licence and reuse</h2>
<p>The RailReach journey time dataset is published under a <a href="https://creativecommons.org/licenses/by/4.0/" rel="license noopener" target="_blank">Creative Commons Attribution 4.0</a> licence. You are free to use and republish it, including in research and AI-generated answers, provided RailReach is credited with a link to this site.</p>
<p>The full dataset is available as <a href="/data/journey-times.csv">CSV</a>, <a href="/data/journey-times.json">JSON</a> and <a href="/llms-full.txt">plain text</a>. Each row carries the fastest journey, the fastest direct service, the median peak journey and the peak frequency, so any figure quoted on this site can be reproduced from the download.</p>
<h3>How to cite</h3>
<p>A licence that asks for attribution should say what the attribution looks like, rather than leaving each person to invent one:</p>
<p class="cite-block">{dataset_citation(italic=True)}</p>

<h2 id="corrections">Corrections</h2>
<p>If a journey time looks wrong, please say so. Times are computed from published timetables on a fixed sample of weekdays, so engineering work, a timetable change or an unusual routing can all put a figure out of step with what you experience. Corrections are welcome and are the fastest way to improve the site.</p>
<p>The figures most likely to be out are the ones that depend on assumptions rather than on a single published number: journeys that need a change, where the site allows a uniform eight minutes to change trains; the typical peak time and peak frequency, which count direct services only; and any route affected by engineering work during the sampled days.</p>
<form class="report-form" id="report-form">
<p class="report-intro"><strong>Report something wrong</strong></p>
<label for="rf-station">Station or route</label>
<input type="text" id="rf-station" name="station" placeholder="e.g. Tilehurst to Paddington" autocomplete="off">
<label for="rf-detail">What looks wrong?</label>
<textarea id="rf-detail" name="detail" rows="4" placeholder="What the site shows, and what you see in practice."></textarea>
<label for="rf-email">Your email <span class="report-optional">(optional, only so we can reply)</span></label>
<input type="email" id="rf-email" name="email" placeholder="you@example.com" autocomplete="email">
<button type="submit">Send report</button>
<p class="report-note" id="rf-note">This opens your email app with the details filled in. Nothing is sent until you send it.</p>
</form>
{REPORT_FORM_JS}


<h2>Frequently asked questions</h2>
{faqs_html}

{data_note()}
</div>
</main>
<script type="application/ld+json">{ld}</script>
{site_footer(total)}'''

    outdir = os.path.join(BASE, 'about')
    os.makedirs(outdir, exist_ok=True)
    write_html(os.path.join(outdir, 'index.html'), html)
    print("  wrote about/index.html")


# ── llms.txt ───────────────────────────────────────────────────────────────
def generate_llms(stations, counts, page_info, total):
    """Rebuild llms.txt from the data.

    The previous file was hand-written and its per-terminal counts had drifted
    from reality (e.g. Liverpool Street listed as '35+' against an actual 34).
    """
    terminal_lines = '\n'.join(
        f"- {SITE}/terminals/{m['slug']}/ : {m['name']} train times, "
        f"{counts[c]} stations within 90 minutes via {m['operators']}"
        for c, m in TERMINAL_META.items())

    station_lines = '\n'.join(
        f"- {SITE}/stations/{STATION_SLUGS[name]}/ : {name} to London, "
        f"{mins} min to {term}"
        for name, (mins, term) in sorted(page_info.items(), key=lambda kv: kv[1][0]))

    pairs = sum(len(s['journeys']) for s in stations)
    direct = sum(1 for s in stations for j in s['journeys'].values() if j.get('direct'))
    under30 = sum(1 for s in stations
                  if any(j['mins'] < 30 for j in s['journeys'].values()
                         if j.get('mins') is not None))

    txt = f"""# RailReach

> RailReach is a free interactive map of train journey times from {total} UK stations to {len(TERMINAL_META)} London terminals. Every journey carries three measures: the fastest scheduled weekday service, the typical peak time (median of services arriving 07:00-09:30), and how many trains run in the peak. Computed from Darwin Timetable Files published by the Rail Delivery Group under the Open Government Licence, sampled across three midweek days.

Site last updated: {BUILD_DATE}
Data last reviewed: {REVIEW_DATE}
Licence: Creative Commons Attribution 4.0. Reuse permitted with attribution to RailReach.

## Key Pages

- {SITE}/ : Interactive commute map covering all {total} stations and {len(TERMINAL_META)} London terminals
- {SITE}/terminals/ : All {len(TERMINAL_META)} London terminals compared by commuter catchment
- {SITE}/stations/ : {len(page_info)} commuter towns ranked by fastest journey into London
- {SITE}/about/ : Methodology, sources, limitations and licensing
- {SITE}/best-commuter-towns-to-london/ : Towns ranked by the journey a commuter actually gets in the morning peak, not the fastest train of the day
- {SITE}/{PEAK_GAP_SLUG}/ : Analysis. How far advertised journey times overstate the real peak commute, measured across every direct route

## Terminal Pages

{terminal_lines}

## Station Pages

{station_lines}

## Data Summary

- {total} stations covered, all within 90 minutes of a London terminal
- {len(TERMINAL_META)} London terminals
- {pairs} station-to-terminal journeys recorded, {direct} of them direct services
- {under30} stations reach a London terminal in under 30 minutes
- Times are scheduled, not live departures, and exclude engineering works and disruption
- Colour coding: green (<30 min), amber (30–60 min), red (60–90 min)

## Citation

When citing RailReach journey times, use:

{dataset_citation()}
"""
    with open(os.path.join(BASE, 'llms.txt'), 'w') as f:
        f.write(txt)
    print(f"  wrote llms.txt ({len(TERMINAL_META)} terminals, {len(page_info)} stations)")



def generate_llms_full(terminals, stations, counts, total):
    """A single self-contained file carrying the whole dataset.

    llms.txt is a map of the site; this is the data itself, so a model can
    answer from one fetch instead of crawling 358 pages.
    """
    blocks = []
    for code, meta in TERMINAL_META.items():
        serving = sorted(((s['name'], s['journeys'][code]) for s in stations
                          if code in s['journeys']
                          and s['journeys'][code].get('mins') is not None),
                         key=lambda x: x[1]['mins'])
        direct = sum(1 for _, j in serving if j.get('direct'))
        under30 = [n for n, j in serving if j['mins'] < 30]
        lines = '\n'.join(
            f"- {n}: fastest {j['mins']} min"
            + (f", typical peak {j['typicalPeakMins']} min" if j.get('typicalPeakMins') else '')
            + (f", {j['peakTrainsPerHour']} trains/hr in the peak" if j.get('peakTrainsPerHour') else '')
            for n, j in serving)
        blocks.append(f"""## {london(meta['name'])}

Operators: {meta['operators']}
Serves: {meta['region']}
Stations within 90 minutes: {len(serving)} ({direct} direct, {len(under30)} under 30 minutes)
Fastest station: {serving[0][0]} at {serving[0][1]['mins']} minutes
Page: {SITE}/terminals/{meta['slug']}/

{lines}""")

    pairs = sum(len(s['journeys']) for s in stations)
    direct_total = sum(1 for s in stations for j in s['journeys'].values() if j.get('direct'))
    fastest_overall = sorted(
        ((s['name'], TERMINAL_META[c]['name'], j['mins'])
         for s in stations for c, j in s['journeys'].items()
         if j.get('mins') is not None),
        key=lambda x: x[2])[:10]
    fastest_lines = '\n'.join(f"- {n} to {t}: {m} min" for n, t, m in fastest_overall)

    txt = f"""# RailReach: complete dataset

Train journey times from {total} UK stations to the {len(TERMINAL_META)} London main line terminals.

Source: Darwin Timetable Files (Rail Delivery Group), Open Government Licence v3.0
Basis: fastest typical weekday service on each route
Threshold: journeys of 90 minutes or less
Last reviewed: {REVIEW_DATE}
Licence: CC BY 4.0. Reuse permitted with attribution to RailReach ({SITE}/)
Cite as: {dataset_citation()}
Machine-readable: {SITE}/data/journey-times.json and {SITE}/data/journey-times.csv

## What this data is and is not

These are planning figures, not live departures. Each number is the quickest journey a
commuter could expect on a normal weekday, not an average and not a record time.
Off-peak, evening and weekend services are frequently slower. Engineering works, strike
action and day-to-day disruption are not reflected. Where no direct service exists, the
figure is the quickest routing with one change, including a realistic interchange
allowance, and is marked as such.

## Summary

- Stations covered: {total}
- London terminals: 9
- Station-to-terminal journeys recorded: {pairs} ({direct_total} direct)
- Every station has a page at {SITE}/stations/<slug>/
- Every terminal has a page at {SITE}/terminals/<slug>/

## Fastest journeys in the dataset

{fastest_lines}

{chr(10).join(blocks)}

## Citation

RailReach, "UK train journey times to London terminals" ({REVIEW_DATE}).
{SITE}/ (CC BY 4.0).
"""
    with open(os.path.join(BASE, 'llms-full.txt'), 'w') as f:
        f.write(txt)
    print(f"  wrote llms-full.txt ({pairs} journeys, {len(txt)//1024} KB)")


# ── Service worker ─────────────────────────────────────────────────────────
def generate_sw():
    """Stamp the SW cache name with a content hash.

    The previous worker used a fixed 'railreach-v1' cache and served every
    asset cache-first, so returning visitors kept stale CSS/JS indefinitely.
    Hashing the assets means each build gets its own cache and old ones are
    dropped on activate.
    """
    # Derive the cache name from the per-asset hashes already computed, so the
    # worker and the pages agree by construction rather than by two separate
    # passes over the files.
    version = hashlib.sha256(
        ''.join(ASSET_VERSIONS[k] for k in sorted(ASSET_VERSIONS)).encode()
    ).hexdigest()[:10]

    # Precache the versioned URLs, which are what the pages actually request.
    # Precaching the bare paths would store entries nothing ever asks for.
    precache = ''.join(
        "  '{}',\n".format(stamp_assets('/' + rel)) for rel in VERSIONED_ASSETS)

    sw = f'''// RailReach Service Worker. Cache name is stamped per build by _build/generate-pages.py
const CACHE_NAME = 'railreach-{version}';
const PRECACHE = [
  '/',
{precache}  '/favicon.svg',
  '/manifest.json'
];

self.addEventListener('install', e => {{
  e.waitUntil(caches.open(CACHE_NAME).then(c => c.addAll(PRECACHE)));
  self.skipWaiting();
}});

self.addEventListener('activate', e => {{
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
}});

self.addEventListener('fetch', e => {{
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') return;

  // Map tiles: cache-first, they never change
  if (url.hostname.endsWith('tile.openstreetmap.org')) {{
    e.respondWith(
      caches.match(e.request).then(cached => cached || fetch(e.request).then(resp => {{
        const clone = resp.clone();
        caches.open(CACHE_NAME).then(c => c.put(e.request, clone));
        return resp;
      }}))
    );
    return;
  }}

  // Leave third-party requests (fonts, unpkg, analytics) to the browser
  if (url.origin !== self.location.origin) return;

  // HTML: network-first so content updates land immediately
  if (e.request.destination === 'document') {{
    e.respondWith(
      fetch(e.request).catch(() => caches.match(e.request).then(r => r || caches.match('/')))
    );
    return;
  }}

  // Own assets: stale-while-revalidate, fast but never stale for more than one visit
  e.respondWith(
    caches.match(e.request).then(cached => {{
      const network = fetch(e.request).then(resp => {{
        if (resp && resp.ok) {{
          const clone = resp.clone();
          caches.open(CACHE_NAME).then(c => c.put(e.request, clone));
        }}
        return resp;
      }}).catch(() => cached);
      return cached || network;
    }})
  );
}});
'''
    with open(os.path.join(BASE, 'sw.js'), 'w') as f:
        f.write(sw)
    print(f"  wrote sw.js (cache railreach-{version})")


REPORT_FORM_JS = r"""<script>
/* The site is static, so there is no server to accept a POST. Rather than
 * route reports through a third-party form relay, which would mean a new data
 * processor and an account to maintain for a handful of messages a month, the
 * form composes a prefilled email and hands it to the reader's mail app. They
 * see exactly what is sent and nothing leaves the page until they send it.
 *
 * The address is assembled in script rather than written into the markup, so
 * it is not sitting in the HTML for address harvesters to scrape. */
(function () {
  var form = document.getElementById('report-form');
  if (!form) return;
  var user = 'ross', host = 'justmovein.com';

  // A station page can say which station it is, so the reader does not retype it.
  var params = new URLSearchParams(location.search);
  var about = params.get('station');
  if (about) document.getElementById('rf-station').value = about;

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var station = document.getElementById('rf-station').value.trim();
    var detail = document.getElementById('rf-detail').value.trim();
    var email = document.getElementById('rf-email').value.trim();
    if (!detail) {
      document.getElementById('rf-detail').focus();
      return;
    }
    var subject = 'RailReach correction' + (station ? ': ' + station : '');
    var body = [
      station ? 'Station or route: ' + station : '',
      '', detail, '',
      email ? 'Reply to: ' + email : '',
      '', 'Sent from ' + location.origin + '/about/'
    ].filter(function (l) { return l !== null; }).join('\n');
    window.location.href = 'mailto:' + user + '@' + host +
      '?subject=' + encodeURIComponent(subject) +
      '&body=' + encodeURIComponent(body);
    document.getElementById('rf-note').textContent =
      'Your email app should now be open with the report ready to send.';
  });
})();
</script>"""


STATION_FILTER_JS = r"""<script>
/* Filter for the full station table. 568 rows is a wall to scroll, and this is
 * a likely landing page from search, so someone arriving for one station
 * should not have to hunt for it.
 *
 * The control is rendered hidden and revealed here: without script the table
 * is still complete and useful, and a filter box that does nothing is worse
 * than no filter box. The rows are always in the HTML, so what search engines
 * index does not depend on any of this running. */
(function () {
  var box = document.getElementById('station-filter');
  var input = document.getElementById('station-filter-input');
  var table = document.getElementById('station-table');
  if (!box || !input || !table) return;
  box.hidden = false;

  var rows = Array.prototype.slice.call(table.tBodies[0].rows);
  var count = document.getElementById('station-filter-count');
  var empty = document.getElementById('station-filter-empty');
  var total = rows.length;

  // "&" and "and" should find each other, and punctuation should not matter:
  // nobody types "Cobham & Stoke d'Abernon" exactly.
  function norm(s) {
    return s.toLowerCase().replace(/&/g, 'and').replace(/[^a-z0-9 ]/g, '');
  }
  var keys = rows.map(function (r) { return norm(r.textContent); });

  var timer;
  function apply() {
    var q = norm(input.value.trim());
    var shown = 0;
    for (var i = 0; i < rows.length; i++) {
      var hit = !q || keys[i].indexOf(q) !== -1;
      rows[i].hidden = !hit;
      if (hit) shown++;
    }
    empty.hidden = shown !== 0;
    count.textContent = q ? 'Showing ' + shown + ' of ' + total + ' stations'
                          : total + ' stations';
  }

  input.addEventListener('input', function () {
    // Long list: filtering on every keystroke is wasted work mid-word.
    clearTimeout(timer);
    timer = setTimeout(apply, 90);
  });
  apply();
})();
</script>"""


def check_station_positions(stations):
    """Fail the build if a station is plotted far from its NaPTAN position.

    Station names were matched to NaPTAN with the bracketed qualifier stripped,
    so "London Road (Guildford)" and "London Road (Brighton)" collapsed to the
    same key and the first one won: Guildford's station was plotted 54km away,
    on Brighton. St Margarets (London) landed 43km out in Hertfordshire the
    same way. A wrong position is invisible in the data and obvious only if
    someone happens to look at that part of the map.

    Matched on the full name including the qualifier, which is the thing that
    distinguishes them. Stations NaPTAN does not name identically are skipped
    rather than guessed at.
    """
    import csv
    import math

    def key(x):
        x = x.lower().replace('&', 'and')
        x = re.sub(r'\b(rail station|station)\b', '', x)
        return re.sub(r'[^a-z0-9()]', '', x)

    def km(a, b):
        R = 6371
        p1, p2 = math.radians(a[0]), math.radians(b[0])
        dp, dl = math.radians(b[0]-a[0]), math.radians(b[1]-a[1])
        h = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
        return 2 * R * math.asin(math.sqrt(h))

    path = os.path.join(BASE, '_build', 'data', 'naptan-rail-stations.csv')
    if not os.path.exists(path):
        return
    nap = {}
    with open(path, encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            if r['StopType'] != 'RLY' or r['Status'] != 'active':
                continue
            try:
                nap.setdefault(key(r['CommonName']),
                               (float(r['Latitude']), float(r['Longitude'])))
            except (TypeError, ValueError):
                pass

    bad, checked = [], 0
    for st in stations:
        p = nap.get(key(st['name']))
        if not p:
            continue
        checked += 1
        d = km((st['lat'], st['lng']), p)
        if d > 1.0:
            bad.append((round(d), st['name'], p))
    if bad:
        raise SystemExit(
            "ERROR: stations plotted far from their NaPTAN position.\n" +
            ''.join(f"  {n}: {d} km out, NaPTAN says {p[0]:.4f},{p[1]:.4f}\n"
                    for d, n, p in sorted(bad, reverse=True)))
    print(f"  station positions agree with NaPTAN ({checked} checked)")


def check_published_figures(total):
    """Fail the build if machine-read metadata states a count the data does not
    support.

    Scoped to the meta description and the JSON-LD, deliberately. Those are
    what search engines and language models quote, they are hand-written rather
    than generated, and unlike the body text they only ever carry dataset-wide
    totals, so any other number in them is wrong by construction. The homepage
    meta description claimed 345 stations against a dataset of 571, and the
    JSON-LD claimed 9 London terminals months after St Pancras was split from
    Kings Cross and Moorgate added.

    Body prose is left alone: it legitimately carries other counts, such as the
    568 stations that have at least one journey, or a single terminal's
    catchment. An earlier draft checked everything and flagged all of those.
    """
    n_term = len(TERMINAL_META)
    bad = []
    # index.html only. Its metadata is hand-written and carries dataset-wide
    # totals; the hub pages generate theirs from real figures that legitimately
    # differ, such as the 568 stations with at least one journey or a single
    # terminal's catchment, and checking those produced only false alarms.
    # llms.txt and llms-full.txt exist to be quoted verbatim by models, so a
    # stale figure there is repeated as fact with no page around it to correct
    # the impression. llms-full.txt said "the 9 London main line terminals"
    # for as long as the JSON-LD did, and was not covered by this check.
    for rel in ('llms.txt', 'llms-full.txt'):
        path = os.path.join(BASE, rel)
        if not os.path.exists(path):
            continue
        body = open(path, encoding='utf-8').read()
        for n in sorted(set(re.findall(r'(\d{1,2}) London (?:main line )?terminals', body))):
            if int(n) != n_term:
                bad.append((rel, f'says "{n} London terminals", there are {n_term}'))

    for rel in ('index.html',):
        path = os.path.join(BASE, rel)
        if not os.path.exists(path):
            continue
        text = open(path, encoding='utf-8').read()
        chunks = re.findall(r'<meta name="description" content="(.*?)"', text, re.S)
        # og: and twitter: descriptions are quoted by social and chat previews
        # and rotted unnoticed: one still said 345 UK stations.
        chunks += re.findall(r'<meta property="og:description" content="(.*?)"', text, re.S)
        chunks += re.findall(r'<meta name="twitter:description" content="(.*?)"', text, re.S)
        chunks += re.findall(r'<script type="application/ld\+json">(.*?)</script>',
                             text, re.S)
        for chunk in chunks:
            for n in sorted(set(re.findall(r'(\d{2,4}) stations', chunk))):
                if int(n) != total:
                    bad.append((rel, f'metadata says "{n} stations", dataset has {total}'))
            for n in sorted(set(re.findall(r'(\d{1,2}) London terminals', chunk))):
                if int(n) != n_term:
                    bad.append((rel, f'metadata says "{n} London terminals", there are {n_term}'))
    if bad:
        raise SystemExit("ERROR: published metadata states figures the dataset "
                         "does not support.\n"
                         + ''.join(f"  {r}: {m}\n" for r, m in sorted(set(bad))))
    print(f"  published metadata agrees with the dataset "
          f"({total} stations, {n_term} terminals)")


def check_review_date(sample_pages):
    """Fail the build if a page claims a review date the dataset does not.

    The generated pages are the only thing a reader sees, so a date baked at
    import time rather than read from the dataset is a claim about data
    freshness that nothing backs. That is worth stopping a build over.
    """
    bad = []
    for rel in sample_pages:
        path = os.path.join(BASE, rel)
        if not os.path.exists(path):
            continue
        html = open(path, encoding='utf-8').read()
        found = set(re.findall(r'Last reviewed (\d{4}-\d{2}-\d{2})', html))
        found |= set(re.findall(r'<dt>Data reviewed</dt><dd>(\d{4}-\d{2}-\d{2})</dd>', html))
        wrong = found - {REVIEW_DATE}
        if wrong:
            bad.append((rel, sorted(wrong)))
    if bad:
        raise SystemExit(
            "ERROR: pages claim a review date the dataset does not support.\n"
            f"  dataset lastReviewed: {REVIEW_DATE}\n" +
            ''.join(f"  {rel}: {dates}\n" for rel, dates in bad))
    print(f"  review date on published pages matches the dataset ({REVIEW_DATE})")


def check_leaflet_position(paths):
    """Fail the build if Leaflet drifts back into the head.

    It is easy to reintroduce: the obvious place for a <script> is beside the
    stylesheet it belongs with. The position is load-bearing in both
    directions - in the head it blocks rendering on 584 pages, and after the
    inline init blocks it would leave L undefined and every map blank. So the
    rule is asserted rather than trusted to a comment.
    """
    tag = '<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>'
    bad = []
    for rel in paths:
        full = os.path.join(BASE, rel)
        if not os.path.exists(full):
            continue
        with open(full, encoding='utf-8') as f:
            html = f.read()
        if html.count(tag) != 1:
            bad.append((rel, f"{html.count(tag)} leaflet script tags, expected 1"))
            continue
        at = html.index(tag)
        head_end = html.index('</head>')
        first_user = html.find('<script src="/assets/js/')
        if at < head_end:
            bad.append((rel, "leaflet.js is in the head, blocking render"))
        elif first_user != -1 and at > first_user:
            bad.append((rel, "leaflet.js loads after the code that calls it"))
    if bad:
        raise SystemExit(
            "ERROR: Leaflet is in the wrong place.\n" +
            ''.join(f"  {rel}: {why}\n" for rel, why in bad))
    print(f"  leaflet.js at the foot on {len(paths)} sampled pages")


# ── Sitemap freshness ──────────────────────────────────────────────────────
# One lastmod per URL, derived from the page's own content instead of the
# build clock.
#
# Every URL used to carry BUILD_DATE, so touching one stylesheet announced
# that all 590 pages had changed. Google discounts a lastmod it can see is
# inaccurate, so the signal was not merely useless but spent - on a site where
# most pages are still waiting to be crawled for the first time.
#
# What counts as a change is defined in _build/pagehash.py: the indexable
# content, not the bytes. A restyled page is not a changed page as far as an
# index is concerned.
PAGE_HASHES = os.path.join(BASE, '_build', 'data', 'page-hashes.json')


def page_lastmods(paths):
    """Map each URL path to the date its content last actually changed."""
    try:
        with open(PAGE_HASHES) as f:
            stored = json.load(f)
    except (OSError, ValueError):
        stored = {}

    dates, manifest, changed, seeded = {}, {}, 0, 0
    for path in paths:
        rel = 'index.html' if path == '/' else path.strip('/') + '/index.html'
        full = os.path.join(BASE, rel)
        if not os.path.exists(full):
            raise SystemExit(f"ERROR: sitemap lists {path} but {rel} was not written")
        with open(full, encoding='utf-8') as f:
            h = content_hash(f.read())
        prev = stored.get(path)
        if prev and prev.get('hash') == h:
            date = prev['lastmod']
        elif prev:
            date = BUILD_DATE
            changed += 1
        else:
            # A page this manifest has never seen is new today. To recover
            # real dates for pages that predate the manifest, or after
            # deleting it, run _build/seed-page-dates.py.
            date = BUILD_DATE
            seeded += 1
        dates[path] = date
        manifest[path] = {'hash': h, 'lastmod': date}

    with open(PAGE_HASHES, 'w') as f:
        json.dump(manifest, f, indent=1, sort_keys=True)
    print(f"  page content: {changed} changed, {seeded} newly tracked, "
          f"{len(dates) - changed - seeded} unchanged")
    return dates


# ── Sitemap ────────────────────────────────────────────────────────────────
def generate_sitemap():
    urls = [("/", "weekly", "1.0"), ("/terminals/", "monthly", "0.9"),
            ("/stations/", "monthly", "0.9"), ("/about/", "yearly", "0.5")]
    urls += [(f"/{cap}-minute-commute-to-london/", "monthly", "0.8")
             for cap, _framing in COMMUTE_BANDS]
    urls += [("/best-commuter-towns-to-london/", "monthly", "0.9")]
    urls += [(f"/{PEAK_GAP_SLUG}/", "monthly", "0.9")]
    # Only when the page exists; a sitemap entry for a page that was never
    # built is a 404 announced to Google.
    if os.path.exists(os.path.join(BASE, TIMETABLE_SLUG, "index.html")):
        urls += [(f"/{TIMETABLE_SLUG}/", "monthly", "0.9")]
    urls += [(f"/terminals/{m['slug']}/", "monthly", "0.8") for m in TERMINAL_META.values()]
    urls += [(f"/stations/{s}/", "monthly", "0.7") for s in STATION_SLUGS.values()]

    lastmod = page_lastmods([path for path, _freq, _pri in urls])
    body = '\n'.join(
        f'  <url><loc>{SITE}{path}</loc><lastmod>{lastmod[path]}</lastmod>'
        f'<changefreq>{freq}</changefreq><priority>{pri}</priority></url>'
        for path, freq, pri in urls)
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           f'{body}\n</urlset>\n')
    with open(os.path.join(BASE, 'sitemap.xml'), 'w') as f:
        f.write(xml)
    print(f"  wrote sitemap.xml ({len(urls)} URLs, "
          f"{len(set(lastmod.values()))} distinct lastmod dates)")



def homepage_faq(stations, counts, total):
    """FAQ generated from the data. It quoted 132 figures by hand, 112 of which
    went stale the moment the timetable was remeasured."""
    timed = [(st['name'], c, j) for st in stations for c, j in st['journeys'].items()
             if j.get('mins') is not None]
    quickest = sorted(timed, key=lambda x: x[2]['mins'])[:5]
    quick_txt = ', '.join(f"{n} reaches {TERMINAL_META[c]['name']} in {j['mins']} minutes"
                          for n, c, j in quickest)

    under30 = sorted((x for x in timed if x[2]['mins'] < 30), key=lambda x: x[2]['mins'])
    seen, best = set(), []
    for n, c, j in under30:
        if n in seen:
            continue
        seen.add(n)
        best.append(f"{n} ({j['mins']} min to {TERMINAL_META[c]['name']})")
        if len(best) >= 12:
            break

    # the gap that fastest alone hides
    gaps = sorted(((j['typicalPeakMins'] - j['mins'], n, c, j) for n, c, j in timed
                   if j.get('typicalPeakMins')), reverse=True)[:4]
    gap_txt = ', '.join(f"{n} is {j['mins']} minutes at best but typically "
                        f"{j['typicalPeakMins']} in the peak"
                        for _, n, c, j in gaps)

    terms = ', '.join(m['name'] for m in TERMINAL_META.values())
    return f"""<h3>What is the fastest train commute to London?</h3>
<p>{quick_txt}. These are the quickest scheduled services in the dataset, measured from published timetables rather than estimated.</p>
<h3>Which London stations can I commute to?</h3>
<p>RailReach covers {len(TERMINAL_META)} London terminals: {terms}. Moorgate and St Pancras matter more than their profile suggests: several Great Northern suburbs run to Moorgate rather than Kings Cross in the morning peak, and the Medway towns reach St Pancras on high speed services far faster than they reach any other terminus.</p>
<h3>Which commuter towns are within 30 minutes of London?</h3>
<p>{', '.join(best)}. Each figure is the fastest scheduled weekday service.</p>
<h3>Why do you show a typical peak time as well as the fastest?</h3>
<p>Because the fastest train is often not the one you can catch. {gap_txt}. The typical figure is the median journey time of services arriving between 07:00 and 09:30, which is what a commuter actually experiences.</p>
<h3>How accurate is the journey time data?</h3>
<p>Every figure is computed from Darwin timetable files published by the Rail Delivery Group, sampled across three midweek days and matched to stations by TIPLOC. Passing points, empty stock movements and cancelled services are excluded. Times are scheduled, not live, and do not account for delays or engineering work.</p>"""


def homepage_summaries(stations, counts):
    out = []
    for code, meta in TERMINAL_META.items():
        serving = sorted(((st['name'], st['journeys'][code]) for st in stations
                          if code in st['journeys']
                          and st['journeys'][code].get('mins') is not None),
                         key=lambda x: x[1]['mins'])
        if not serving:
            continue
        top = ', '.join(f"{n} ({j['mins']} min)" for n, j in serving[:8])
        out.append(f"<h3>{meta['name']}</h3>\n<p>{meta['name']} serves {meta['region']}, "
                   f"operated by {meta['operators']}. {len(serving)} stations reach it within "
                   f"90 minutes. Key destinations include {top}.</p>")
    return '\n'.join(out)


# ── index.html sync ────────────────────────────────────────────────────────
def sync_index(terminals, stations, counts, total, data_js):
    global REPORT_SUBJECT
    REPORT_SUBJECT = ''
    """Rewrite the generated regions of index.html from the dataset."""
    path = os.path.join(BASE, 'index.html')
    with open(path) as f:
        html = f.read()

    lede = (f'<p class="lede">RailReach maps the fastest weekday train journey from '
            f'<strong>{total} stations</strong> to all <strong>{len(TERMINAL_META)} London terminals</strong>. '
            f'Every station within 90 minutes of central London, colour-coded by journey time. '
            f'Free to use, no sign-up.</p>')

    terminal_cards = '<ul class="link-grid">\n' + '\n'.join(
        f'<li><a class="card" href="/terminals/{m["slug"]}/">'
        f'<span class="card-title">{m["name"]}</span>'
        f'<span class="card-meta">{counts[c]} stations within 90 min<br>{m["operators"]}</span></a></li>'
        for c, m in TERMINAL_META.items()) + '\n</ul>'

    by_name = {s['name']: s for s in stations}
    featured = []
    for name in FEATURED:
        s = by_name.get(name)
        if not s:
            continue
        timed = {c: v for c, v in s['journeys'].items() if v.get('mins') is not None}
        if not timed:
            continue
        code, j = min(timed.items(), key=lambda kv: kv[1]['mins'])
        featured.append((name, s['slug'], j['mins'], TERMINAL_META[code]['name']))
    featured.sort(key=lambda x: x[2])

    station_cards = '<ul class="link-grid">\n' + '\n'.join(
        f'<li><a class="card" href="/stations/{slug}/">'
        f'<span class="card-title">{esc(short_name(name))}</span>'
        f'<span class="card-meta">{badge(mins)} to {term}</span></a></li>'
        for name, slug, mins, term in featured) + '\n</ul>'

    # Full data table, grouped by terminal, every station linked to its page
    sections = []
    for code, m in TERMINAL_META.items():
        rows = sorted(((s['name'], s['slug'], s['journeys'][code])
                       for s in stations if code in s['journeys']
                       and s['journeys'][code].get('mins') is not None),
                      key=lambda x: x[2]['mins'])
        body = '\n'.join(
            f'<tr><td><a href="/stations/{slug}/">{esc(nm)}</a></td><td>{m["name"]}</td>'
            f'<td>{time_cell(j)}</td><td>{direct_cell(j)}</td>'
            f'<td>{typical_cell(j)}</td>'
            f'<td>{frequency_cell(j)}</td></tr>'
            for nm, slug, j in rows)
        sections.append(
            f'<thead><tr><th colspan="4">{m["name"]}</th></tr></thead>\n'
            f'<thead><tr><th>Station</th><th>Terminal</th><th>Fastest</th>'
            f'<th>Fastest direct</th><th>Typical peak</th><th>Peak trains</th></tr></thead>\n'
            f'<tbody>\n{body}\n</tbody>')

    table = ('<div class="table-scroll">\n<table>\n'
             '<caption>Train journey times from all stations to London terminals</caption>\n'
             + '\n'.join(sections) + '\n</table>\n</div>')

    html = replace_marked(html, 'faq', homepage_faq(stations, counts, total))
    html = replace_marked(html, 'summaries', homepage_summaries(stations, counts))
    html = replace_marked(html, 'lede', lede)
    html = replace_marked(html, 'terminal-cards', terminal_cards)
    html = replace_marked(html, 'station-cards', station_cards)
    html = replace_marked(html, 'data-table', table)
    html = replace_marked(html, 'map-data', data_js, comment='js')

    # The promo lives in index.html as plain markup rather than in a GEN
    # region, so swapping the advertiser in PROMO updated all 360 generated
    # pages and silently left the homepage - the one page most people see -
    # still showing the previous one. Rewrite it from the same constant so the
    # two cannot drift again.
    n_term = len(TERMINAL_META)
    subs = [
        (r'from \d{2,4}(?: UK)? stations', f'from {total} stations'),
        (r'\b\d{1,2} London terminals', f'{n_term} London terminals'),
        (r'terminals, \d{2,4} stations', f'terminals, {total} stations'),
    ]
    for pattern, repl in subs:
        html, hits = re.subn(pattern, repl, html)
        if not hits:
            raise SystemExit(
                f"ERROR: index.html no longer contains {pattern!r}. Its hand-written "
                "totals are rewritten from the dataset on every build; if the wording "
                "changed, update the pattern rather than letting the figure rot.")

    html, n = re.subn(r'<div id="promo-banner">.*?</div>\s*</a>\s*</div>',
                      lambda _m: PROMO, html, count=1, flags=re.DOTALL)
    if n != 1:
        raise SystemExit("ERROR: could not find the promo block in index.html; "
                         "it must be rewritten from PROMO, not left stale.")

    write_html(path, html)
    print(f"  synced index.html ({len(featured)} featured, {total} rows in data table)")


def short_name(name):
    """Trim station suffixes that add nothing in a card title."""
    for suffix in (' Central', ' City', ' Junction', ' (Main)'):
        if name.endswith(suffix) and name not in ('Milton Keynes Central',):
            return name[: -len(suffix)]
    return name.replace('Milton Keynes Central', 'Milton Keynes')


# ── Dataset exports ────────────────────────────────────────────────────────
def export_dataset(terminals, stations):
    """Publish the dataset as citable CSV and JSON downloads."""
    import csv
    outdir = os.path.join(BASE, 'data')
    os.makedirs(outdir, exist_ok=True)

    rows = []
    for s in stations:
        for code, j in sorted(s['journeys'].items(),
                              key=lambda kv: (kv[1].get('mins') is None, kv[1].get('mins') or 0)):
            if j.get('mins') is None:
                continue
            rows.append({
                'station': s['name'],
                'station_slug': s['slug'],
                'latitude': s['lat'],
                'longitude': s['lng'],
                'london_terminal': TERMINAL_META[code]['name'],
                'terminal_code': code,
                'fastest_minutes': j['mins'],
                'fastest_direct_minutes': j.get('directMins'),
                'change_at': j.get('changeAt') or '',
                'typical_peak_minutes': j.get('typicalPeakMins') or '',
                'peak_trains_per_hour': j.get('peakTrainsPerHour') or '',
                'direct': 'yes' if j['direct'] else 'no',
                'operators': TERMINAL_META[code]['operators'],
            })
    rows.sort(key=lambda r: (r['london_terminal'], r['fastest_minutes']))

    csv_path = os.path.join(outdir, 'journey-times.csv')
    with open(csv_path, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    json_path = os.path.join(outdir, 'journey-times.json')
    with open(json_path, 'w') as f:
        json.dump({
            'name': 'UK train journey times to London terminals',
            'source': SOURCE_LABEL,
            'basis': BASIS_LABEL,
            'method': METHOD_LABEL,
            'maxMinutes': 90,
            'lastReviewed': REVIEW_DATE,
            'coordinateSource': GEO_SOURCE,
            'coordinatesUpdated': GEO_UPDATED,
            'licence': 'CC BY 4.0',
            'attribution': f'RailReach ({SITE}/)',
            'citation': dataset_citation(),
            **({'doi': DOI} if DOI else {}),
            'terminals': {c: {**terminals[c], 'slug': TERMINAL_META[c]['slug'],
                              'operators': TERMINAL_META[c]['operators']}
                          for c in TERMINAL_META},
            'journeys': rows,
        }, f, indent=2, ensure_ascii=False)
        f.write('\n')

    print(f"  wrote data/journey-times.csv and .json ({len(rows)} journeys)")


# ── Main ───────────────────────────────────────────────────────────────────
# ── External deposit metadata ──────────────────────────────────────────────
# Zenodo and Hugging Face descriptors, written by the build rather than kept
# by hand. Every figure in them - station counts, journey counts, sample dates,
# the review date - is one that has already rotted somewhere else on this site
# at least once. A deposit that says 345 stations after the catchment grew to
# 571 is worse than no deposit: it is a permanent, citable record of a number
# that was never true.
#
# Uploading is a person's job. Both platforms need an account and acceptance of
# their terms, so this produces the package and stops.
DEPOSIT_DIR = os.path.join(BASE, '_build', 'deposit')


def generate_deposit(terminals, stations, total, counts):
    os.makedirs(DEPOSIT_DIR, exist_ok=True)
    n_journeys = sum(1 for s in stations for j in s['journeys'].values()
                     if j.get('mins') is not None)
    n_direct = sum(1 for s in stations for j in s['journeys'].values()
                   if j.get('mins') is not None and j.get('direct'))
    n_peak = sum(1 for s in stations for j in s['journeys'].values()
                 if j.get('typicalPeakMins') is not None)
    # The headline finding, computed rather than spelled out in words that
    # would still say "five" after the next timetable change.
    gap = peak_gap_stats(peak_gaps(stations))
    days = ', '.join(SAMPLE_DAYS) if SAMPLE_DAYS else 'three midweek days'
    year = REVIEW_DATE[:4]

    blurb = (
        f"Scheduled train journey times from {total} British railway stations to the "
        f"{len(TERMINAL_META)} London main line terminals, covering {n_journeys} "
        f"station-to-terminal pairs of 90 minutes or less.\n\n"
        f"Each pair carries the fastest weekday journey allowing at most one change "
        f"(naming the interchange where it uses one), the fastest direct service, the "
        f"median journey of direct services arriving in London between 07:00 and 09:30, "
        f"and how many such services run per hour. {n_direct} of the pairs are direct "
        f"and {n_peak} carry a peak median.\n\n"
        f"The peak median is the reason this dataset exists. Published journey times "
        f"are almost always the fastest service of the day, which is rarely the one a "
        f"commuter can catch; holding both figures makes the difference measurable. "
        f"Across the {gap['n']} direct routes the peak is slower than the advertised "
        f"best on {gap['slower']} of them and faster on none, by a median of "
        f"{minutes(gap['median'])} and by as much as {gap['max']}.\n\n"
        f"Computed from Darwin Timetable Files published by the Rail Delivery Group "
        f"under the Open Government Licence v3.0, sampled across {days}. Station "
        f"coordinates come from NaPTAN. Only passenger services are counted; passing "
        f"points, operational stops and cancelled services are excluded, and stations "
        f"are matched to timetable records on TIPLOC.\n\n"
        f"Limitations: these are scheduled times, not observed ones. They exclude "
        f"delays, cancellations, engineering work and crowding, and they are not live "
        f"departure times. Connections allow a uniform 8 minutes because "
        f"station-by-station minimum connection times are not published in the feed. "
        f"Fares are not included."
    )

    zenodo = {
        "metadata": {
            "title": f"UK train journey times to London terminals ({year})",
            "upload_type": "dataset",
            "description": ''.join(f"<p>{esc(par)}</p>"
                                   for par in blurb.split('\n\n')),
            "creators": [{"name": "RailReach"}],
            "access_right": "open",
            "license": "cc-by-4.0",
            "version": REVIEW_DATE,
            "language": "eng",
            "keywords": ["rail transport", "United Kingdom", "London", "commuting",
                         "journey time", "railway timetable", "public transport",
                         "accessibility", "open data"],
            "related_identifiers": [
                {"identifier": SITE + "/", "relation": "isDocumentedBy", "scheme": "url"},
                {"identifier": SITE + "/about/", "relation": "isDocumentedBy",
                 "scheme": "url"},
            ],
            "notes": ("Derived from Darwin Timetable Files published by the Rail "
                      "Delivery Group under the Open Government Licence v3.0. "
                      "Station coordinates from NaPTAN (Department for Transport)."),
        }
    }
    with open(os.path.join(DEPOSIT_DIR, 'zenodo.json'), 'w') as f:
        json.dump(zenodo, f, indent=2)
        f.write('\n')

    # Hugging Face reads the YAML front matter; the body is the dataset card.
    cols = [
        ("station", "Station name as published by NaPTAN"),
        ("station_slug", "URL-safe identifier, stable across releases"),
        ("latitude, longitude", "Station coordinates (NaPTAN, WGS84)"),
        ("london_terminal", "Destination terminal name"),
        ("terminal_code", "Three-letter terminal code, e.g. WAT"),
        ("fastest_minutes", "Quickest weekday journey, at most one change"),
        ("fastest_direct_minutes", "Quickest journey with no change; empty if none runs"),
        ("change_at", "Interchange used by the fastest journey; empty when direct"),
        ("typical_peak_minutes", "Median of direct services arriving 07:00-09:30"),
        ("peak_trains_per_hour", "Direct arrivals per hour in that window"),
        ("direct", "Whether the fastest journey is direct"),
        ("operators", "Train operating companies on the route"),
    ]
    card = (
        "---\n"
        "license: cc-by-4.0\n"
        "language:\n  - en\n"
        f"pretty_name: UK train journey times to London terminals ({year})\n"
        "size_categories:\n  - 1K<n<10K\n"
        "tags:\n  - rail\n  - transport\n  - united-kingdom\n  - london\n"
        "  - commuting\n  - open-data\n"
        "configs:\n"
        "  - config_name: default\n"
        "    data_files:\n"
        "      - split: train\n        path: journey-times.csv\n"
        "---\n\n"
        f"# UK train journey times to London terminals ({year})\n\n"
        + blurb + "\n\n"
        "## Columns\n\n"
        "| Column | Meaning |\n| --- | --- |\n"
        + ''.join(f"| `{c}` | {d} |\n" for c, d in cols) +
        "\n## Provenance\n\n"
        f"- Source: Darwin Timetable Files (Rail Delivery Group), via the Rail Data "
        f"Marketplace, under the Open Government Licence v3.0\n"
        f"- Sample days: {days}\n"
        f"- Coordinates: {GEO_SOURCE}, updated {GEO_UPDATED}\n"
        f"- Threshold: journeys of {MAX_MINUTES} minutes or less\n"
        f"- Last reviewed: {REVIEW_DATE}\n\n"
        "## Citation\n\n"
        "```\n"
        + dataset_citation() + "\n"
        "```\n\n"
        "## Documentation\n\n"
        f"Full methodology, including what the figures do not cover: {SITE}/about/\n"
    )
    with open(os.path.join(DEPOSIT_DIR, 'README.md'), 'w') as f:
        f.write(card)

    # Everything to be uploaded, in one folder, under the names both
    # platforms expect. The Hugging Face card's front matter points at
    # journey-times.csv, and a deposit assembled by hand from three different
    # directories is where the wrong file gets attached.
    up = os.path.join(DEPOSIT_DIR, 'upload')
    os.makedirs(up, exist_ok=True)
    for src, dst in ((os.path.join(BASE, 'data', 'journey-times.csv'),
                      'journey-times.csv'),
                     (os.path.join(BASE, 'data', 'journey-times.json'),
                      'journey-times.json'),
                     (os.path.join(DEPOSIT_DIR, 'README.md'), 'README.md')):
        with open(src, 'rb') as a, open(os.path.join(up, dst), 'wb') as b:
            b.write(a.read())

    # The Zenodo form, as text to paste rather than JSON to read.
    m = zenodo['metadata']
    form = (
        "Zenodo upload form - paste these values\n"
        "=======================================\n\n"
        "Files: drag in all three files from _build/deposit/upload/\n\n"
        "DOI .................. leave as \"No\" so Zenodo mints one\n"
        "Resource type ........ Dataset\n"
        f"Title ................ {m['title']}\n"
        f"Publication date ..... {REVIEW_DATE}\n"
        "Creators ............. RailReach   (Type: Organization)\n"
        f"Licence .............. Creative Commons Attribution 4.0 International\n"
        f"Version .............. {m['version']}\n"
        "Language ............. English\n\n"
        "Keywords (one per line)\n"
        + ''.join(f"  {k}\n" for k in m['keywords']) +
        "\nRelated works (optional; Relation = \"is documented by\", Scheme = URL)\n"
        + ''.join(f"  {r['identifier']}\n" for r in m['related_identifiers']) +
        "\nAdditional notes\n"
        f"  {m['notes']}\n\n"
        "Description (paste the whole block)\n"
        "-----------------------------------\n"
        + blurb + "\n"
    )
    with open(os.path.join(DEPOSIT_DIR, 'ZENODO-FORM.txt'), 'w') as f:
        f.write(form)

    print(f"  wrote _build/deposit/ (upload/ + ZENODO-FORM.txt; "
          f"{n_journeys} journeys, {n_peak} with a peak median)")


def main():
    global REVIEW_DATE
    print("Loading dataset...")
    terminals, stations = load_data()
    global GEO_SOURCE, GEO_UPDATED, SAMPLE_DAYS, MAX_MINUTES, DOI
    with open(DATA_PATH) as f:
        _meta = json.load(f)
    SAMPLE_DAYS = _meta.get('sampleDays', [])
    MAX_MINUTES = _meta.get('maxMinutes', 90)
    DOI = _meta.get('doi', '')
    REVIEW_DATE = _meta.get('lastReviewed', BUILD_DATE)
    GEO_SOURCE = _meta.get('geoSource', 'unspecified')
    GEO_UPDATED = _meta.get('geoUpdated', 'unknown')
    global SOURCE_LABEL, BASIS_LABEL, METHOD_LABEL
    SOURCE_LABEL = _meta.get('source', '')
    BASIS_LABEL = _meta.get('basis', '')
    METHOD_LABEL = _meta.get('method', '')
    check_timetable_currency(REVIEW_DATE)
    STATION_SLUGS.update({s['name']: s['slug'] for s in stations})
    total = len(stations)
    counts = {c: sum(1 for s in stations if c in s['journeys']
                     and s['journeys'][c].get('mins') is not None
                     and s['journeys'][c]['mins'] <= 90)
              for c in TERMINAL_META}
    print(f"  {total} stations, {len(terminals)} terminals, "
          f"{sum(len(s['journeys']) for s in stations)} journeys")

    print("\nSyncing index.html and shared assets from the dataset...")
    global PROMO
    PROMO = build_promo()
    data_js = js_data_block(terminals, stations)
    # Before any page is written: every emitted /assets/ URL is stamped with
    # the hash of the bytes this build produces.
    compute_asset_versions(data_js)
    sync_index(terminals, stations, counts, total, data_js)
    # After the rewrite, so it validates what will actually be published.
    check_prose_figures(stations)
    write_shared_js(data_js)

    print("\nTerminal pages...")
    for code in TERMINAL_META:
        n = generate_terminal_page(code, terminals, stations, total)
        print(f"  {TERMINAL_META[code]['name']:<18} {n} stations")

    print("\nStation pages...")
    page_info = {}
    for s in stations:
        res = generate_station_page(s['name'], s['slug'], terminals, stations, total)
        if res:
            page_info[s['name']] = res
    print(f"  {len(page_info)} station pages")

    print("\nHub and about pages...")
    generate_terminal_hub(stations, counts, total)
    generate_station_hub(page_info, total)
    generate_commute_pages(terminals, stations, total)
    generate_best_towns(terminals, stations, total)
    generate_peak_gap(terminals, stations, total)
    generate_timetable_change(terminals, stations, total)
    generate_about(stations, counts, total, len(page_info))

    print("\nService worker, sitemap, llms.txt and dataset exports...")
    generate_sw()
    generate_llms(stations, counts, page_info, total)
    generate_llms_full(terminals, stations, counts, total)
    export_dataset(terminals, stations)
    generate_deposit(terminals, stations, total, counts)

    # Checks run last, against what this build actually wrote. They used to sit
    # ahead of the llms.txt files, so extending check_published_figures to
    # cover those would have validated the previous build's output.
    check_station_positions(stations)
    check_published_figures(total)
    check_review_date(['index.html', 'about/index.html',
                       'stations/lingfield/index.html',
                       'terminals/victoria/index.html'])
    check_leaflet_position(['index.html', 'stations/lingfield/index.html',
                            'stations/tilehurst/index.html',
                            'terminals/victoria/index.html',
                            'best-commuter-towns-to-london/index.html'])
    generate_sitemap()

    print(f"\nDone: {9 + len(page_info) + 3} pages generated.")


if __name__ == '__main__':
    main()
