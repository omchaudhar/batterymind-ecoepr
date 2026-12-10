# EcoEPR — demo video script

Every screen, label and number below was read off the running app on
2026-12-09, including the ending. Nothing here is a mock-up.

**Core cut: 3:00.** Two optional beats (B1, B2) take it to ~3:40. A 90-second
cut is at the bottom.

---

## Before you hit record

**1. Start the app clean.** The demo must begin on the empty screen, or the
opening line makes no sense.

```bash
cd /Users/om/Downloads/ecoepr-mvp && rm -rf /tmp/ecoepr-demo && ECOEPR_DATA=/tmp/ecoepr-demo uv run python -m ecoepr.web.app --port 8372
```

Run it from the repo, not from `~/Downloads` — `uv` picks up whichever
virtualenv is nearest, and the wrong one has no `ecoepr` module in it.

Open `http://127.0.0.1:8372/` and confirm it says **"No figure yet"**. If it
shows a number, you did not start clean.

**2. Window and legibility.** Judges and investors watch on a laptop at half
size, or on a phone. Set the browser window to **1280 × 800** and the page
zoom to **125%** (⌘+ twice). Hide the bookmarks bar (⌘⇧B). Full-screen the
window — the URL bar showing `127.0.0.1` is fine and honest; it is a
local-first product.

**3. Record with QuickTime Player** (built into macOS, no install): File →
New Screen Recording → record the window, not the whole screen. In the
recording controls set the microphone to your actual mic, or you get silence.

**4. Do a silent pass first.** Click the whole path through once without
talking, so your hands know it. Hesitation on camera reads as a product that
is hard to use.

**5. One thing not to say:** the deadline badge in the top right counts down
in real days — it says 203 today and something else when you record. Say
"next June" rather than a number.

---

## The core cut (3:00)

### 0:00 — 0:12 · Cold open

**Screen:** fresh install. Headline **"No figure yet"**.

> "This is a compliance tool for Indian battery producers, and it starts with
> nothing. No account, no upload to anyone's server. It runs on your laptop."

Point at the three files listed on screen — sales export, invoice register,
build sheet — without reading them out.

> "It asks for three files a producer already has."

**Click: `Load the demo quarter`** (under *OR SEE IT WORKING FIRST*).

---

### 0:12 — 0:40 · The number

**Screen:** the run page. Let it sit for a beat before talking — the number
is the product.

> "One quarter, reconciled. Three hundred and forty-six thousand kilograms
> placed on the market, in four categories."

Point at the banner: **"Not ready to file. 14 blocking exceptions open."**

> "And it will not let me file it. Fourteen blocking problems."

> "That line is the whole pitch. Most tools give you a number. This one tells
> you when the number is wrong."

---

### 0:40 — 1:10 · Biggest problems first

**Screen:** scroll to **"Biggest problems first"**.

> "The exceptions are ranked by kilograms at risk, not by when they were
> found. The top one is worth a hundred and four tonnes."

Read the top exception off the screen — it is written to be read aloud:

> *"SE-PT-LCO-7V4 is filed as portable but its pack weighs 5.400 kilograms.
> Rule 3(1)(t) defines a portable battery as under 5 kg, so either the
> category or the weight is wrong — and that weight was put on a scale."*

> "Nothing about that row looks wrong. The weight is filled in. It was
> actually weighed. It is a decimal point: a 540 gram tool pack entered as
> 5.4 kilos. No other check catches it, because every other check passes."

---

### 1:10 — 1:50 · Where the number comes from

**Click the `PORTABLE` tile.**

**Screen:** `PORTABLE · 108,098.010 kg`, and the heading **"How this number
was made."**

> "Every category opens up. This is not a report — it is the arithmetic."

Point at the method line.

> "Sales is the authoritative source, because the obligation attaches to what
> was placed on the market. Production and the invoice register are
> cross-checks, never addends."

**Scroll to the By SKU table.**

> "Nineteen thousand two hundred and forty-five pieces, times 5.400
> kilograms, weighed — one hundred and three thousand nine hundred and
> twenty-three kilograms. One SKU, one bad decimal, ninety-six percent of the
> portable line."

**Scroll to "Every line".**

