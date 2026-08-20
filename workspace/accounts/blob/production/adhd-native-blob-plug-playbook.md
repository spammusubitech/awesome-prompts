# ADHD Native Blob Plug Playbook

Use this for ADHD-focused carousels that include Blob Screen Time without
turning the post into a product demo. It specializes the shared `4-5-6` native
product-plug formula for the Blob account.

Start from
[`templates/adhd-native-blob-plug-template.md`](templates/adhd-native-blob-plug-template.md).
The completed reference carousel is
[`copy-review/2026-08-08-adhd-native-blob-plug-example-copy-v1.md`](copy-review/2026-08-08-adhd-native-blob-plug-example-copy-v1.md).

## The Rule

The viewer should get a useful ADHD carousel even if the product name and phone
were removed.

- Slides 1-3: earn trust with a recognizable behavior and useful advice.
- Slide 4: give a category-level recommendation and show the real Blob screen
  that proves it, on the same slide.
- Slide 5: disclose the creator-product relationship and explain the visible
  mechanism in plain language.
- Slides 6-7: return to the viewer's problem, outcome, and a non-product CTA.

Never give the screenshot a standalone slide. Never introduce Blob before the
recommendation it supports.

## 1. Check That the Idea Qualifies

Use the integrated plug only when all four answers are yes:

1. Does the hook work without mentioning Blob?
2. Can slides 2-3 give genuinely useful, product-free advice?
3. Does one real Blob screen directly demonstrate the slide 4 recommendation?
4. Can the relationship and mechanism be disclosed accurately in one slide?

If the screenshot does not prove the advice, use a regular organic carousel or
make a clearly labeled product-demo post instead.

## 2. Match the ADHD Moment to the Proof Screen

Current screenshot library:

`/Users/brianmoriyama/Documents/Projects/blob-screen-time/artifacts/app-store-localized-2026-07-27-appscreens-complete/appscreens-import/en-US/`

| ADHD moment | Category advice on slide 4 | Best proof screen | Scenery direction |
|---|---|---|---|
| Opening TikTok by reflex while starting work | Use an app blocker that makes you pause before the feed | `02-gate.png` | Night desk, laptop, notebook |
| Losing evenings or school nights to the same apps | Choose a blocker that can protect selected apps on a schedule | `03-apps.png` | Bedside, evening desk, planner |
| Needing a stronger interruption than the usual prompt | Pick friction that is annoying enough to break autopilot | `04-focus-setup.png` | Busy desk, competing tasks |
| Protecting one finite work sprint | Use a timed focus mode instead of promising to focus all day | `06-focus-active.png` | Study desk, library, headphones |
| Building consistency without demanding perfection | Track the pauses and walk-aways, not just perfect days | `05-streak.png` | Journal, morning desk, reset scene |
| Reviewing where the week actually went | Look at the pattern before changing the next routine | `07-progress.png` | Weekly planner, clean desk |

`01-home.png` is a broad dashboard. Use it only when the tip is specifically
about reviewing daily screen-time behavior; a focused feature screen is usually
more legible and persuasive inside the phone treatment.

The screenshot must show the exact mechanism named in the copy. Do not use a
dashboard merely because it looks polished.

## 3. Write the Seven-Slide Sequence

### Slide 1: behavior-first hook

Use the established account grammar:

`<ADHD framing> for people who <specific behavior>`

Examples:

- `ADHD focus hacks for people who sit down to work and open TikTok instead`
- `evening reset rules for people whose five-minute scroll becomes bedtime`

Do not mention Blob, app blockers, or a feature in the hook.

### Slides 2-3: useful product-free tips

Use specific actions that can stand alone. Each slide should contain one rule,
one concrete example, and no product setup.

### Slide 4: recommendation plus proof

Use this copy pattern:

`<number>. use/find/choose a <category> that <observable criterion>`

`look for one that <mechanism the screenshot visibly proves>. Blob Screen Time is one example.`

Good criteria include `makes you pause`, `protects selected apps on a schedule`,
or `creates a finite focus window`. Avoid vague claims such as `works for ADHD`
or `fixes your focus`.

Put the real Blob screenshot in a styled phone over topic-matched scenery on
this same slide.

### Slide 5: transparent founder note

Before release:

`full disclosure: I'm building Blob Screen Time for this exact <behavior>`

After release:

`full disclosure: I built Blob Screen Time for this exact <behavior>`

The body explains only what the visible screen does. For the math gate:

`the math is a speed bump between the automatic tap and the feed.`

Do not imply an independent recommendation, and do not say `I use Blob` unless
that is both true and appropriate for the release state.

### Slide 6: return to independent value

Give one more product-free ADHD tactic or a restart rule. This reassures the
viewer that the carousel is still about their outcome.

