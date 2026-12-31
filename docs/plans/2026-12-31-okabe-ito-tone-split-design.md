# Okabe-Ito tone split: design

Source: the handoff doc "ARM v3 Okabe-Ito colours: handoff for Claude Code"
at revision 12 (31 Dec 2026), revised by the design agent after the owner
sent screenshots of the first build. The token sheet still wins where the
two disagree.

## What the screenshots showed

The first build gave Okabe-Ito dark tone shades in light mode so that tone
text would pass 4.5:1. Those same tokens fill about 30 backgrounds and 14
borders (the notification count, the Hold for review toggle, the sidebar
usage bars), which all turned olive or dark green. Accent tokens were also
used as text in a few places (the CPU temperature, the header counts), at
about 1.8:1 in light.

## Decision

Tone fills and tone text are separate tokens.

- `--color-danger`, `--color-warning`, `--color-success` and `--color-info`
  are fills, bars, toggles and borders. In Okabe-Ito they are the bright
  status colours in both modes (vermilion, yellow, green, sky), and
  `--color-on-tone` is black in both modes.
- New `--color-danger-text`, `--color-warning-text`, `--color-success-text`
  and `--color-info-text` carry tone-coloured text. Defaults alias the fill,
  so the Default scheme keeps its look; info-text aliases
  `--color-primary-text` so it gains the dark twin the fill lacks. In
  Okabe-Ito the text tokens are the dark shades in light (`#007A59`,
  `#6F6A1F`, `#B04E00`, the link blue) and the bright colours in dark.
- Every `color:` rule that read a tone moves to the text token (65 rules).
  The repo scan that guards primary-as-text now guards the tones and the
  accents too.
- Accent tokens are fills. The text that read them moves: the header's
  ripping, transcoding and queued counts read secondary text, the
  notification count reads warning text, the CPU temperature reads muted
  text and takes warning or danger text above 70 and 85 degrees, the poster
  fallback glyph reads on-info-soft, the music result type pill reads
  secondary text (a soft tag), and a renamed episode reads info text. The
  file icon's category colours are glyphs, not text, and stay on the
  accents; they fall under the open question on small shapes.

## Smaller rules, Okabe-Ito only

- Neutral button border: `--color-border-strong` is `rgb(209, 213, 219)`
  light and `rgb(75, 85, 99)` dark, the chip border, so View and Clone show
  an edge on a dark row.
- Disabled tone buttons: neutral border, muted text, raised surface.
- Sessions Type column: Built-in and Custom are outlined with no fill.
  Built-in takes the chip border and secondary text, Custom the link colour.
- Tone buttons read the tone tokens for their border and hover fill.
- File permissions read muted text in every scheme.

## Rulings

- Hold for review toggle: the track stays primary when auto-start is on and
  warning yellow when ripping is paused. The handoff assumed a neutral
  track for the off state; a grey track reads as "off" on a switch whose
  label says Auto-Start, so the standard switch look stands. Cost if
  wrong: one sheet rule.
- Small shapes in light mode (bars, dots, rail steps at 1.3 to 2.7:1): the
  handoff recommends a deeper light shade per colour, one more token each.
  The sheet still draws them bright, and the sheet wins. Left open.
- Light values for tone text: the three proposed shades stand, as built.
- Default scheme changes: info-coloured text moves from blue-600 to
  blue-700 in light and gains blue-400 in dark; the header counts lose
  their accent colours; file permissions go from faint to muted; the CPU
  temperature goes from amber to muted. Each is a contrast gain.
