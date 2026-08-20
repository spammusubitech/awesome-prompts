# Native Product Plug Formula

Use this pattern when an educational carousel should show a product without
turning into an ad. The product is evidence for a useful recommendation, not a
separate promotional beat.

## The 4-5-6 formula

1. **Problem-led hook** — no brand or product.
2. **Useful reframe** — teach why the problem happens or what to stop blaming.
3. **Practical standard** — show what a better approach looks like.
4. **Category tip + product proof** — recommend what to look for and show a real
   product screen proving that criterion on the same slide.
5. **Transparent relationship** — accurately disclose that the creator built,
   is building, works on, or partners with the product.
6. **Return to the user outcome** — no product mention.
7. **Educational CTA** — save, share, or try the principle; never make the final
   slide a download, signup, or purchase CTA.

Slides 1-3 establish independent value. Slides 4-5 contain the complete product
integration. Slides 6-7 prove the lesson was not a disguised ad.

## Copy formula

### Slide 4 — tip + proof

- **Headline**: `Find/use a [category] made for [audience or problem]`
- **Body**: `Look for [specific criterion visible in the screenshot]. [Product]
  is one example.`

The advice must remain useful if the product name and screenshot are removed.
Use “one example,” not “the best,” “the only,” or “you need this.”
Never introduce a bare product name and assume the viewer knows what it is. The
category must appear before the first product mention on the slide; for example,
`Use a posture reminder app that reacts to live movement. Noodle is one
example.`

### Slide 5 — disclosure

- **Pre-release**: `Full disclosure: I'm building [Product] this way on purpose.`
- **Post-release**: `Full disclosure: I built [Product] this way on purpose.`
- **Body**: Explain the product principle and concrete mechanism in one sentence.

If the creator is not the founder, replace the founder wording with the exact
relationship. Repeat a short disclosure in the caption.

### Caption — category + disclosure + hashtags

- Introduce the product with its category on first mention: `I'm building a
  [category] called [Product].`
- End every publish-ready description with five or six topic-relevant hashtags.
  Mix broad category, specific audience/problem, and branded tags; never pad the
  set with unrelated reach-bait tags.

## Visual formula for slide 4

Use a real app screen that proves the stated criterion. Place it inside the
reusable phone treatment over topic-matched scenery from the same carousel
world.

```markdown
- **Image path**: /absolute/path/to/real-app-screen.png
- **Background image path**: workspace/.../topic-relevant-scenery.png
- **Image treatment**: phone_mockup
- **Phone rotation**: -3
- **Phone scale**: 0.76
- **Phone offset Y**: 190
- **Text position**: top
```

Treat those measurements as defaults. Adjust rotation, scale, and vertical
offset only to preserve safe zones, keep the copy above the phone, and make the
screen legible. Avoid a straight, full-screen UI cut or a studio/App Store ad
background.

## Guardrails

- No product reference on slides 1-3.
- Never give the screenshot its own slide; the category tip and proof share one
  slide.
- The screenshot must visibly prove the criterion named in the copy.
- Product naming is limited to slides 4-5 and one caption disclosure.
- The first product mention on slide 4, slide 5, and in the caption must make
  the product category understandable to a new viewer.
- Do not invent features, outcomes, testimonials, comparisons, or health claims.
- Slides 6-7 contain no product name and return to the original audience problem.
- The final CTA does not request a download, signup, purchase, or link click.
- Preserve a real app screen inside the phone; do not regenerate it as AI art.
- For Noodle Posture, the only permitted product screenshots are an active
  Slouch Watch session and the progress/trends screen. Never show setup,
  onboarding, permissions, preferences, sensitivity controls, or any other
  settings screen in a carousel.
- Run the normal visual gate and hash-bound manifest approval after every render.

## Quality test

Ask: **If the product disappeared, would the carousel still be coherent and
genuinely useful?**

If yes, the product supports the lesson. If no, the lesson is disguising an ad.

## Common failures

- **Standalone screenshot slide** — feels like an ad break. Combine it with the
  category recommendation.
- **Product before advice** — feels reverse-engineered. Earn it with three
  product-free slides first.
- **Vague category tip** — “find a good app” teaches nothing. Name an observable
  criterion.
- **Generic home screen** — proves nothing. Show the exact feature referenced.
- **Oversized UI** — resembles store creative. Use scenery, modest tilt, natural
  shadow, and breathing room.
- **Hidden relationship** — erodes trust. Disclose on slide 5 and in the caption.
- **Product-led ending** — retroactively makes the carousel feel sponsored.
  Return to the user outcome and a save/share CTA.
