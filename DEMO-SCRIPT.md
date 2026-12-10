# EcoEPR — demo video script

Written to be understood by someone who has never filed anything in their
life. Judges, investors and most of your friends do not know what EPR is,
what "reconcile" means, or why a kilogram of battery matters.

Every screen, label and number below was read off the running app, including
the ending. Nothing here is a mock-up.

**Core cut: 3:00.** Two optional beats (B1, B2) take it to ~3:40. A 90-second
cut is near the bottom.

---

## The one rule for the whole script

**Say the plain word. If the screen shows a jargon word, explain it once in
six words and move on.**

The screen says "Reconciliation". You say: *"it adds everything up and
cross-checks it."* Then you never say the word again. You are not hiding the
term — you are translating it, out loud, which is exactly what the viewer
needs and what makes you sound like you know the field rather than like you
are hiding behind it.

### Words to avoid, and what to say instead

| On screen / in the field | Say this |
|---|---|
| EPR compliance | "the law that makes battery makers report what they sell" |
| Reconcile, reconciliation | "add it up and cross-check it" |
| Exception | "problem" |
| Blocking exception | "a problem bad enough to stop you filing" |
| SKU | "product code", or just "a model" |
| Battery master | "the product list" |
| Placed on market | "sold" |
| BWMR category | "battery type" |
| Low confidence | "numbers it isn't sure about" |
| Mass at risk | "kilograms in doubt" |
| Audit pack | "evidence file" |
| Form 1(C) | "the yearly report to the government" |
| State of health | "how much life is left in a used battery" |
| Discharge log | "the file you get from testing a battery" |

Numbers: round them when you speak. "Three hundred and forty-six thousand
kilos" — then once, for weight, "three hundred and forty-six tonnes." Never
read "346,345.010" aloud.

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

**2. Window and legibility.** People watch on a laptop at half size, or on a
phone. Set the browser window to **1280 × 800** and the page zoom to **125%**
(⌘+ twice). Hide the bookmarks bar (⌘⇧B). The URL bar showing `127.0.0.1` is
fine and worth leaving visible — it proves the thing runs on your own
machine.

**3. Record with QuickTime Player** (built into macOS, nothing to install):
File → New Screen Recording → record the window, not the whole screen. In the
recording controls, set the microphone to your actual mic, or you get
silence.

**4. Do a silent pass first.** Click the whole path through once without
talking, so your hands know it. Hesitation on camera reads as a product that
is hard to use.

**5. One thing not to say:** the countdown in the top right changes every
day. Say "next June", never a number of days.

---

## The four files, in plain words

Know these cold before you record. The first question anyone asks is "why
does it need three files that sound like the same thing?" — and the answer
*is* the product.

### `sales_export.csv` — what you sold

Comes straight out of the company's accounting software (Tally, Busy, SAP) —
the sales register, exported. One row per invoice line: invoice number, date,
customer, product code, how many, the unit, and the value.

**Why it matters:** the law attaches to what you *put on the market* — what
you sold. So this file, and only this file, decides the kilograms. Say it
that way: *"this is the one that counts; the others are there to catch it
lying."*

### `invoice_register.csv` — what you billed

The same accounting system, the billing side. Nearly the same columns.

**Why a second, almost identical file:** because it should agree with the
sales export line for line, and when it does not, something is wrong. A line
billed twice. A quantity that was corrected in one system and not the other.
It is never added to the total — it only cross-checks it. In the demo
quarter, one invoice line appears twice, and the tool catches it.

### `build_sheet.xlsx` — what you made

The factory's production record. Usually a spreadsheet a plant manager keeps
by hand. Build date, product code, how many were built, and — this is the
useful bit — the weighed total for the batch.

**Why it matters:** this is where real weights come from. Somebody actually
put a batch on a scale. It also catches a product the factory classifies
one way and the sales team classifies another, which is the second-biggest
problem in the demo.

### `battery_master.csv` — your product list

