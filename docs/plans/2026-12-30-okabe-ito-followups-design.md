# Okabe-Ito follow-ups: design

30 Dec 2026. Follow-up to the icons-in-place and Okabe-Ito plans. The owner
asked for the items both plans set aside and the deferred style minors,
with the token sheet board ("Okabe-Ito scheme: tokens", canvas
`https://claude.ai/artifact/KimRz9DaGtTTZeC7v3YDmV`) settling any question.

## Intent

Close the open visual items so the Okabe-Ito scheme matches its boards and
the two plans leave nothing parked, without a redesign of coloured text.

## Decisions

- Tone-text-as-mark redesign: dropped. The dark light-mode shades meet the
  contrast goal; the redesign would change 63 sites in every scheme.
- Lettered disc icons: dropped. They need 24px and both candidate homes are
  drawn at 16px on the boards; there is no placement to build to.
- Hero badge motion: none. The stage rail and progress line move; the
  scheme removes rail animation by design.
- Soft tags (Video, Blu-ray, Ripper, Backend): unchanged. The sheet draws
  them as tints with secondary text at 4.76:1 light and 5.87:1 dark.
- Greyscale check: left to the owner after sign-in; the dev stack's admin
  password is not the seeded default.

## Changes

1. Info notice, every scheme. `.alert-info` (and the bare `.alert`) becomes
   a quiet box: raised surface, a 1px border in `--color-info`, body text,
   the icon in `--color-info`. Warning, danger and success keep their
   tinted boxes. The Okabe-Ito sheet stops forcing the info notice solid,
   and its black-link and black-button rules apply to the three solid
   tones only.
2. Hold for review banner. The body gains a "Change setting" link to the
   disc handling field, `/settings#Ripping/auto_rip_on_insert`, only when
   the pause is Hold for review. The Okabe sheet already prints links in a
   solid notice black and bold.
3. Job page tile rail, Okabe-Ito only. The tile's progress fill is the
   solid stage colour (`--hue`) at the progress width, the active tile has
   no ring, and no animation; done and failed tiles are already solid.
   Drawn on the JobRipping board.
4. DiscReviewWidget error banner, every scheme. Drop the component's
   `align-items: center` override so the icon sits on the first text line
   like every other notice.

## Approaches considered

- Info notice quiet only under Okabe-Ito (sheet rule) versus in the base
  stylesheet. The owner chose the base stylesheet so every scheme gets it.
- A 1.5px info border like the drive boxes versus the alert's 1px. 1px
  keeps the notice's box size unchanged in every scheme.

## Left to the builder

Test names and the exact style-guide wording.
