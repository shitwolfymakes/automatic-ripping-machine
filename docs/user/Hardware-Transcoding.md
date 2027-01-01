# Hardware Transcoding

Transcoding video with HandBrake is the most CPU-intensive thing ARM does. If
your host has an Intel iGPU (Quick Sync), an AMD GPU (VAAPI), or an NVIDIA GPU
(NVENC), you can offload it to the GPU: much faster, at a modest quality cost
versus a slow CPU encode.

> **You do not build HandBrake, install codecs, or edit compose files by hand in
> v3.** The transcode image already ships HandBrake + ffmpeg with the
> QSV/NVENC encoders built in, plus an ffmpeg VAAPI path for AMD. The installer
> detects your GPUs automatically and wires them up; on NVIDIA it also offers
> to install the NVIDIA Container Toolkit. The Backend then probes each device
> with a real test encode and only ever claims one that verified.

## Is my GPU supported?

| Vendor | Path | Minimum hardware |
|---|---|---|
| **Intel** | Quick Sync (QSV) | Gen12+ (Alder Lake / N-series) or newer. Gen 9 through 11 (Skylake through Ice Lake) have no working QSV runtime on this image; see [Why a device verifies nothing](#why-a-device-verifies-nothing) below. |
| **AMD** | VAAPI (via Mesa, ffmpeg) | Radeon RX 400 / 500, Vega / Radeon VII, Navi series or newer, with the `amd` transcode image variant built. |
| **NVIDIA** | NVENC | GeForce GTX Pascal (1050+) or RTX Turing (1650+, 2060+), on host driver 530 or newer. The installer skips NVENC on older drivers, so the GPU never appears. |

CPU-only hosts need none of this: the base stack transcodes on CPU with zero
configuration.

## The encoder catalog

A transcode preset names one **encoder** (not a codec plus a hardware
preference like older builds). ARM derives everything else, including whether
to claim a GPU, from that id:

| Encoder id | Meaning | Engine | Runs on |
|---|---|---|---|
| `preset` | HandBrake preset's own encoder (used as-is) | HandBrake | whatever the preset itself asks for |
| `cpu_h264` / `cpu_h265` / `cpu_av1` | Software encode, never queues for a GPU | HandBrake (x264 / x265 / SVT-AV1) | CPU |
| `any_h264` / `any_h265` / `any_av1` | Prefer a verified GPU; fall back to CPU if none exists on this host | resolved at claim time | best verified GPU, else CPU |
| `qsv_h264` / `qsv_h265` / `qsv_av1` | Intel Quick Sync only | HandBrake | a verified Intel QSV device |
| `nvenc_h264` / `nvenc_h265` / `nvenc_av1` | NVIDIA NVENC only | HandBrake | a verified NVIDIA device |
| `vaapi_h264` / `vaapi_h265` / `vaapi_av1` | AMD (Mesa VAAPI) only | ffmpeg | a verified AMD device |

The preset editor's **Encoder** field is fed from `GET /api/encoders`, which
groups these the same way: HandBrake preset's own, CPU, Any GPU, then one
group per vendor. An encoder your deployment currently cannot satisfy shows
disabled with the reason (for example, "no enabled device has verified
`qsv_h265`").

## Eligibility and the claim

A GPU row is **eligible** for a codec only when it is enabled, has been
probed at least once, and that probe actually verified the codec. An
unprobed device is listed in Settings but can never take GPU work.

What happens when a transcode task reaches the front of the queue depends on
the preset's encoder:

- **`preset` / `cpu_*`**: always spawns on CPU, never waits on hardware.
- **`any_<codec>`**: picks the best eligible device (NVIDIA, then Intel, then
  AMD, then device path) if one is free. If every eligible device is busy,
  the task queues. **If no eligible device exists at all on this host, the
  task runs the CPU encoder for that codec** instead of waiting, so a
  built-in preset that defaults to `any_h265` keeps working on a CPU-only box.
  The HandBrake preset's own settings (filters, quality, audio) apply when
  the job runs on the CPU, NVENC or QSV, but not when it lands on an AMD
  (VAAPI) device, which encodes through ffmpeg instead and takes only the
  preset's maximum picture size. A WebM preset never
  lands on an AMD device (see below); it takes another vendor or the CPU.
- **Picture on AMD**: video larger than the preset's maximum size is shrunk
  to fit; smaller video is never enlarged. 10-bit video (HDR included) stays
  10-bit in H.265 and AV1 when the card can encode it, and becomes 8-bit on
  cards that cannot and in H.264; the colour tags are copied as they are, so
  such an 8-bit file still describes itself as HDR. A profile's extra
  arguments go to the encoding ffmpeg; in a padded encode (see the transcode
  README) only `-movflags` is handed on to the ffmpeg that writes the file.
- **Containers on AMD**: the ffmpeg VAAPI path copies the source audio,
  which WebM cannot carry, so it writes MKV or MP4 only. MP4 cannot hold
  TrueHD or MLP, so those tracks are converted to AAC there. The API refuses a
  `vaapi_*` encoder with a WebM container (`422`), and the preset form
  disables WebM for those encoders.
- **`<vendor>_<codec>`** (a specific `qsv_*`, `nvenc_*` or `vaapi_*` id): picks
  a free eligible device of that vendor if one exists; if all are busy, the
  task queues. If **no** device of that vendor has verified the codec, the
  task is refused rather than silently running elsewhere:
  - **At apply time**, the API returns `422` and never creates the task.
  - **If a device stops being eligible while the task is already queued**
    (disabled, removed, or re-probed without that codec), the task fails
    with `last_error`:

    ```text
    no enabled device has verified <encoder id>; re-probe or enable it in Settings > GPUs
    ```

    It's retryable through the normal retry path once the device is fixed.
- If every eligible device for an encoder (including an `any_*` pick) is
  in the middle of being probed right now, the task queues rather than
  falling back to CPU. It is only unavailable for that tick.
- If no device is eligible yet, but an enabled device that could serve the
  encoder has never been probed and its probe is scheduled or running (the
  boot pass, a re-probe, or enabling the row), the task queues until that
  probe finishes, for `any_*` and vendor-pinned encoders alike, and a
  vendor-pinned apply is not refused meanwhile. Once the probe is done, the
  rules above apply to its result. A never-probed device that no probe is
  scheduled for does not hold work back.
- A preset whose stored encoder id no longer exists in the catalog (a stale
  row from a removed encoder) is refused at apply and fails at dispatch with
  `preset <id> has unknown encoder '<value>'`. Only that task fails; siblings
  in the same session keep running.

## GPU runs start from the family's own HandBrake preset

ARM does not swap the encoder into a CPU preset (`--preset "H.265 MKV 1080p30"
--encoder nvenc_h265`). That kept the x265 quality number as an NVENC CQ, kept
CPU deinterlacing, kept the 30 fps cap and dropped 10-bit. Instead, each
HandBrake profile carries a base preset per encoder family: a run on NVENC or
QSV starts from that family's own HandBrake preset, and `--encoder` is only
emitted for a same-family bit-depth change or an empty base. The stock CPU
bases ("H.265 MKV 1080p30", "H.265 MKV 2160p60 4K") get the matching NVENC and
QSV presets filled in when a profile is created, and on save while the bases
were stock-filled or unset; bases you set yourself are kept. The preset editor
lists them under **Base preset per encoder**.

A GPU run keeps these from the profile's own base: the crop mode, the
foreign-audio subtitle search and burn settings, and the audio fallback. The
container follows the profile, not the GPU preset's MP4. A family with no base
is skipped at claim time (`no_base_for_family`), so the job runs on a family
that has one, else on the CPU; the skipped family is logged.

The built-in profiles carry a track policy on every HandBrake family, CPU and
GPU alike (an AMD device runs ffmpeg instead and keeps every audio and subtitle
track as it is, see above).
Subtitles: every track in the preferred subtitle list (every track when the
list is empty) is kept as its own track, nothing is burned in, and the
foreign-audio scan stays on and keeps what it finds as a forced track. Audio:
every track in the preferred audio list is kept, AC-3, E-AC-3, DTS, DTS-HD and
TrueHD pass through, and a stereo AAC track is encoded beside each; a codec
HandBrake cannot pass through (LPCM, say) becomes AAC. Upgrading gives the same
policy to a profile cloned from a built-in and never edited. An edited clone or
an imported profile keeps its own settings; the profile editor's Subtitles and
Audio tabs are where to change them. Keep MKV for subtitles: an MP4 output
burns the first subtitle track in and drops the rest.

A profile whose base preset encodes with none of the families its encoder can
reach (H.265 on "H.264 MKV 1080p30", say) is refused on create and save with a
`422` that names a base that works, or says to leave the base empty where
HandBrake has none (H.264 on NVENC and QSV). So is a HandBrake profile with
neither a base preset nor settings; the `vaapi_*` encoders run ffmpeg and need
neither. The editor disables bases the chosen encoder cannot run on. A profile
already saved either way is not converted: its preset view, and the failure of
any task it runs, say to delete it and import or create it again. It can still
be renamed.

Differences from the old swap: the Plex built-ins encode at the NVENC preset's
quality (27, preset medium) instead of 22 at slow, so files are smaller; they
keep the source frame rate instead of capping at 30; "Any GPU" H.264 and AV1
profiles, and H.265 on a non-stock CPU base (720p, say), run on the CPU unless
a GPU base is set; and the stock NVENC presets are 8-bit, so 10-bit is dropped
on a GPU unless the profile sets a bit depth.

## Automatic changes: deinterlacing, hardware decoding, 10-bit and languages

Settings › Transcoding has four switches, and each HandBrake profile can
override any of them (Inherit takes the global value):

- **Deinterlacing**: Auto, Always or Off. Auto deinterlaces everything except
  Blu-ray, unclassified discs included (`--comb-detect --decomb`, which only
  touches combed frames). Off adds no deinterlace flag of its own, so the
  profile's base decides; a stock CPU base still decombs. If a profile's extra
  args name any HandBrake deinterlace option (`--decomb`, `-5`,
  `--deinterlace`, `-d`, `--bwdif`, `--comb-detect`, or their `--no-` forms),
  ARM adds no deinterlace flags at all and the job log shows
  `deinterlace=extra_args`.
- **Hardware decoding**: Auto or Off. Auto adds `--enable-hw-decoding nvdec`
  or `qsv` when the encode runs on that vendor's GPU; the CPU never gets a
  decode flag. Off adds no flag, so an imported profile's own `VideoHWDecode`
  setting still applies. The transcoder image's HandBrake is built with NVDEC
  enabled.
- **10-bit on a GPU without 10-bit**: Allow 8-bit or Require 10-bit. Both
  apply where the profile would encode at 10 bits: its block for the encoder
  sets `bit_depth: 10`, or its base preset for the family uses a 10-bit
  encoder. The stock NVENC and QSV bases are 8-bit, so a profile on one
  encodes at 8-bit either way unless it sets a bit depth. Allow 8-bit encodes
  at 8-bit on a GPU whose probe did not verify 10-bit for that codec, logs one
  line in the job log and drops block values the 8-bit encoder does not list.
  Require 10-bit holds the apply with its own reason (`ten_bit_unavailable`;
  a manual apply gets a 422), and a queued task waits for a GPU with 10-bit;
  an `any_*` profile falls back to the CPU only when no GPU has the codec at
  all.
- **Language lists**: Fill or Leave. Fill gives a profile that sets no audio
  or subtitle language list the preferred languages from Settings ›
  Transcoding (ISO 639-2 codes, in order of preference); a list the profile
  sets, an empty one included, is kept. The job log shows
  `languages=preferences` only when a fill applied. A code typed in the
  ISO 639-2/B form (`fre`, `ger`) is stored as the /T form HandBrake matches
  (`fra`, `deu`); HandBrake ignores the /B form without a warning. HandBrake
  takes its foreign-audio scan language from the first subtitle language and
  runs the scan only when the main audio track is in that language, so a
  French-first list on an English disc gets no scan.

Imported profiles start with deinterlacing and hardware decoding Off and
language lists Leave, are pinned to their exported encoder and carry an
**imported** badge; AMD VCE exports import as custom
profiles with a warning, with `VideoHWDecode` listed under "not imported". The
Backend resolves both behaviours per task from the disc type and sends them to
the transcoder with the task; the job log gets a `transcode behaviours: ...`
line and the full `HandBrakeCLI command: ...` line.

## The per-device probe

Capability comes from a **real test encode on the actual container image**,
not from an install-time `HandBrakeCLI --help` scrape. The Backend spawns a
short-lived probe container per GPU row (through the same docker client the
dispatcher uses, so a remote transcode host is covered too), generates a
2-second test clip, and tries every catalog GPU encoder of that row's vendor
against it. Whatever encodes cleanly becomes that row's verified list. Each
H.265 or AV1 encoder that passed is then tried again at 10-bit; a pass records
the `<codec>_10` kind, which only the 10-bit switch above reads and which never
counts towards a GPU being usable. The error of every failed run is stored per
encoder, and Settings > GPUs lists them under the row (a 10-bit failure as a
muted note, an 8-bit one as an error). The probe container gets 210 s for all
of its encodes; the Settings page stops waiting for a result after 4 minutes.

**When a probe runs:**

- **At Backend boot**, a background pass probes every enabled row that was
  never probed, or whose last probe verified nothing, one row at a time. This
  never blocks startup. Every never-probed row the pass will visit counts as
  awaiting its probe from the moment the Backend starts, so work that such a
  row could serve queues until that row's probe finishes (see above) instead
  of running on CPU or failing. This is what happens on the first boot after
  an upgrade, when every row starts unprobed.
- **When you enable a never-probed row** in Settings > GPUs, its probe is
  scheduled in the background.
- **On demand**, from Settings > GPUs: **Re-probe** on one row, or
  **Re-probe all**. Rows refresh live over the `gpu.probed` WebSocket event.

A row already running a transcode, or mid-probe, is skipped by both a new
probe request and the dispatcher's claim, so a probe and a real job never
collide over the same device.

### Why a device verifies nothing

"Verified nothing" is an explicit, visible state (not the same as "never
probed"): the row shows a probed timestamp but an empty verified list, plus
`probe_error` when the probe process itself failed. The two most common
causes:

- **AMD**: HandBrakeCLI is in fact compiled with its own AMD encoder
  (VCE/AMF), the same as QSV and NVENC, but it never runs in any of these
  images: AMD's proprietary AMF runtime isn't packaged for Debian, so it
  isn't installed anywhere, and supporting it is deferred pending hardware
  testing. That's why the AMD path is ffmpeg through Mesa's VAAPI driver
  instead. It needs the `amd` transcode image variant (`mesa-va-drivers`)
  actually present on the docker host; on the base image alone, an AMD row
  verifies nothing. See [Image variants](#image-variants) below. Images built
  before the probe used a 640x480 clip report H.265 as unsupported on cards
  with a larger minimum picture size, such as the RX 9070; update the image
  and re-probe the device.
- **Intel Gen 9 through 11** (Skylake through Ice Lake): these need Intel's
  legacy Media SDK runtime (`libmfx1`), which trixie no longer ships and this
  image does not install. These rows verify nothing on any current image;
  the built-in `any_*` presets still run on CPU for them.

A probe that could not run at all (rather than running and verifying
nothing) records one of these in `probe_error`:

- `probe could not create its test clip: ...`, meaning the container itself
  couldn't generate ffmpeg's test source.
- `probe misconfigured: ...`, meaning the probe was started without the
  vendor or device it needed.
- otherwise, a message telling you to rebuild or pull the image, plus a tail
  of the container's stderr: usually a transcode image that predates the
  `--probe-device` worker mode.

When the probe container never got to test the device (it could not start,
the docker host failed mid-wait, or it ran past the 210 s timeout), the row
keeps the encoders it had verified before and records only `probe_error`.
A transient docker fault on a re-probe therefore never turns a working
device into "Verified nothing"; re-probe once the host is reachable again.
The exception is a start failure about the device itself: when docker
cannot pass the device node in (it is gone, or its driver is broken), the
row records "Verified nothing", so tasks stop being sent to it and fall
back to the CPU encoder until a re-probe succeeds.

## Image variants

Vendor userspace lives in per-vendor image targets, not the base image:

| Target | Adds | Serves |
|---|---|---|
| `base` | HandBrake (built with QSV/NVENC enabled), system ffmpeg | CPU encoders, NVENC (NVIDIA's driver + Container Toolkit inject the rest at run time) |
| `intel` | `intel-media-va-driver-non-free`, `i965-va-driver`, `libvpl2`, `libmfx-gen1.2` | Intel QSV |
| `amd` | `mesa-va-drivers` from trixie-backports | AMD, through ffmpeg's VAAPI encoder |

`devtools/setup-dev.sh` builds the `intel` and/or `amd` variant only for the
vendors it detects on this host (neither with `--ripper-only`). Production
CI builds and publishes all three.

**Naming convention**: the variant tag is `<ARM_TRANSCODE_IMAGE>` with its
tag suffixed `-intel` / `-amd`, for example `arm-transcode:latest-intel`. The
Backend derives this automatically for a QSV or VAAPI claim. The published
base image also carries a `-nvidia` tag (`arm-transcode:latest-nvidia`,
`arm-transcode:v3.1.0-nvidia`): the same image under a vendor name, so the
three vendors are named alike. NVENC and CPU spawns use the unsuffixed base
tag; nothing is derived for NVENC, since it needs nothing baked in beyond the
HandBrake build. Pointing `ARM_TRANSCODE_IMAGE_NVENC` at the `-nvidia` tag
pulls the same image.

**Setting `ARM_TRANSCODE_IMAGE` does not rename the compose-built variants.**
They stay `arm-transcode:latest-intel` / `arm-transcode:latest-amd` unless
you also set `ARM_TRANSCODE_IMAGE_QSV` / `ARM_TRANSCODE_IMAGE_VAAPI` to
match. An explicit per-vendor override always wins:

```bash
ARM_TRANSCODE_IMAGE_QSV=myregistry/arm-transcode:v3.1.0-intel
ARM_TRANSCODE_IMAGE_VAAPI=myregistry/arm-transcode:v3.1.0-amd
ARM_TRANSCODE_IMAGE_NVENC=myregistry/arm-transcode:v3.1.0-nvidia
```

**When the derived or overridden variant is missing** (not present on the
docker host and no override), the Backend pulls it on demand before a spawn
or a probe. A pull that fails is remembered for 10 minutes so a spawn or
probe doesn't retry a dead registry every tick; every attempt in that window
falls back to the base image, where a QSV or AMD device verifies nothing
until the variant is actually available. The Diagnostics page never
triggers a pull itself: it only reports whether a needed variant is present
locally, will be pulled on first use, or recently failed to pull.

### Building variants on a remote transcode host

If `ARM_TRANSCODE_DOCKER_HOST` points at a remote docker daemon (a separate
GPU box), that daemon needs its own copy of the variant images; the Backend
never ships one over. Build them there directly against the remote docker
socket:

```bash
DOCKER_HOST=ssh://user@transcoder-host docker build \
    --target intel -t arm-transcode:latest-intel .
DOCKER_HOST=ssh://user@transcoder-host docker build \
    --target amd -t arm-transcode:latest-amd .
```

Run this from a checkout of this repo (the build context needs
`services/transcode/Dockerfile` and the workspace it copies in), after any
change to the transcode image or on the remote host's own upgrades.

## Offload host

With `ARM_TRANSCODE_DOCKER_HOST` set (the installer's `offload` profile),
transcoders run on another machine's docker daemon and call the Backend
back on `ARM_TRANSCODE_BACKEND_URL`. Three things must hold:

- **The URL is reachable from the offload host, and its certificate fits.**
  The transcoder verifies the Backend's certificate against the ARM CA, so
  the URL's host (an IP address or a name) must be one of the Backend
  certificate's subject alternative names. The installer adds the host from
  `--offload-backend-url` when it issues that certificate. If the Backend's
  address changes (a new DHCP lease, a renamed host), re-run
  `armctl install --offload-backend-url https://<new-address>:<port>`: it
  writes the new URL and reissues the certificate with the new name. Prefer
  a name or a reserved address, and check the name resolves to the same
  place on the offload host as on the Backend host.
- **The offload daemon sees the same paths.** Spawned transcoders bind
  `ARM_HOST_RAW_PATH`, `ARM_HOST_MEDIA_PATH`, `ARM_HOST_LOGS_PATH` and
  `ARM_HOST_CERTS_PATH` exactly as written, on the offload host. Mount the
  shared storage there at those same paths.
- **Changes to `.env` need the containers recreated.** `docker restart` keeps
  the old environment; run `armctl up` instead.

The Backend checks the first point itself: while the URL does not answer
over TLS from the Backend host, the Diagnostics page shows the transcoder
check as a warning naming the URL, the address it resolved to and the
reason (for example a certificate that is not valid for that address), and
no transcoder is spawned. At startup that URL is this Backend's own, which
cannot answer before it is serving, so the startup check logs it as a
warning and rechecks for a few minutes; it becomes an error only if the URL
stays unreachable. The check runs on the Backend host, so a name that
resolves differently on the offload host can still pass it; compare the
address in the detail with what the offload host resolves.

The opposite can happen too: the Backend container may be unable to reach a
URL that the offload host reaches fine (a router without NAT hairpinning, a
firewall in front of the published port, or split DNS). If you have checked
that the offload host can reach the URL, set
`ARM_TRANSCODE_BACKEND_URL_CHECK=warn` in `.env` and recreate the containers.
The check then still shows on the Diagnostics page, but no longer stops
transcoders from being spawned.

## Enabling GPU transcoding

There's nothing to enable by hand beyond the image build above: **the
installer detects your GPUs and wires them up.** When you run `armctl install`
(or `devtools/setup-dev.sh` for a dev checkout) it enumerates your hardware:

- **Intel QSV / AMD VAAPI**: lists `/dev/dri/renderD*` and reads each card's
  vendor ID (`0x8086` Intel, `0x1002` AMD).
- **NVIDIA NVENC**: runs `nvidia-smi -L`, one entry per GPU.

The result is written to the `ARM_GPUS` line in `~/arm/.armctl/.env` as a JSON
array, for example:

```bash
ARM_GPUS=[{"vendor":"qsv","device_path":"/dev/dri/renderD128","encoder_kinds":[]}]
```

`encoder_kinds` here is only a hint for the initial seed; every seeded row
starts with `encoder_kinds: []` and `probed_at: NULL`, and the Backend's
boot probe pass verifies it for real on first start. The Backend reads
`ARM_GPUS` at startup to populate its GPU table (only when that table is
still empty), and the dispatcher passes the right device into each
short-lived transcoder container it spawns. No overlay file, no
`COMPOSE_FILE` juggling, no GPU access on the Backend itself.

To keep a list you wrote yourself (to leave a GPU out, or correct a wrong
detection), add `ARM_GPUS_MANUAL=true` to `.env`. ARM then keeps `ARM_GPUS`
as written on every run, and pulls the `-intel` / `-amd` images that list
calls for.

> **After any GPU or driver change** (new card, driver upgrade), re-run the
> installer (or `armctl up`) so `ARM_GPUS` is refreshed. The Backend reads
> `ARM_GPUS` only while the GPU list in Settings > GPUs is empty, so delete the
> existing rows there and restart the Backend to re-seed from the new list
> (it probes every newly-seeded row on boot). To refresh a single row without
> re-seeding, re-probe it from Settings > GPUs.

A ripper-only dev checkout (`devtools/setup-dev.sh --ripper-only`) skips this
detection entirely and writes `ARM_GPUS=[]` plus `ARM_TRANSCODE_CAPABLE=false`,
since a ripper-only box never spawns a local transcoder to hand a device to.
See [Configuring ARM § Ripper-only installs](Configuring-ARM#ripper-only-installs).

## NVIDIA: the Container Toolkit

NVENC needs the **NVIDIA Container Toolkit** on the host so the docker daemon
can pass GPU devices into the transcoder. When `armctl install` detects an NVIDIA
GPU without the toolkit registered, **it offers to install and configure it
for you** on Debian/Ubuntu hosts (with a confirmation prompt). The install
restarts Docker, so it is skipped while ARM is running: run `armctl down`, then
`armctl install` again. If the install fails, `armctl install` carries on
without it and lists it as skipped. On other distros it prints the steps. To do it manually:

```bash
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
    | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
    | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
    | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt update && sudo apt install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
```

You also need a working NVIDIA driver on the host (download from
<https://www.nvidia.com/en-us/drivers/>). Intel and AMD need no extra host
packages beyond the matching image variant above; the render-node device is
enough.

## Verifying it worked

Check **Settings > GPUs** in the UI: each row shows its verified encoders,
when it was last probed, and any probe error, with **Re-probe** available per
row. You can also check the backend log:

```bash
armctl compose logs arm-backend | grep -i "gpu probe"
```

Transcode presets built around `any_h264` / `any_h265` / `any_av1` prefer a
verified GPU, queue if every matching device is busy, and fall back to CPU
only if this host has no eligible device for that codec at all. A preset
pinned to a specific vendor (`qsv_h265`, and so on) never silently runs
elsewhere: it waits for that hardware, or is refused with a named reason. If
nothing is detected, ARM transcodes on CPU and everything still works.

See [Troubleshooting § GPU isn't detected](Troubleshooting#gpu-isnt-detected) if
detection comes up empty.