### Slide 7: outcome and save CTA

End on the desired behavior, not the app:

- `make starting easier than escaping`
- `save this for the next fake work session`
- `save this for the next five-minute scroll`

Do not repeat the product, add a download command, or default to `link in bio`.

## 4. Use the Default Phone-in-Scenery Layout

- Cover: one person-present candid image with a readable face and human signal.
- Body: mostly faceless, topic-matched routine imagery.
- Slide 4 background: an ordinary scene where the behavior happens; avoid a
  second prominent phone in the background.
- Screenshot treatment: `phone_mockup`.
- Text position: `top`.
- Starting phone rotation: `3` degrees; vary only within `-3` to `3`.
- Starting phone scale: `0.74`; useful range is `0.72` to `0.76`.
- Starting phone offset Y: `225`; use roughly `190` to `225` depending on copy.

The phone should feel like an object in the scene, not a pasted App Store panel.
Keep enough of the screen visible that the mechanism can be understood at feed
size. If the text and phone compete, shorten the copy before shrinking the
screenshot.

## 5. Draft, Review, and Render

1. Copy the dedicated template into
   `workspace/accounts/blob/production/copy-review/`.
2. Fill the behavior moment, product-free tips, proof screen, founder wording,
   scene, and caption.
3. Review the copy before rendering. Confirm that the slide 4 recommendation is
   category-first and that slide 5 matches the current release state.
4. Render with the focus/routine photo banks:

```bash
/Users/brianmoriyama/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 \
  tools/blob_manual_pack.py \
  --copy-file workspace/accounts/blob/production/copy-review/YYYY-MM-DD-adhd-native-blob-plug.md \
  --campaign adhd-native-blob-plug \
  --account blob \
  --date YYYY-MM-DD \
  --hook-bank workspace/accounts/blob/production/photo-banks/focus-routine/hooks/face-visible \
  --image-bank workspace/accounts/blob/production/photo-banks/focus-routine/body/faceless \
  --style native \
  --native-text-mode stroked \
  --render \
  --require-images
```

5. Inspect the contact sheet for sequence and slide 4 at full size for screen
   legibility. Fix copy or phone placement and rerender if needed.
6. Verify the rendered manifest without approving it:

```bash
python3 tools/content_manifest.py \
  --in-dir workspace/accounts/blob/production/ready/YYYY-MM-DD-adhd-native-blob-plug/<carousel-slug> \
  --verify
```

Rendering and verification do not authorize uploading, scheduling, or posting.
Those actions remain behind the normal hash-bound approval gate.

## 6. Caption Formula

Use four short beats:

1. Restate the behavior-led hook.
2. Compress the useful tactics.
3. Repeat the accurate founder disclosure and visible mechanism.
4. End with the same save/usefulness CTA as slide 7.

The renderer appends the account hashtag block. Do not type hashtags into the
draft.

## 7. QA Checklist

- [ ] Slide 1 names a specific ADHD behavior, not Blob.
- [ ] Slides 2-3 are useful and product-free.
- [ ] Slide 4 contains both the category recommendation and real Blob screen.
- [ ] The screenshot visibly proves the exact recommendation.
- [ ] `Blob Screen Time` is written in full at least once.
- [ ] Slide 5 says `I'm building` before release or `I built` after release.
- [ ] Slide 5 explains the mechanism without an ADHD treatment or efficacy claim.
- [ ] Slides 6-7 are product-free and return to the viewer's outcome.
- [ ] The phone sits inside topic-matched scenery and is legible at feed size.
- [ ] The caption repeats the disclosure and contains no manual hashtags.
- [ ] The deck has been visually reviewed and its manifest verifies.
- [ ] Nothing has been approved, uploaded, scheduled, or posted without the
  normal human gate.

## 8. Cadence and Iteration

Start with one integrated Blob plug for every four ordinary ADHD carousels, and
do not publish two integrated plugs back-to-back. Compare saves, completion,
profile visits, and negative feedback with product-free posts before increasing
the cadence.

When making a variant, change only one meaningful variable: the ADHD moment,
the proof screen and matching advice, the founder wording, or the scenery. Keep
the slide 4 recommendation-plus-proof and slide 5 disclosure positions fixed so
the format remains recognizable and comparable.

## Reference Output

- Copy:
  `workspace/accounts/blob/production/copy-review/2026-08-08-adhd-native-blob-plug-example-copy-v1.md`
- Rendered deck:
  `workspace/accounts/blob/production/ready/2026-08-08-adhd-native-blob-plug-example/1-unhinged-adhd-focus-hacks-for-people-who-sit-down-to-work-and-open-tiktok-instead/`
- Review dashboard:
  `workspace/accounts/blob/production/ready/2026-08-08-adhd-native-blob-plug-example/index.html`

