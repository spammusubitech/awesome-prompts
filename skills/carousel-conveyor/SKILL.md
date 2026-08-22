---
name: carousel-conveyor
description: >-
  Turn trendwatched hook ideas into finished TikTok/Instagram photo carousels
  for a recurring AI persona, then schedule them through a posting tool such
  as Postiz. Use when building carousels for a character, standing up a new
  persona, generating reusable cover photos, rendering slide decks with
  captions, or planning and scheduling carousel posts. This is the production
  complement to trendwatch: it produces and schedules ideas with a specific
  persona's face and lore while reusing a cost-efficient photo pool.
---

# Carousel Conveyor

A factory for turning hook ideas into finished, scheduled photo carousels for a
recurring AI persona. It is the production half of the content system: the
**trendwatch** skill produces the hooks/formats; this skill renders them as
7-slide carousels in a persona's voice and face, then schedules them to TikTok.

The shared CLIs below provide the durable manifest, Postiz, batching, and
measurement layer. Persona-specific reference/cover builders remain small
adapters around the image API and PIL.

## Shared tools

The repo's [`tools/`](../../tools/README.md) CLIs cover the primitives this skill orchestrates (uniform JSON envelope, composable):

| Step | Tool | Use |
|---|---|---|
| 2-3 | `gen_image.py` | The ONE paid step: generate the locked reference (text→image) and each cover (ONE-hop image-edit of that ref) |
| 4 | `caption_composite.py` | The "text is free" step — composite captions in PIL with 8.5% side margins and 15% top/bottom text bands; never regenerate a photo to change words |
| 4-5 | `content_manifest.py` | Give every deck stable content/experiment IDs, hash its ordered media + caption, and bind visual approval to those exact bytes |
| 5 | `safe_zones.py` | Optional extra gate: verify slides sit inside platform safe zones + read at thumbnail size |
| 6A | `export_to_photos.py` | Manual-posting handoff: after approval, import the ordered deck into a type-specific iCloud Photos album and save the post caption on slide 1 |
| 6B | `schedule_post.py` | Create one Postiz draft, TikTok upload draft, schedule, or immediate post; **defaults to `--dry-run`** |
| 6B | `schedule_batch.py` | Discover manifests, avoid duplicate content/occupied slots/daily cover repeats, then execute the configured Postiz policy |
| 6-7 | `content_ledger.py` / `metrics_cycle.py` | Persist publication IDs and feed owned-post performance back into trendwatch decisions |
| 6-7 | `posting_time_analysis.py` | Learn platform-specific local weekday/time windows from comparable owned-post checkpoints; save evidence for confidence-gated scheduling |

Keys: `GEMINI_API_KEY`, `POSTIZ_API_KEY`. Full map + flags in [`tools/README.md`](../../tools/README.md).

The whole design is built around one economic insight (the "AI UGC army"
playbook popularized by Adrià Martinez): the only expensive step is generating
photorealistic faces. So generate a **reusable pool of text-free face photos
ONCE per persona**, then build unlimited carousels by compositing caption text
over those photos **for free** with PIL. A persona costs ~$0.60 to stand up
(one reference + ~6 covers) and then produces dozens of carousels at $0.

## Operating principles

1. **The face is the only paid step — everything else is free.** Each persona
   has exactly ONE locked reference selfie (the only pure text-to-image gen) and
   ~6 "cover" photos (each an image-EDIT of that one reference). Every carousel
   reuses those covers; all caption/headline/watermark text is composited
   deterministically in PIL at $0. Re-rendering captions, layouts, watermarks, or
   whole schedules is always free — never regenerate a photo to change text.
2. **Never edit an edit.** Every cover is an image-edit of the ORIGINAL locked
   reference, never an edit-of-an-edit. Editing a generated image compounds
   drift and the face stops being recognizable. One ref → N covers, always
   one hop.
3. **UGC-natural beats AI-glossy — this is the #1 quality bar.** The covers must
   read as a genuine candid phone selfie an ordinary person took, NOT a polished
   content-creator beauty shot. If a cover looks "neural"/airbrushed, it failed.
   The realism is engineered in the prompt (see "The prompts" below): inject
   controlled imperfections + camera artifacts + a hard negative clause.
4. **Generate at ~1k, not 2k/4k.** TikTok recompresses anyway; 1080×1920 (9:16)
   is the target. Higher res just burns money and reads glossier.
5. **GATE before platform delivery — HARD RULE.** A Postiz-only draft may be
   created before review; TikTok upload, schedule, and immediate-post modes must
   be gated. ALWAYS: render the slides, present them
   for the user's visual review of **character consistency** (same face, same
   defining features every slide), and schedule ONLY the carousels the user
   approves. Never auto-publish unreviewed faces.
