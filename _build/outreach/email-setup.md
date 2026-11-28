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

## Keeping railreach.co.uk entirely separate from justmovein.com

Ruled out: the Google Workspace domain alias. It was the cheapest and had the
best deliverability, but it ties the two domains to one Workspace, which is
exactly what we do not want.

What follows is verified from Porkbun's and Zoho's own pages, 28 Nov 2026.
Free tiers move — re-check at signup.

### What Porkbun actually offers

| Product | Cost | Receives | Sends |
| --- | --- | --- | --- |
| Email Forwarding | **Free**, up to 20 addresses per domain | yes | **no** |
| Porkbun Email | $3.00/month, i.e. $36.00/year | yes | yes |
| Proton Mail | from $5.99/month | yes | yes |

Porkbun is explicit that forwarding is receive-only — a Porkbun Email inbox
"allow[s] you to send and receive email, rather than just receive like a
forwarding address can." Additional forwarding addresses beyond 20 are $3.00
each per year. Porkbun Email lists webmail, POP3 and IMAP; it does not name
SMTP on the page, though a mailbox with IMAP will have it in practice.

---

## Recommended: Porkbun forwarding + a free relay + Gmail

Free, and it keeps outreach in Gmail — which matters more than it sounds.
You will be sending four pitches, chasing once, and handling replies. Doing
that in the inbox you already live in beats a second webmail you forget to
check.

**Receiving** — Porkbun's free forwarding. Point `ross@railreach.co.uk` at any
inbox you like. **The forwarding destination is never visible to recipients**,
so this does not link the domains in any way a journalist or Google can see.
If you want no justmovein association at all, forward to a personal address.

**Sending** — a free SMTP relay, because Gmail will not send as a domain it
cannot authenticate for:

| Provider | Free tier | DKIM selector |
| --- | --- | --- |
| Resend | 3,000/month, 100/day | `resend._domainkey` |
| Brevo | 300/day | `mail._domainkey` |
| SMTP2GO | 1,000/month | `s1`, `s2._domainkey` |

Any is ample for a dozen pitches. **Resend** is the cleanest domain
verification of the three. Avoid SMTP2GO here only because justmovein.com
already uses it and you want these separate.

### Steps

1. Porkbun → your domain → **Email Forwarding** → forward `ross@` to the inbox
   you want replies in. Porkbun adds the MX records.
2. Create the relay account, add railreach.co.uk as a sending domain.
3. Add its SPF and DKIM records at Porkbun, plus DMARC (below).
4. Gmail → Settings → Accounts → *Send mail as* → add `ross@railreach.co.uk`,
   **untick "Treat as an alias"**, then enter the relay's SMTP host, port 587,
   TLS, with the username and password it issued.
5. Gmail emails a confirmation code to the address; the forwarding delivers it.
   Paste it in, and set it as default when writing to press.
6. Verify: `python3 _build/outreach/check-email-dns.py --dkim resend`

### DNS records at Porkbun

| Type | Host | Value |
| --- | --- | --- |
| MX | `@` | added automatically when you enable forwarding |
| TXT | `@` | `v=spf1 include:<relay's SPF host> ~all` — exactly one SPF record, ever |
| TXT | `<relay's selector>` | the DKIM value it gives you |
| TXT | `_dmarc` | `v=DMARC1; p=none; rua=mailto:<an inbox you read>` |

---

## Alternative: Zoho Mail's free plan

A real, independent mailbox at `ross@railreach.co.uk`, nothing shared with
anything. Zoho's "Forever Free Plan": 5 users, one custom domain, 5 GB per
user, no credit card.

The catch, stated plainly on their pricing page: **"IMAP/ POP/ Active Sync not
included."** Free means webmail and the mobile app only — you cannot pull it
into Gmail or Apple Mail. For outreach that is a genuine cost: a separate
interface you have to remember to open while waiting on replies. Also marked
"available only in select data centers", so check it covers the UK at signup.

Cheapest paid Zoho tier is Mail Lite at US$1 per user per month, billed
annually.

---

## If you would spend £30 a year

**Porkbun Email at $36.00/year** removes every bit of the above complexity: a
real mailbox on your own domain, IMAP so it works in any client, no relay, no
forwarding hop, no third-party account, and nothing touching justmovein.com.

You said no paid mailbox and that is a perfectly good call for four emails.
But if this domain is going to be a thing you keep sending from, $3 a month is
less than the time you will spend maintaining the free stack.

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
