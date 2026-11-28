# Sending as @railreach.co.uk without paying for a mailbox

Goal: send the pitches in `peak-penalty-pitch.md` from `ross@railreach.co.uk`,
receive the replies, and have them land in inboxes rather than spam folders.

Verify each step with:

```bash
python3 _build/outreach/check-email-dns.py
```

**Starting point (28 Nov 2026):** DNS at Porkbun, site on GitHub Pages, and no
MX, SPF, DKIM or DMARC at all. Nothing to break — and right now anyone can
send mail pretending to be railreach.co.uk, because nothing says they can't.

---

## Option A — a Google Workspace domain alias (recommended)

`justmovein.com` already runs on Google Workspace: its MX records point at
`aspmx.l.google.com`, and it has SPF, DKIM and a DMARC record reporting to
Postmark. If you administer that Workspace, this is the best option by a wide
margin.

Google Workspace lets you add a **domain alias** at no extra cost. Every
existing user gets the same mailbox at the new domain — `ross@justmovein.com`
also receives at `ross@railreach.co.uk`, and Gmail can send as either. No new
subscription, no relay, no forwarding, and you inherit Google's sending
reputation instead of starting from zero.

Note the distinction: a **domain alias** mirrors your existing users and is
free. A **secondary domain** creates separate users and is charged per user.
You want the alias.

1. Admin console → **Domains** → *Manage domains* → *Add a domain* → choose
   **domain alias of justmovein.com**.
2. Verify ownership with the TXT record Google gives you (add it at Porkbun).
3. Add Google's MX records at Porkbun for railreach.co.uk.
4. Admin console → **Apps → Google Workspace → Gmail → Authenticate email** →
   generate a DKIM key **for railreach.co.uk specifically**, add the record,
   then click *Start authentication*. Do not skip this — without it your mail
   is signed for the wrong domain and DMARC alignment fails.
5. Add SPF and DMARC (records below).
6. Gmail → Settings → Accounts → *Send mail as* → pick `ross@railreach.co.uk`
   and set it as default when writing to press.

Then run the checker with `--dkim google`.

### DNS records at Porkbun (Option A)

| Type | Host | Value | Notes |
| --- | --- | --- | --- |
| MX | `@` | the five `aspmx` hosts Google lists | priorities as Google gives them |
| TXT | `@` | `v=spf1 include:_spf.google.com ~all` | exactly one SPF record, ever |
| TXT | `google._domainkey` | the long `v=DKIM1; k=rsa; p=…` from the admin console | generate for railreach.co.uk, not justmovein.com |
| TXT | `_dmarc` | `v=DMARC1; p=none; rua=mailto:ross@justmovein.com` | start at `p=none` |

---

## Option B — Porkbun forwarding plus a free relay

Use this if you do not administer that Workspace, or want railreach.co.uk kept
separate from justmovein.com.

**Receiving:** Porkbun includes free email forwarding with the domain. Point
`ross@railreach.co.uk` at whichever inbox you actually read. Porkbun adds the
MX records for you.

**Sending:** you need an SMTP relay, because Gmail will not send as a domain it
cannot authenticate for. Free tiers that include SMTP:

| Provider | Free tier | DKIM selector |
| --- | --- | --- |
| Resend | 3,000/month, 100/day | `resend._domainkey` |
| Brevo | 300/day | `mail._domainkey` |
| SMTP2GO | 1,000/month | `s1`, `s2._domainkey` |

Free tiers change — check at signup. Any of them is far more than a dozen
pitches needs. You already use SMTP2GO on justmovein.com, judging by its DKIM
records, so that is the path of least friction.

1. Create the account and add railreach.co.uk as a sending domain.
2. Add the SPF and DKIM records it gives you at Porkbun.
3. Add DMARC (below).
4. Gmail → Settings → Accounts → *Send mail as* → add `ross@railreach.co.uk`,
   **untick** "Treat as an alias", and enter the provider's SMTP host, port 587,
   TLS, with the username and password it issued.
5. Gmail sends a confirmation code to the address — Porkbun forwarding delivers
   it to you. Paste it in.

### DNS records at Porkbun (Option B)

| Type | Host | Value |
| --- | --- | --- |
| MX | `@` | added by Porkbun when you enable forwarding |
| TXT | `@` | `v=spf1 include:<provider's SPF host> ~all` |
| TXT | `<provider's selector>` | the DKIM value it gives you |
| TXT | `_dmarc` | `v=DMARC1; p=none; rua=mailto:ross@justmovein.com` |

Then run the checker with `--dkim resend` (or `brevo`, `smtp2go`).

---

## Deliverability: the part that decides whether this works

The DNS records get you authenticated. They do not get you trusted.
railreach.co.uk has **never sent an email**, so it has no sending reputation,
and newsroom inboxes filter hard.

- **Warm up.** First week: a handful a day to people who will open them. Reply
  to yourself from another account. Do not open with twelve cold pitches in an
  hour — that pattern is what spam filters are built to catch.
- **Test before you send anything real.** Mail <https://www.mail-tester.com>
  and aim for 9/10 or better. It tells you precisely what is wrong.
- **Send individually.** No BCC lists, no mail-merge. One email, one recipient,
  named, with a reason it is going to that person. This is both the ethical
  line and the deliverability one.
- **Plain text, few links.** One link to the page. No tracking pixels, no
  shorteners, no images, no footer graphics.
- **Start DMARC at `p=none`.** It reports without rejecting. Move to
  `quarantine` only after a few weeks of clean reports — a strict policy on a
  misconfigured domain silently bins your own mail.
- **`From` must match.** Send as `ross@railreach.co.uk` with a real reply-to
  people can use.

A dozen personalised emails to journalists who cover commuting is ordinary PR.
The same dozen sent as a bulk blast is spam, will burn the domain permanently,
and will not get you links anyway.

---

## What needs you

Everything requiring an account or admin access: the Workspace domain alias, or
the relay signup, and adding the records at Porkbun. The DKIM value in
particular is generated per domain and only exists once you have done step 1.

Once the records are in, run the checker and send me the output — I can tell
you what is still wrong from that.