6. **Always disclose AI content.** Every TikTok post sets the platform's
   AI-generated-content flag (`video_made_with_ai: true` in the Postiz API).
   Non-negotiable, keeps the account policy-safe.
7. **No baked text in photos, ever.** Cover photos are generated with an
   explicit NO-TEXT clause. All words live in the PIL overlay layer so they stay
   editable, correctly spelled, and on-brand.
8. **No hook-photo repeats within a single posting day.** When scheduling a
   day's posts, each carousel's slide-1 cover (the "hook photo") must be
   distinct. If a photo must repeat, relegate it to the CTA slide (slide 7),
   never slide 1. Keeps a feed from looking like a copy-paste.
9. **Secrets stay local.** The config file holds LIVE API keys and channel IDs.
   Never commit, print, or paste it anywhere. Add specific files to git, never
   `git add -A`.
10. **Persona lore drives the copy.** A carousel is a trendwatch format poured
    into a persona's brief/voice. Same format ("look expensive on a budget")
    reads completely differently for a 22yo British budget-stylist barista vs a
    34yo busy mum — that difference is the whole point. Pull the voice from the
    persona's `brief`; never write generic copy.
11. **Optimize timing only after comparable owned evidence.** Generic
    "best-time" lists are not a scheduling input. Use the account timezone,
    fixed-age metrics, per-platform analysis, independent creative groups, and
    conservative confidence gates. Preserve configured slots as the fallback
    and keep a deterministic exploration share so the model can adapt.
12. **TikTok Sans is a production invariant.** Render every account with the
    bundled TikTok Sans variable font. Never substitute a system font. Approval
    must fail when `render-manifest.json` does not declare
    `font_family: "TikTok Sans"`; the typography configuration is hash-bound
    with the media and caption.

## The economy (why it's cheap)

```
ONE-TIME per persona (the only money spent):
  ref generation   → ref_<slug>.png       (1 text-to-image gen   ~$0.10)
  cover bank       → _cover_bank/*.png    (~6 image-edits of ref ~$0.50)
                                           ───────────────────────
                                           ≈ $0.60 / persona

FREE forever after:
  builders = reuse a banked cover + reuse app-screen images + PIL caption text
  → every carousel = 7 slides at $0
  → reuse the same ~6 covers across 10+ carousels
  → re-render captions / watermarks / handles / layouts at $0
```

## Pipeline

```
0. Intake        → gather persona lore + which hooks to build + channel mapping
1. Persona setup → register persona in code (profiles/themes/scenes), ONCE
2. Reference     → one locked selfie (the anchor)
3. Cover bank    → ~6 reusable text-free covers (each one edit-hop from the ref)
4. Build         → compose covers + app screens + PIL captions → 7-slide decks
5. GATE          → present rendered slides; user visually approves consistency
6. Distribute    → export approved decks to type-specific Photos albums, or schedule
```

## Step 0 — Intake (ask the user only for what can't be discovered)

Auto-discover first: read the persona registry, config, cover scenes, the
trendwatch `ideas/` + `current-plan.md`, and memory files. Then ask the user
ONLY for judgment/operational facts:

**For a NEW persona (must ask — this is lore, not lookup):**
1. **Name, age, place, handle (@)** — e.g. "Mia, 22, UK, @mia.styled"
2. **Positioning / core thesis** — the one belief the persona evangelizes
   (e.g. "you don't need more money or more clothes — learn to use what you
   already own"). This becomes the `brief`.
3. **Look** — hair, skin, defining features that must stay consistent every
   slide (e.g. "chestnut wavy hair + two candy-pink money-piece strands"). The
   more specific + slightly unusual the feature, the more recognizable the face.
4. **Setting(s)** — where their photos are shot (e.g. barista at a coffee shop /
   a small rented bedroom). Drives the cover scenes.
5. **Voice** — genZ / warm / deadpan / British / etc.

**For BUILDING carousels (ask):**
6. **Which hooks/formats** to build — pull from the trendwatch `ideas/` output,
   or the user names them. Map each to a builder.
7. **Schedule shape** — how many days × posts/day, and start date.

**For SCHEDULING (ask — cannot be guessed):**
8. **Channel mapping** — which posting-tool account each persona posts to.
   Pull the live channel handles with `python3 tools/schedule_post.py
   --list-channels` (returns each channel's handle + platform + id), then
   confirm the persona→handle→id mapping with the user before writing it to
   config. Never hardcode handles — always discover them from the tool.
9. **Final go/no-go** after the visual gate for TikTok upload, schedule, or
   immediate posting. A Postiz-only draft does not need this gate.

## Step 1 — Persona setup (register in code, once)

A persona must exist in the registry before any generation. Mirror an existing
persona. The registry entry shape:

```python
"slug": {
    "mode": "character",                 # "character" (has a face) | "text" (brand)
    "handle": "@persona.handle",
    "channel_key": "slug",
    "style_preamble": REF_NOTE + ONE_IMAGE + STYLE + TEXT + "\n\n" + LOOK + SETTING,
    "refs": ["ref_slug.png"],            # the ONE locked reference filename
    "anchor": True,
    "brief": ("... the persona's positioning + thesis + what content performs "
              "+ voice. THIS is the lore that drives every caption ..."),
},
```

Plus: cover scenes (`SCENES["slug"]` = dict of `scene_slug → scene description`),
the locked-traits ref prompt, the text theme (fonts, panel colour, watermark
handle), and per-builder copy blocks in the persona's voice.

## Step 2 — The reference selfie (the anchor)

Generates `ref_<slug>.png` — a plain, real-looking UGC selfie from PURE TEXT
(no refs). This is the persona's permanent locked reference. Every future cover
is an image-edit of THIS file.

Requirements for a good anchor:
- The WHOLE FACE clearly visible — phone held low/to the side, not covering the
  face (a reference must show the face it's locking).
- The defining features stated explicitly (hair, strands, freckles, nose stud).
- The full UGC realism block appended (see "The prompts").

If the phone covers the face or the look is off, edit the prompt and rerun —
this is the one photo worth getting perfect, because everything inherits it.

## Step 3 — The cover bank (reusable text-free photos)

Generates `_cover_bank/<slug>_<scene>.png` — each an image-edit of
`ref_<slug>.png` (one hop, principle 2), text-free (principle 7), in the
persona's settings. These are the candid 9:16 snapshots reused as slide 1
(and CTA slides) of every carousel.

Aim for ~6 varied scenes so the schedule can avoid hook-photo repeats within a
day (principle 8): e.g. counter / mirror / break / bedroom / closet / window.

## The prompts (the actual realism levers)

These three blocks are what make the faces read as real UGC rather than AI
renders. Append them to every cover/ref generation.

**`UGC_STYLE`** (verbatim, battle-tested):

```
STYLE — an extremely ordinary, unremarkable real iPhone front-camera selfie,
the kind a normal person snaps and posts without thinking, NOT professional
photography and NOT a polished content-creator beauty shot. Authentic amateur
snapshot: slightly awkward angle, a little crooked and off-centre framing,
mild overexposure where the window light hits, slightly uneven mixed indoor
lighting, faint front-camera sensor grain and a touch of JPEG softness, the
limited flat dynamic range of a cheap phone camera. REAL UNRETOUCHED SKIN with
visible texture and pores, fine peach fuzz, a little oily T-zone shine, faint
under-eye shadows, slight natural redness around the nose, one or two tiny
blemishes, and a couple of stray flyaway hairs out of place — believable human
imperfection, never flawless. Natural, slightly muted, true-to-life colours,
not punchy or oversaturated. CRITICAL: absolutely NO beauty filter, NO skin
smoothing, NO airbrushing, NO waxy or plastic AI-perfect skin, NO studio
lighting, NO glossy magazine polish, NO flawless symmetrical model perfection
— it must read as a genuine candid photo a real, ordinary person actually took.
```

The three mechanisms stacked: *amateur camera artifacts* + *real unretouched
skin* + a *hard negative clause* (the anti-"neural" lever).

**`NO_TEXT`** (verbatim):

```
CRITICAL: the image must contain absolutely NO text, NO letters, NO words, NO
captions, NO numbers, NO app interface, NO graphics, NO watermark, NO logo and
NO writing of ANY kind ANYWHERE in the frame.
```

(All text is added later in PIL.)

**Text-overlay stripping** — if a persona's style preamble contains a legacy
"TEXT OVERLAY: …" instruction, strip it before generating a cover, so the model
doesn't literally bake the caption spec into the photo.

**PIL overlay safe margins** — the caption compositor enforces: left/right safe
margin = 8.5% of width, top band = 15%, bottom band = 15%, font auto-fit so
nothing ever overflows. Captions can't be misspelled or off-grid because
they're code, not generation.

**Shared carousel typeface — hard requirement** — every account and every
production carousel renderer uses the bundled TikTok Sans variable font.
Choose its named weight by the treatment's hierarchy
(Regular/Medium/Bold/ExtraBold); do not substitute Arial, Helvetica, SF Pro,
Avenir, or another system font. Use `tools/blob_render_carousel.py`, whose
production default is `--native-text-mode tiktok`; do not add a per-account
font override.

**Fixed baseline rhythm** — multi-line text advances by canonical TikTok Sans
font metrics, never by the visible bounds of each individual line. Letters with
descenders or punctuation must not change the spacing above or below a line.

**Connected native boxes** — TikTok-style white-box paragraphs render as one
connected, supersampled stepped silhouette, not as visually pinched stacks of
independent rounded rectangles. Neighboring lines with nearly equal widths snap
to one shared edge; substantial width changes keep softly rounded convex outer
corners and concave inner step corners, with no sharp 90-degree notches.
Use slightly more vertical than horizontal breathing room around the ink, while
increasing the line overlap by the same amount so baseline spacing does not
change. Use TikTok Sans SemiBold for this treatment; outlined treatments remain
ExtraBold.

**Native wrap and cover placement** — never leave one auto-wrapped orphan word
on the final line; rebalance the preceding line or reduce the type size, while
preserving intentional one-word list items. When a cover uses a scroll-stopping
label such as “Unpopular personal finance opinion:”, author the label and hook
as separate blocks with a double line break. For short cover treatments of
three rendered lines or fewer, prefer a vertical center around one-third of the
canvas height instead of the image center. This upper-third anchor is specific
to short covers; body slides and longer covers remain content-aware, and safe
margins plus protected subject regions always take priority.

**Protected subject features** — honor account-level clearance rules for cover
subjects. When an account says heads or faces must stay unobstructed, the visual
gate rejects any text collision even when the subject faces away from camera.
Use normalized `subject_boxes` or `avoid_regions` to make the renderer try a
clean position. If no clean position fits, use another cover or revise the wrap;
never waive the rule just to preserve the first layout.

## Step 4 — Build the carousels

Each builder = reuse a banked cover (slide 1) + app-screen images + free PIL
caption text → a 7-slide deck. Map each trendwatch format to a builder
(app-demo / cleanout / shop-your-closet / multi-concept tips listicles…). Each
concept entry per persona holds: `key`, `cover`, `cta_cover`, `hook`,
`highlight`, `sub`, `tips` (list of `(icon, label, headline, highlight, sub)`),
`cta_head`, `cta_sub`, `caption` — written in the persona's brief voice, not
generically.

Before writing those fields, read the account's production style guide and
treat its hook direction as a hard constraint. Voice never overrides cover
clarity. Apply the account's stated one-second comprehension test before
rendering: a viewer must be able to name the concern and promised value from
slide 1 alone. If the account does not define a hook policy, default to a plain,
specific problem/solution hook and move wit, metaphors, and slang into later
slides or the caption.

Builds write `slide_01..07.png`, `slides.json`, `caption.txt`, and
`content-manifest.json`. Nothing posts at build time. The manifest carries
source URLs, parent/variant lineage, and hashes for the ordered assets and copy.
The renderer must also write `font_family: "TikTok Sans"` plus the native text
mode/preset into `render-manifest.json`; `content_manifest.py --approve` binds
that typography contract and rejects a missing or different font family.

For subtle product integrations, follow the
[`4-5-6 native product plug formula`](references/native-product-plug-formula.md):
slides 1-3 teach without the product; slide 4 combines a category-level tip and
a real app screenshot inside the scenery-backed phone treatment; slide 5
discloses the creator's relationship; slides 6-7 return to standalone value and
a non-product CTA. Never give the screenshot a standalone promotional slide.

## Step 5 — GATE (mandatory visual review)

Before scheduling ANYTHING (principle 5):
1. Read several slides per carousel (at minimum slide_01 cover, one content
   slide, slide_07 CTA) with the Read tool so you can SEE them.
2. Check: same face + same defining features every slide; UGC-natural not
   glossy; protected heads/faces are not covered by text; captions correct +
   on-brand; watermark = right @handle; render manifest says
   `font_family: "TikTok Sans"` and the intended text mode.
3. Present them to the user and get explicit approval.
4. Bind the approval to the exact current files:

   ```bash
   python3 tools/content_manifest.py --in-dir <rendered-carousel> \
     --approve --approved-by <reviewer>
   ```

5. Schedule ONLY approved carousels. If a cover looks glossy/inconsistent,
   regenerate that cover (Step 3) and rebuild (Step 4, free) before scheduling.
   Rebuilding an asset or changing the caption invalidates approval.

## Step 6 — Distribute

For manual TikTok posting from an iPhone, prefer the free Photos handoff:

- Route each account to a content type in the gitignored
  `workspace/photos-export.json` (for example `blob` → `blob/adhd`,
  `beginner-running` → `running`).
- Run `tools/export_to_photos.py --in-dir <approved-carousel>` first as a dry
  run. After explicit visual approval, add `--live --approved`.
- The tool creates/reuses `TikTok Queue — <type>`, imports slides in numeric
  order, stores `caption.txt` in slide 1's Photos description, and copies the
  caption for Universal Clipboard. A local ledger prevents accidental duplicate
  imports.
- This is a handoff, not a post: the user still selects music, confirms the
  AI-content label, and publishes in TikTok.

For automated posting/scheduling:

- List the posting tool's channels with `tools/schedule_post.py --list-channels`,
  confirm persona→handle→id mapping with the user, write to config.
- Choose one account policy explicitly:
  - `draft_only` → Postiz-only drafts; rendered manifests are eligible.
  - `platform_draft` → TikTok `UPLOAD` for completion in TikTok; approval required.
  - `approved_schedule` → direct scheduling into future slots; approval required.
  - `approved_now` → direct immediate post; approval required.
- Batch scheduling is **gap-aware**: build the future slot pool from configured
  posting slots (e.g. 08:30 / 11:30 / 21:00 local), query the tool for slots
  already booked on that channel, drop them, assign each carousel to the
  earliest free slot. Never double-book; record results in a ledger file.
- After each metrics pass, run `tools/posting_time_analysis.py --config
  <account-config> --out <account-workspace>/ops/posting-time-analysis.json`.
  With `timing_optimization.enabled`, batch scheduling applies only fresh joint
  day×time windows that clear the high-confidence post/group thresholds. The
  dry run reports whether each item used a learned window, an exploration slot,
  or a configured fallback and why. For multi-platform batches, set the primary
  platform explicitly because Postiz gives the combined delivery one time.
- Ordering: interleave so one app-demo-family carousel lands at each day's
  first slot, and principle 8 holds (no slide-1 cover repeats within a day).
- Run `tools/schedule_batch.py --config <account-config>` first. It is an
  offline dry run. Add `--live` only to create the planned Postiz deliveries;
  non-draft policies cannot pass unless every manifest still matches approval.
- An ambiguous Postiz create timeout is never retried automatically. Reconcile
  the Postiz channel first, then explicitly allow a retry only when no duplicate
  exists.

## Invocation modes

- **Full run** — "build carousels for {persona} and schedule them" → all steps.
- **New persona** — "stand up a new persona {name}" → Steps 0–3 (then offer 4–6).
- **Covers only** — "regenerate {persona}'s covers" → Step 3.
- **Build only** — "build the {concept} carousel for {persona}" → Step 4 + gate.
- **Schedule only** — "schedule {persona}'s approved carousels" → Steps 5–6.
- **Phone export** — "send this approved carousel to my phone" → Step 5, then `export_to_photos.py --live --approved`.
- **Re-stamp** — "rename {persona} to @newhandle" → edit theme/registry,
  rebuild (free); no regeneration.

## Failure modes & fallbacks

| Failure | Fallback |
|---|---|
| Cover looks AI-glossy / "neural" | Strengthen `UGC_STYLE` imperfections + negative clause; regenerate that cover only |
| Phone covers the face in the ref | Edit the ref prompt → "hold phone low so the WHOLE FACE is visible"; rerun ref gen |
| Face drifts across covers | You edited an edit — always edit the ORIGINAL `ref_<slug>.png` (principle 2) |
| Image-gen provider exhausted | Route to a fallback provider for the same model |
| Same photo would repeat in a day | Reorder the batch; relegate the repeat to a CTA slide (principle 8) |
| Channel id unknown | List channels via the posting tool; confirm mapping with user before writing config |
| Caption/handle wrong | Just rebuild — text is free PIL, never a regeneration |
| Approval reports `typography_required` | Re-render with `tools/blob_render_carousel.py`; never bypass the TikTok Sans gate or patch the manifest by hand |

## Relationship to trendwatch

`trendwatch` → `carousel-conveyor` is a two-stage pipeline:
- **trendwatch** mines competitors, decomposes winners on 7 axes, and outputs
  ranked hook ideas + formats (`ideas/YYYY-MM-DD.md`, `current-plan.md`).
- **carousel-conveyor** takes those hooks/formats, pours each into a persona's
  face + voice + lore, renders the slides, and schedules them.

When building, pull the source hook from the latest trendwatch `ideas/` file and
keep the persona's `brief` voice. Final `SCALE` decisions in the content ledger
(shown in generated `experiments.md`) drive the 60% winner-variant allocation;
each child carries `parent_content_id` and changes one axis only.
