# Design system

One source for how Storydump looks, shared by the marketing site, sign-in and
the signed-in app (all one Next.js app under `landing/`). It lives in
`landing/src/design/`.

| File | What it holds |
|---|---|
| `tokens.css` | The palette (tap, tap-ink, paper, ink, alarm and the warm greys), the `surface-app` and `surface-wall` utilities, the font roles, the radius, the shadcn semantic tokens (`--primary`, `--muted-foreground`, `--ring`, …) and the type utilities `kicker`, `section-title` and `page-title`. Imported once, by `app/globals.css`. |
| `fonts.ts` | Geist, Geist Mono and Bricolage Grotesque, self-hosted by next/font. The root layout applies `fontVariables` to `<body>`. |
| `wall.ts`, `wall-font.ts` | What stands on a wall: its colour, the white pill, the outlined call to action, and Young Serif for its headline. |
| `palette.ts` | The palette for code that can't read CSS (the OG image, the manifest). `palette.test.ts` holds it equal to `tokens.css`. |
| `brand.tsx` | `Wordmark`: the mark and the name. |
| `screen.tsx` | `Screen`: a standalone page on paper (sign-in, welcome, workspaces, an invitation, a sign-in error). |
| `page-header.tsx` | `PageHeader`: a page's display-face H1 and the line under it. |

## Rules

- **The landing home page is the source of truth.** The semantic tokens hold
  the exact values the home page renders with, so a change to them changes
  every public page. Check home and a use-case page with a strict pixel diff
  before changing one.
- **The app's surfaces add `surface-app`**: paper, with the warm greys (sand,
  line, ink-muted) in place of the neutral ones, because the neutral muted grey
  is under 4.5:1 on paper. `Screen` and the dashboard layout set it; a new
  standalone app page should use `Screen` rather than set it by hand.
- **A wall is a first screen in one flat colour out of its photo.** `PairScreen`
  (`landing/src/components/pair/`) draws it for the homepage and for the
  sample's Overview and Queue: a line, the photo as post and Story, one white
  pill, the words. The colour stands beside the photo in `creator-examples.ts`
  and carries white words at 7:1, which a test checks. On a wall the semantic
  tokens turn white by themselves. Where a class names a colour, add its
  `on-wall:` twin. One black button per wall; any other is an outline
  (`outlineOnWall`).
- **Focus is a solid 2px tap-ink ring** (`--ring`, 5.9:1 on white), white on a wall. Don't add
  an alpha to `ring-ring`, and hide the browser outline with
  `focus-visible:outline-hidden`, never `outline-none`, so Windows
  high-contrast mode still draws one.
- **A setup guide ends with `SetupPager`** (`landing/src/components/setup/`).
- **Primitives stay in `landing/src/components/ui`**, where shadcn puts them;
  they read the tokens above. Use `Button` or `buttonVariants` for anything
  that looks like a button (size `xl` is the site's 44px call to action),
  `CardTitle` for a card heading and `StatCard` for a figure with its label,
  rather than restating their classes.
- **A finger gets 44px.** On a touch screen `Button` is at least 44px in every
  size, by itself, so don't set that height where you use it. A field beside a
  button takes `pointer-coarse:min-h-11`. A control that stays small, such as a
  switch or the X of a dialog, takes `pointer-coarse:tap-area`: 44px to tap,
  the same look.
- **Badge colours come from `TONE_CLASS`** in
  `landing/src/components/dashboard/tone.ts`: active (green), attention
  (amber), inert (grey), progress (tap) and problem (alarm red). Don't reach
  for Tailwind's default palette in a chip.