The odd one out: most producers do not have this file, and that is the point.
One row per product: code, description, chemistry, which of the four legal
battery types it is, the weight of one pack, **where that weight came from**
(weighed, manufacturer's datasheet, or estimated), and when it was last
checked.

**Why it matters, and it is worth saying on camera:** your sales system
counts *units*. The law wants *kilograms*. The only thing that bridges the
two is the weight of a single pack. Get that one number wrong and every
kilogram you report is wrong — which is exactly the mistake this demo turns
on.

### Two files that are not inputs

- `discharge_log.csv` — only for the battery-life screen. It is what comes
  out of a battery tester: time, voltage, current, temperature, thousands of
  rows. Nothing to do with the compliance side.
- `ground_truth.json`, in the sample zip — the answer key, so you can check
  the tool got it right. Never upload it.

---

## The core cut (3:00)

### 0:00 — 0:12 · What this is even for

**Screen:** fresh install. Headline **"No figure yet"**.

Start with the problem, not the product. Nobody knows what EPR is.

> "If you make or import batteries in India, the law makes you report how
> many kilograms you sold every year, and then take back and recycle a share
> of them. Get the number wrong and it is your licence on the line."

> "Today most producers work that number out by hand, in a spreadsheet, from
> files that disagree with each other. This is a tool that does it properly.
> It runs on your own laptop — no account, nothing uploaded anywhere."

Point at the three files listed on screen, naming each as you go.

> "It asks for three files every producer already has, straight out of the
> systems they run anyway. What you sold — that comes out of the accounting
> software. What you invoiced — same place, the billing side. And what you
> actually built, which is the factory's own spreadsheet."

> "Why three, when the first one sounds like enough? Because they disagree.
> The gap between what you sold, what you billed and what you made is where
> every mistake in a filing hides."

Then point at the fourth item, the product list.

> "Plus a list of your products, with what one pack weighs. Your sales system
> counts units. The law wants kilograms. That weight is the only bridge
> between the two — and it is where this demo goes wrong."

**Click: `Load the demo quarter`** (under *OR SEE IT WORKING FIRST*).

---

### 0:12 — 0:45 · The number, and why it won't let you file

**Screen:** the result page. Let it sit for a beat before talking.

> "Three months of sales, added up and cross-checked. Three hundred and
> forty-six tonnes of batteries sold, split into the four types the law
> cares about."

**Point at the striped bar** under the number.

> "That bar is the whole quarter. Two thirds of it is electric-vehicle
> batteries."

Then at the hatching, which covers nearly all of it:

> "And see how almost all of it is shaded? That is the tool flagging its own
> work. Ninety-six percent of this number is built on data it is not sure
> about. It is telling me not to trust it yet."

Point at the red banner: **"Not ready to file. 14 blocking exceptions open."**

> "So it refuses to file. Fourteen problems serious enough to stop you."

> "That refusal is the entire point. Plenty of software will give you a
> number. This one tells you when the number is wrong."

---

### 0:45 — 1:15 · The worst problem first

**Screen:** scroll to **"Biggest problems first"**.

> "The problems are sorted by how many kilograms are in doubt — not by when
> they were found. Worst money first."

**Point at the bars** under each row — full width, then under half, then a
stub.

> "You can see the first one is more than twice the second, and everything
> below it barely registers. That is where you spend your afternoon."

Read the top problem off the screen. It is written to be read aloud:

> *"SE-PT-LCO-7V4 is filed as portable but its pack weighs 5.400 kilograms.
> Rule 3(1)(t) defines a portable battery as under 5 kg, so either the
> category or the weight is wrong — and that weight was put on a scale."*

Then translate it:

> "In plain terms: this is a handheld tool battery. Someone typed its weight
> as five point four kilos instead of five hundred and forty grams. One
> decimal point."

> "Nothing about that row looks wrong. The weight is filled in. Somebody
> genuinely weighed it. Every other check passes — which is exactly why it
> would have gone out of the door."

---

### 1:15 — 1:55 · Where the number comes from

**Click the `PORTABLE` bar.**

**Screen:** the breakdown, headed **"How this number was made."**

> "Every category opens up. This is not a report — it is the actual sum, laid
> out."

**Point at the striped bar under "By SKU"** — one segment filling almost the
whole bar, and a shaded sliver at the end.

> "One product is ninety-six percent of this category. You do not have to
> read a table to see that."

**Scroll to the table.**

> "Nineteen thousand units, times five point four kilos each — a hundred and
> four tonnes, off one typo."

**Scroll to "Every line".**

> "And underneath, every single sales line that fed the total, with its
> invoice number and the file it came from. If an inspector asks where one
> kilogram came from, the answer is a row you can point at."

---

### 1:55 — 2:30 · Fix it where the mistake actually is

**Scroll back up, click `Fix 5 of 12 SKUs`.**

**Screen:** the product list, filtered to the problem rows.

> "Here is the thing most tools get wrong. The fix does not go into the
> report. It goes into the product list, because that is where the mistake
> lives. Correct it once here and every report after this is right."

Point at the `SE-PT-LCO-7V4` row, problem column: **too heavy to be
portable**.

> "A consultant we interviewed told us out-of-date product weights are the
> single most common failure he sees. If the weight is wrong, everything
> built on it is wrong."

**Type `0.540` into that row's weight box and press `Weighed`.**

> "So I put it on a scale again. Half a kilo."

**Go back to the quarter and press `Reconcile`.**

> "And run it again."

---

### 2:30 — 2:50 · Watch the number move

**Screen:** the new result.

> "Three hundred and forty-six tonnes just became two hundred and fifty-two.
> Ninety-three tonnes came out of a government filing because one person
> typed one number correctly."

> "Thirteen problems left. The worst is now a different one — a battery that
> the factory calls industrial and the sales team calls electric-vehicle."

---

### 2:50 — 3:00 · Close

Point at the sidebar: **Audit pack · Download .zip**.

> "When it is clean, you download an evidence file: the original files, a
> fingerprint of each one so nobody can quietly swap them, and every decision
> taken along the way. Somebody who was not in the room can redo your
> filing and get the same answer."

> "It never files on your behalf. It gets you to a number you can defend."

---

## Optional beat B1 (+20s) · The deadlines are real, and checked

**Click the countdown, top right.**

> "Producers do not file every quarter, the way people assume. Twice a year,
> both on the thirtieth of June."

Point at the green notice and the sources at the bottom.

> "Every date here names the exact rule it came from. We got this wrong
> ourselves at first — we showed four quarterly deadlines that do not exist
> in law. We went and read the actual gazette, fixed it, and now a test fails
> if the citation ever goes missing."

That admission is worth more than a feature. Do not cut it for time.

*(If a fresh install shows an old year as overdue, say: "that is an empty
install with no history behind it" — or scroll past.)*

---

## Optional beat B2 (+20s) · Second life for a used battery

**Click `Health` in the nav, then the `midlife` button.**

> "Different product, different buyer. When a battery comes back from a
> fleet, somebody has to decide: is this scrap, or does it have years left in
> it? Normally you would run a full charge-discharge test, which takes a day."

> "Feed it one test file and it estimates how much life is left. It does not
> need to know the battery's history, which matters — a pack coming back from
> a fleet never arrives with its paperwork."

**Scroll to "About this model".**

> "And here is the part nobody puts on a slide. On a battery chemistry our
> model has never seen before, it is off by about six percent — no better
> than guessing. The flattering number is the one most research papers
> quote, and we show it last, deliberately."

> "A model trained on one dataset cannot tell you it has that problem. We
> would rather you heard it from us than found it in the field."

---

## The 90-second cut

Keep: **0:00–0:12** (what it's for) · **0:12–0:45** (the number and the
refusal) · **1:15–1:55** (the breakdown, cut at the table) · **1:55–2:50**
(the fix and the number moving) · one closing line about the evidence file.

Drop: the ranked problem list read aloud, "Every line", B1, B2.

---

## Numbers to check against the screen

| | Before the fix | After |
|---|---|---|
| Quarter total | 346,345.010 kg | 252,814.310 kg |
| PORTABLE | 108,098.010 kg | 14,567.310 kg |
| Blocking problems | 14 | 13 |
| All problems | 19 | 18 |
| Products needing attention | 5 of 12 | 4 of 12 |
| Worst problem | portable over 5 kg, 103,923.000 kg | type conflict, 44,067.100 kg |

EV stays at 223,224.500 kg throughout — useful if someone asks whether the
fix moved anything it should not have.

The figures, before the fix:

| | |
|---|---|
| Bar | EV 64.5% · PORTABLE 31.2% · INDUSTRIAL 2.3% · AUTOMOTIVE 2.0% |
| Shaded | 331,322.510 kg, 95.7% of the quarter, not sure about |
| PORTABLE by product | one at 96.1%, one at 3.9% and shaded |

---

## If you would rather show files going in

There is a second quarter in `ecoepr-sample-2026Q3.zip` at the repo root —
same producer, next quarter, a different set of mistakes, and the build sheet
is a real Excel file. Upload its four files on Data → Files and run it with
the period set to Q3 FY2026-27. It lands on 91,002.600 kg with 8 blocking
problems.

Better if the question is "does it read my actual files?" Worse as a story:
it deliberately has no five-kilo tool battery in it, so the two sets do not
tell the same tale.

---

## What not to claim on camera

- **It does not file with the government.** It gets you the number; you file
  it. The screens say so and so should you.
- **Do not say the battery-life model works on Indian two- and
  three-wheeler packs.** It has never seen one. It is trained on laboratory
  cells.
- **Do not read the deadline countdown as a fixed number of days.**
- **Do not call the bars under the problems a share of the quarter.** They
  are sized against the biggest problem, not the total — because the same
  kilogram can be in doubt for two separate reasons, so those weights do not
  add up to anything meaningful. "This one is twice that one" is all they
  claim. If you are in front of somebody who does this for a living, getting
  that distinction right is worth more than any feature.
- **The ₹20,000 price has never been tested on a paying customer.** If asked,
  say exactly that.