> "And under that, every single line that fed it, with the invoice number and
> the file it came from. If a regulator asks where a kilogram came from, the
> answer is a row."

---

### 1:50 — 2:25 · Fix it where it belongs

**Scroll back up, click `Fix 5 of 12 SKUs`** (under *Battery master*).

**Screen:** the battery master, filtered to problems.

> "The fix does not go in the filing. It goes in the battery master — the SKU
> list — because that is where the error actually is."

Point at the `SE-PT-LCO-7V4` row, problem column: **too heavy to be
portable**.

> "A consultant we interviewed said stale product weight is the single most
> common failure he sees. If the weight is wrong, everything downstream is
> wrong."

**Type `0.540` into that row's weight box and press `Weighed`.**

> "I weigh it again. Half a kilo."

**Go back to the quarter and press `Reconcile`.**

---

### 2:25 — 2:45 · The number moves

**Screen:** the new run.

> "Three hundred and forty-six thousand kilograms became two hundred and
> fifty-two thousand. Ninety-three and a half tonnes came out of a filing,
> from one number typed once."

> "Thirteen blockers left. The top problem is now a different one — a SKU
> that production calls industrial and sales calls EV."

---

### 2:45 — 3:00 · Close

Point at the sidebar: **Audit pack · Download .zip**, Method 1.0.0, the
digest, Documents 4.

> "When it is clean, you mark the run final and download an audit pack — the
> inputs, their hashes, the method version, and every decision taken. The
> filing is reproducible by someone who was not in the room."

> "It never submits on your behalf. It gets you to a number you can defend."

---

## Optional beat B1 (+20s) · The dates are verified

**Click the deadline badge, top right.**

> "Producers do not file quarterly. They file twice, both on the 30th of
> June."

Point at the green notice and the citations block at the bottom.

> "Every date on this screen names the rule it comes from — rule 4(7), Form
> 3, as substituted in 2023. We got this wrong ourselves at first and showed
> four quarterly returns that do not exist. Now the page cites its source, and
> a test fails if the citation goes missing."

*(If a fresh install shows FY2025-26 as overdue, say: "that's an empty
install with no history behind it" — or scroll past it.)*

---

## Optional beat B2 (+20s) · The health score

**Click `Health` in the nav, then the `midlife` button.**

> "Separate product, separate buyer: grading a used pack for second life, from
> one discharge log. No capacity test, and it does not need the pack's
> history — a pack coming back from a fleet never arrives with its cycle
> count."

**Scroll to "About this model".**

> "And this is the part nobody puts on a slide. On a battery chemistry the
> model has never seen, it is off by 6.3 points, R-squared 0.35. Hold out a
> whole dataset and it is no better than guessing the average. The flattering
> number — the one most papers quote — is 0.48, and we show it last."

> "A single-dataset health model cannot tell you it has that problem. We would
> rather you heard it from us."

---

## The 90-second cut

Keep: **0:00–0:12** (cold open) · **0:12–0:40** (the number and the refusal
to file) · **1:10–1:50** (the drill-down, cut short at the By SKU table) ·
**1:50–2:45** (the fix and the number moving) · one closing line about the
audit pack.

Drop: the ranked exception list read aloud, "Every line", B1, B2.

---

## Numbers you will say, so you can check them against the screen

| | Before | After the fix |
|---|---|---|
| Quarter total | 346,345.010 kg | 252,814.310 kg |
| PORTABLE | 108,098.010 kg | 14,567.310 kg |
| Blocking exceptions | 14 | 13 |
| All exceptions | 19 | 18 |
| SKUs needing attention | 5 of 12 | 4 of 12 |
| Top exception | portable over 5 kg, 103,923.000 kg | category conflict, 44,067.100 kg |

EV stays at 223,224.500 kg throughout — worth knowing, in case someone asks
whether the fix moved anything it should not have.

---

## What not to claim on camera

- Do not say it files with CPCB. It does not, and the screens say so.
- Do not say the health model is accurate on Indian e-2W or e-3W packs. It
  has never seen one.
- Do not quote the deadline countdown as a fixed number of days.
- The ₹20,000 price has not been validated against a paying buyer. If asked,
  say that.
