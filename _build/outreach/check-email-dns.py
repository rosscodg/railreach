#!/usr/bin/env python3
"""Check that railreach.co.uk is set up to send mail that arrives.

Run it after each step of the setup in email-setup.md. Three records decide
whether a journalist's inbox accepts the Medway pitch or files it as spam, and
all three are easy to get subtly wrong:

  SPF     which servers may send as this domain
  DKIM    a signature proving the mail was not altered or forged
  DMARC   what receivers should do when SPF or DKIM fails

A domain with none of these can be spoofed by anyone, and mail from it is
treated accordingly. A domain with all three, and no sending history, still
has to earn trust - see the warm-up note in email-setup.md.

    python3 _build/outreach/check-email-dns.py
    python3 _build/outreach/check-email-dns.py --domain example.com --dkim resend
"""

import re
import sys
import socket
import argparse
import subprocess

DOMAIN = 'railreach.co.uk'

# Selector names the common providers use for their DKIM key.
DKIM_SELECTORS = {
    'resend': ['resend._domainkey'],
    'brevo': ['mail._domainkey'],
    'smtp2go': ['s1._domainkey', 's2._domainkey'],
    'google': ['google._domainkey'],
    'mailgun': ['mailo._domainkey', 'smtp._domainkey'],
}

OK, WARN, BAD, INFO = 'ok  ', 'warn', 'FAIL', '    '


def dig(name, rtype):
    """Records of one type, or [] - via dig, falling back to the resolver."""
    try:
        out = subprocess.run(['dig', '+short', rtype, name],
                             capture_output=True, text=True, timeout=10).stdout
        return [l.strip() for l in out.splitlines() if l.strip()]
    except (OSError, subprocess.SubprocessError):
        pass
    if rtype in ('A', 'AAAA'):
        try:
            return [socket.gethostbyname(name)]
        except OSError:
            return []
    return []


def txt(name):
    """TXT records with dig's quoting and long-string splitting undone."""
    out = []
    for r in dig(name, 'TXT'):
        out.append(''.join(re.findall(r'"([^"]*)"', r)) or r)
    return out


def line(status, label, detail=''):
    print(f"  [{status}] {label}" + (f"\n         {detail}" if detail else ''))


def check(domain, provider):
    print(f"\n  Mail DNS for {domain}\n")
    problems = []

    # ── receiving ──────────────────────────────────────────────────────────
    mx = dig(domain, 'MX')
    if mx:
        line(OK, f"MX present ({len(mx)})", '; '.join(sorted(mx)))
    else:
        line(WARN, "No MX record",
             "Nothing can receive mail at this domain, so replies to your "
             "outreach would bounce.")
        problems.append('mx')

    # ── SPF ────────────────────────────────────────────────────────────────
    spf = [t for t in txt(domain) if t.lower().startswith('v=spf1')]
    if len(spf) > 1:
        line(BAD, f"{len(spf)} SPF records", "Exactly one is allowed; more is a "
             "permanent error and every receiver fails the check.")
        problems.append('spf')
    elif spf:
        rec = spf[0]
        detail = rec
        if rec.rstrip().endswith('+all'):
            line(BAD, "SPF ends in +all", "That authorises the entire internet "
                 "to send as you. Use ~all or -all.")
            problems.append('spf')
        elif not re.search(r'[~\-]all\s*$', rec):
            line(WARN, "SPF has no all mechanism", detail)
            problems.append('spf')
        else:
            line(OK, "SPF present", detail)
    else:
        line(BAD, "No SPF record", "Receivers cannot tell which servers may "
             "send as you.")
        problems.append('spf')

    # ── DKIM ───────────────────────────────────────────────────────────────
    selectors = DKIM_SELECTORS.get(provider, sum(DKIM_SELECTORS.values(), []))
    found = []
    for sel in selectors:
        recs = txt(f'{sel}.{domain}')
        if any('p=' in r for r in recs):
            found.append(sel)
    if found:
        line(OK, f"DKIM key found ({', '.join(found)})")
    else:
        line(BAD, "No DKIM key found",
             f"Looked for: {', '.join(s + '.' + domain for s in selectors)}\n"
             "         Your sending provider gives you this record; it is the "
             "one that most\n         affects whether mail is trusted.")
        problems.append('dkim')

    # ── DMARC ──────────────────────────────────────────────────────────────
    dm = [t for t in txt(f'_dmarc.{domain}') if t.lower().startswith('v=dmarc1')]
    if dm:
        rec = dm[0]
        pol = re.search(r'\bp\s*=\s*(none|quarantine|reject)', rec)
        pol = pol.group(1) if pol else '?'
        if pol == 'none':
            line(OK, "DMARC present, policy none", rec +
                 "\n         Right place to start: you get reports without mail "
                 "being rejected.")
        else:
            line(OK, f"DMARC present, policy {pol}", rec)
        if 'rua=' not in rec:
            line(WARN, "DMARC has no rua= address",
                 "Without it you get no reports, which is most of the value.")
    else:
        line(BAD, "No DMARC record", "Receivers have no stated policy and "
             "nobody can spoof-check you.")
        problems.append('dmarc')

    # ── verdict ────────────────────────────────────────────────────────────
    print()
    if not problems:
        print("  All three authentication records are in place.")
        print("  Send a test to https://www.mail-tester.com and aim for 9/10 or better.\n")
        return 0
    order = [p for p in ('spf', 'dkim', 'dmarc', 'mx') if p in problems]
    print(f"  Not ready yet: {', '.join(order)}.")
    print("  See _build/outreach/email-setup.md for the exact records.\n")
    return 1


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--domain', default=DOMAIN)
    p.add_argument('--dkim', choices=sorted(DKIM_SELECTORS),
                   help='sending provider, to look for its DKIM selector')
    a = p.parse_args()
    return check(a.domain, a.dkim)


if __name__ == '__main__':
    sys.exit(main())
