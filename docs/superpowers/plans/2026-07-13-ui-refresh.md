# Tamlil UI Refresh Implementation Plan (iteration 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** Restyle the app to a light, minimalistic design based on the hopala design language; fix speaker rename (prompt() unsupported); add explainer tooltips to merge/split buttons.

**Architecture:** CSS-token port into `frontend/src/styles.css` (no framework); two component changes (SpeakerLegend inline rename, SegmentRow tooltips). No server changes. New Recording button is DEFERRED to after Plan 2 (recorded in plan-2-backlog.md).

**Tech Stack:** Existing React 19 + Vite; Google Fonts (Frank Ruhl Libre, Assistant).

## Global Constraints

- Light theme ONLY (remove `color-scheme: light dark`; no dark styles remain).
- Design tokens copied from hopala verbatim as CSS custom properties on `:root`:
  `--bg:#FFFDFB; --ink:#2E2840; --ink-2:#5B5369; --muted:#9A91A6; --line:#ECE7F0; --line-2:#DCD4E6; --violet:#7C5CFC; --violet-deep:#5B3FD6; --tint:#F0ECFF; --coral:#DC4A2A; --mint:#3FA07E;`
- Fonts: headings `"Frank Ruhl Libre", Georgia, serif`; body/UI `"Assistant", "Outfit", system-ui, sans-serif`; loaded via Google Fonts `<link>` in `frontend/index.html` (preconnect + stylesheet, weights: Frank Ruhl Libre 500;700, Assistant 300;400;600).
- Component grammar (from hopala): border-first white cards (`1.5px solid var(--line-2)`, radius 14px); pill buttons (radius 999px; primary = violet fill, white text, `box-shadow:0 12px 26px -14px rgba(124,92,252,.9)`, hover `--violet-deep` + `translateY(-1px)`, transition .25s); underline inputs (`border-bottom:1.5px solid var(--line-2)`, focus → violet); sticky header with `backdrop-filter: blur(14px)` over `rgba(255,253,251,.8)` and bottom hairline.
- RTL Hebrew UI is unchanged; all existing class names (`seg-row`, `ts-btn`, `seg-text`, `chip`, `low-conf`, `rec-card`, `player-bar`, `legend`, `save-state`, `conflict-banner`, `row-ops`) keep their names so tests and components need no renames.
- No native `prompt/alert/confirm` anywhere (unsupported in embedded browsers — verified).
- All suites stay green: `npx vitest run`, `npm run build`, `npx playwright test` (restore fixtures after e2e: `cd server && uv run python convert_fixtures.py`).
- Commit after each task.

---

### Task 1: Design-token restyle

**Files:**
- Modify: `frontend/index.html` (font links), `frontend/src/styles.css` (full rewrite), `frontend/src/components/SegmentRow.tsx` + `frontend/src/components/TranscriptView.tsx` (only if a style hook is missing — prefer CSS-only)

**Interfaces:**
- Produces: the visual system every other task inherits. Class names unchanged.

- [ ] **Step 1:** Add to `frontend/index.html` `<head>`:

```html
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Assistant:wght@300;400;600&family=Frank+Ruhl+Libre:wght@500;700&display=swap" rel="stylesheet" />
```

