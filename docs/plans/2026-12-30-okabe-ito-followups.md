# Okabe-Ito Follow-ups Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the parked visual items: a quiet info notice in every scheme, the Hold for review banner's link, the job page tile rail under Okabe-Ito, and the review widget's notice alignment.

**Architecture:** Base rules in `src/lib/styles/components/alert.css` change the info notice everywhere; the Okabe-Ito sheet (`static/themes/okabe-ito.css`, mirrored in the entry's `css`) drops its solid info rule and gains the md rail rule; two components change one line each.

**Tech Stack:** SvelteKit, Vitest, the scheme sheet contract in `docs/developers/ui/ui-neu-theming.md`.

**Spec:** `docs/plans/2026-12-30-okabe-ito-followups-design.md`

## Global Constraints

- No em dashes or non-ASCII in copy, comments or docs. Tests in `__tests__/`. 100% coverage of touched symbols.
- The sheet and the entry's `css` string stay byte-identical (`okabe-ito-css.test.ts`).
- Colour alone is a token; sheet rules change shape, with `[data-scheme="okabe-ito"]` selectors on block classes or published attributes only.

## Review Focus

1. A Default-scheme info notice in dark mode: raised surface, body text, visible info border.
2. An Okabe-Ito info notice: quiet box, links in the link colour, not black.
3. The Ripping Paused banner (not Hold for review) shows no link.
4. The job page's active md tile under Okabe-Ito: solid fill at progress width, no ring, label readable.
5. The review widget's error notice keeps its dismiss button in place.

---

### Task 1: Quiet info notice

**Files:** Modify `services/ui-neu/frontend/src/lib/styles/components/alert.css`, `static/themes/okabe-ito.css`, `src/lib/themes/builtin-schemes.ts` (css mirror), `static/style-guide.html`, `docs/developers/ui/ui-neu-style-guide.md`. Test: `src/lib/styles/__tests__/alert-css.test.ts` (new), `src/lib/themes/__tests__/okabe-ito-css.test.ts`.

- [ ] Test: `alert-css.test.ts` reads alert.css; the `.alert, .alert-info` block carries `background: var(--color-surface-raised)`, `border: 1px solid var(--color-info)`, `color: var(--color-text)`; `.alert-info .alert-icon` carries `color: var(--color-info)`; `.alert-warning` still carries `background: var(--color-warning-soft)`.
- [ ] Test: okabe-ito-css.test: no selector `.alert-info` and no bare `.alert,`; `.alert-warning a, .alert-danger a, .alert-success a` carries `color: var(--color-on-status)`; the button rules are scoped the same way.
- [ ] Run, expect FAIL. Implement. Run, expect PASS. Update the style guide html demo and md copy. Commit.

### Task 2: Hold for review link

**Files:** Modify `src/routes/+page.svelte`. Test: `src/routes/__tests__/dashboard-page.test.ts`.

- [ ] Test: with `ripping_enabled: false, hold_for_review: true` the banner has a link "Change setting" to `/settings#Ripping/auto_rip_on_insert`; with `hold_for_review: false` no such link.
- [ ] Run FAIL, implement, run PASS, commit.

### Task 3: Okabe-Ito md tile rail

**Files:** Modify `static/themes/okabe-ito.css` + mirror. Test: `okabe-ito-css.test.ts`.

- [ ] Test: `[data-scheme="okabe-ito"][data-scheme] [data-stage-rail][data-size="md"] [data-rail-bar] > span` carries `background: var(--hue)` and `animation: none`; `... [data-size="md"] [data-state="active"]::after` carries `box-shadow: none`.
- [ ] Run FAIL, implement, run PASS, commit.

### Task 4: Review widget notice alignment

**Files:** Modify `src/lib/components/dashboard/DiscReviewWidget.svelte`. Test: `src/lib/components/dashboard/__tests__/DiscReviewWidget.rendering.test.ts`.

- [ ] Test: the component's `:global(.disc-review-widget-error)` rule sets no `align-items`.
- [ ] Run FAIL, implement, run PASS, commit.

### Finish

- [ ] `npm run check`, `npm run lint`, `npm run lint:styles`, `npx vitest run src`; rebuild the stack; whole-branch review.
