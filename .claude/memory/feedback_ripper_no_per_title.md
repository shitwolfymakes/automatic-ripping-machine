---
name: Ripper uses one makemkvcon invocation per disc by default
description: v3 ripper's default rip method runs `makemkvcon mkv ... all <outdir>` once per disc; per-title invocations (`mkv ... <title>`) are an opt-in rip method for drives that stay ready between runs, because the idle gap between titles surfaced kernel autosuspend + SCSI NOT_READY failures on USB Blu-ray drives.
type: feedback
---

A DVD/BD rip reads the disc one of two ways (`RipInvocation`), chosen per job at Start from its `RipMethod`:

- `mkv_all` (the default): one `makemkvcon mkv -r --progress=-stdout --minlength=N dev:<device> all <outdir>` per disc. Per-title outcomes are reconstructed from the robot stream (`MSG:5018`/`MSG:5003` + the post-exit `title_tNN.mkv` walk).
- `per_title`: one `makemkvcon mkv … <title>` per ticked, unsettled title, each into its own folder. The `auto` method picks it when Start leaves an eligible title unticked, else `mkv_all`.

The method is a setting: `Config.rip_method` (default `mkv_all`), overridden per drive by `Drive.rip_method` (NULL follows the global one). A new job snapshots it.

**Why the default stays `mkv_all`:** Phase 3 originally shipped a Python loop calling `rip_title(title_index=N)` once per selected title. Between titles the drive briefly idled; on an LG BP50NB40 USB-BD drive (and likely other USB-BD drives) the kernel would autosuspend the device or the medium would report SCSI `NOT_READY: LOGICAL UNIT IS IN PROCESS OF BECOMING READY` for 30–60 s. Four production rips over a week ended in partial failures or hangs. v2 never had this failure mode because it ran `mkv … all` once per disc: the drive stays open, with no gap and no autosuspend window. Per-title came back (#815) as an opt-in because it skips unticked titles and lets a resume rip only what's left, which a drive that stays ready between runs can use.

**How to apply:**
- Never add per-title invocations or in-process drive polling to the `mkv_all` path.
- A per-title run passes the scan's `--minlength`: MakeMKV numbers titles after its length filter, so any other minimum makes title N in the rip a different title from N in the scan.
- Each per-title run first waits on `drive_ready.wait_until_readable` (status ioctl plus a 2 KiB read at offset 0, up to 60 s), and a title that fails NOT_READY is tried once more. That gate belongs to the per-title loop only; `drive_status.probe_drive_media` stays ioctl-only for the heartbeat and the manual-trigger pre-check.
- If a drive misbehaves between titles under `per_title`, set that drive to `mkv_all`, or use host-side `usbcore.autosuspend=-1` / per-device `power/control=on`, before adding more in-process polling.
- The host-side minimum length is `ARM_MIN_LENGTH_SECONDS` (default 600); `Session.overrides_json["min_length_seconds"]` overrides it per rip.

The reversion narrative behind the default lives at [docs/plans/MASTER_IMPLEMENTATION_PLAN.md § Phase 15.5](../../docs/plans/MASTER_IMPLEMENTATION_PLAN.md).