- [ ] **Step 2:** Rewrite `frontend/src/styles.css` on the token grammar above. Requirements per element:
  - `:root` block with the tokens; `body { background: var(--bg); color: var(--ink); font-family: "Assistant", "Outfit", system-ui, sans-serif; }`; optional soft radial-gradient wash (2-3 pastel blobs at ≤20% opacity) behind content.
  - `h1, h2` → Frank Ruhl Libre, weight 500, `--ink`.
  - `.rec-card` → white fill, `1.5px solid var(--line-2)`, radius 14px, padding 18px, hover: border-color violet + `translateY(-1px)`, transition .25s.
  - `.player-bar` → sticky blurred header per grammar (translucent bg, blur(14px), bottom `1px solid var(--line)`).
  - `.ts-btn` → `--muted`, tabular-nums, hover → violet.
  - `.seg-row.active` → `background: var(--tint)`, radius 10px.
  - `.chip` (speaker chips + legend) → pill tags: light violet tint fill `#F6F3FF`, violet text, `1px solid var(--line-2)`; keep per-speaker color as a small leading dot (`::before` circle in the speaker color) instead of full saturated backgrounds — minimalistic. SegmentRow passes `color` — use it for the dot via inline `style={{'--dot': color}}` custom property (`.chip::before { background: var(--dot) }`). This requires a 1-line change in SegmentRow/SpeakerLegend chips: set `style={{ ['--dot' as string]: color }}` instead of `style={{ background: color }}`.
  - `.seg-text.low-conf` → keep amber wavy underline (readability for validation) — do not change to coral.
  - `.conflict-banner` → white card, `1.5px solid var(--coral)`, coral text, radius 14px (no solid red fill).
  - `dialog` → white, radius 16px, `1.5px solid var(--line-2)`, backdrop `rgba(46,40,64,.25)`; primary action button styled as violet pill.
  - `.row-ops button` → muted, hover violet.
  - `.save-state` → `--muted`, 13px.
- [ ] **Step 3:** `npm run build` clean; `npx vitest run` 11/11. Visual check with dev servers (screenshot list + editor).
- [ ] **Step 4:** Commit `feat: light hopala-style design tokens and restyle`.

### Task 2: Inline speaker rename + merge/split tooltips

**Files:**
- Modify: `frontend/src/components/SpeakerLegend.tsx` (inline editor), `frontend/src/components/SegmentRow.tsx` (tooltip markup), `frontend/src/styles.css` (append `.tooltip` + legend-edit styles), `frontend/src/state/store.test.ts` (no change needed) — add `frontend/src/components/SpeakerLegend.test.tsx`

**Interfaces:**
- Consumes: `useEditor.renameSpeaker(speakerId, name)`.
- Produces: prompt-free rename; `.tip` popover pattern reusable later.

- [ ] **Step 1 (TDD):** `SpeakerLegend.test.tsx` with @testing-library/react: render legend with a loaded store; click a speaker chip → an `<input>` appears with the current name; type a new name + Enter → store's `transcript.speakers[id]` updated and input closes; Esc → unchanged. (3 tests; jsdom.)
- [ ] **Step 2:** Rewrite SpeakerLegend: local `editing: string | null` state; chip click → `setEditing(id)`; render underline-style `<input dir="rtl" autoFocus defaultValue={name}` with `onKeyDown` Enter→commit (`renameSpeaker(id, value.trim())` if non-empty) / Esc→cancel, `onBlur`→commit. No prompt().
- [ ] **Step 3:** Tooltips: in SegmentRow, wrap the two op buttons in `<span class="tip" data-tip="מיזוג עם הקטע הקודם — מצרף את הטקסט של השורה לשורה שמעליה">` (and split: `"פיצול הקטע לשניים בנקודת הסמן — הצב את הסמן בטקסט ולחץ"`). CSS: `.tip { position:relative } .tip::after { content:attr(data-tip); position:absolute; bottom:calc(100% + 6px); inset-inline-end:0; background:var(--ink); color:#fff; font-size:12.5px; padding:6px 10px; border-radius:8px; white-space:normal; width:max-content; max-width:220px; opacity:0; pointer-events:none; transition:opacity .2s; z-index:20; }` shown on `.tip:hover::after, .tip:focus-within::after { opacity:1 }`. Keep the `title` attributes for native fallback.
- [ ] **Step 4:** `npx vitest run` (14/14 expected), build clean, visual check.
- [ ] **Step 5:** Commit `feat: inline speaker rename and op tooltips`.

### Task 3: Full verification + e2e

- [ ] **Step 1:** `cd e2e && npx playwright test` → 1/1 (selectors unchanged). If the legend chip is now a rename trigger, confirm the e2e doesn't click legend chips (it doesn't — it uses `.ts-btn`, `.seg-text`, ייצוא/הורדה buttons).
- [ ] **Step 2:** Restore fixtures: `cd server && uv run python convert_fixtures.py`.
- [ ] **Step 3:** Update README "UI" note (light theme, fonts). Commit `chore: ui refresh verification + README`.
