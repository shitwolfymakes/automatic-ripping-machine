# TODO(v3-release): pin base image by @sha256:<digest> — see docs/developers/architecture/06-deployment.md

# ---- HandBrake CLI builder ------------------------------------------------
# Debian's `handbrake-cli` package ships with NO hardware encoders (only x264/
# x265/SVT-AV1 software), so we compile HandBrakeCLI from source with the HW
# encoders enabled: --enable-nvenc (NVIDIA), --enable-qsv (Intel), --enable-vce
# (AMD VCN). --enable-nvdec builds in NVDEC (NVIDIA hardware decode), used when
# the hardware-decoding behaviour is Auto. The runtime stage below copies this binary over Debian's, reusing
# Debian's dependency closure. Trixie builder so sonames match the runtime
# (both stages move together: bookworm's intel-media-va-driver-non-free 23.1 /
# libmfx-gen 23.x predate Intel Arc Battlemage (B580); trixie ships 25.2.3 /
# 25.1.4, which support it).
# Pinned to a release tag; bump HANDBRAKE_VERSION to upgrade.
FROM debian:trixie AS handbrake-builder
ARG HANDBRAKE_VERSION=1.11.1
# nv-codec-headers pin. HandBrake 1.11.x defaults to 13.0.19.0, whose NVENC API
# (13.0) demands NVIDIA driver >= 570. Stable distros lag: Debian 13 (trixie)
# ships driver 550 from `nvidia-driver` and going off-package isn't advisable, so
# the 13.0 default makes every GPU encode die `rc=3` at `avcodec_open`
# ("Driver does not support the required nvenc API version"). We override the
# pin to 12.1.14.0, which (a) FFmpeg 8.0.1 — what HandBrake 1.11.1 bundles —
# accepts (its floor is `ffnvcodec >= 12.1.14.0`) and (b) requires only driver
# >= 530.41.03. NVENC is backward-compatible, so the binary still runs on 570+
# hosts; we just forgo 13.0-only features ARM doesn't use (h264/h265 only).
# Keep ARM_NVENC_MIN_DRIVER (deploy/lib/detect.sh) in sync with the
# driver floor of whatever version is pinned here. Re-verify both the FFmpeg floor
# and the driver requirement when bumping HANDBRAKE_VERSION.
ARG NVCODEC_VERSION=12.1.14.0
ARG NVCODEC_SHA256=62b30ab37e4e9be0d0c5b37b8fee4b094e38e570984d56e1135a6b6c2c164c9f
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        autoconf automake build-essential ca-certificates cmake git \
        libass-dev libbz2-dev libfontconfig-dev libfreetype-dev libfribidi-dev \
        libharfbuzz-dev libjansson-dev liblzma-dev libmp3lame-dev libnuma-dev \
        libogg-dev libopus-dev libsamplerate0-dev libspeex-dev libtheora-dev \
        libtool libtool-bin libturbojpeg0-dev libvorbis-dev libx264-dev \
        libxml2-dev libvpx-dev m4 make meson nasm ninja-build patch pkg-config \
        tar zlib1g-dev curl libssl-dev clang \
        libva-dev libdrm-dev \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --branch "${HANDBRAKE_VERSION}" --depth 1 https://github.com/HandBrake/HandBrake.git /HandBrake
WORKDIR /HandBrake
# Re-pin the contrib nv-codec-headers (see ARG comment above for the why). The
# version string appears in both the basename and the FFmpeg release path, so a
# global swap rewrites every URL; the HandBrake-contribs mirror won't host the
# older tarball, but HandBrake's fetcher falls through to the FFmpeg upstream URL
# on 404. The grep asserts the patch landed so a future HANDBRAKE_VERSION bump
# that changes module.defs fails the build loudly instead of silently shipping
# the 570-only default.
RUN set -eux; \
    sed -i \
      -e "s|13\.0\.19\.0|${NVCODEC_VERSION}|g" \
      -e "s|13da39edb3a40ed9713ae390ca89faa2f1202c9dda869ef306a8d4383e242bee|${NVCODEC_SHA256}|" \
      contrib/nvenc/module.defs; \
    grep -q "n${NVCODEC_VERSION}/nv-codec-headers-${NVCODEC_VERSION}.tar.gz" contrib/nvenc/module.defs; \
    grep -q "${NVCODEC_SHA256}" contrib/nvenc/module.defs
# `--launch` runs the build immediately; contrib libs (incl. nv-codec-headers
# and oneVPL) are fetched + built by HandBrake's own contrib system.
RUN ./configure --launch-jobs="$(nproc)" --launch --disable-gtk \
        --enable-qsv --enable-nvenc --enable-nvdec --enable-vce \
    && strip build/HandBrakeCLI \
    && grep -Eq '^FEATURE\.nvdec[[:space:]]*=[[:space:]]*1' build/GNUmakefile \
    && ./build/HandBrakeCLI --help 2>&1 | grep -q -- '--enable-hw-decoding'

# Dump the HandBrake preset schema (template keys and defaults, encoder preset/
# tune/profile/level lists, quality limits, filters, built-in presets) from the
# libhb just built, so the schema and the binary cannot disagree. The link line
# is HandBrakeCLI's (`make -n HandBrakeCLI` in build/); a HANDBRAKE_VERSION bump
# that changes the contrib libraries fails here loudly. The tag is passed in
# because hb_get_version() reports a snapshot string in a shallow clone. The
# count checks catch a dump that silently lost encoders or built-in presets;
# update them deliberately when bumping HANDBRAKE_VERSION.
COPY services/transcode/schema/hb_schema_dump.c /HandBrake/schema/hb_schema_dump.c
RUN set -eux; \
    cd build; \
    gcc -O2 -Wall -Wextra -Werror -fstack-protector-strong -D_FORTIFY_SOURCE=2 \
        -I./libhb/ -I./contrib/include -I./contrib/include/vpl \
        -o hb_schema_dump ../schema/hb_schema_dump.c \
        -Wl,--start-group ./libhb/libhandbrake.a -L./contrib/lib \
        -lpthread -ldl -lm -lnuma -lass -lavformat -lbz2 -lavfilter -lzimg -lavcodec \
        -lvpx -llzma -ldav1d -lspeex -lmp3lame -lopus -lz -lswresample -ldvdnav \
        -ldvdread -lswscale -lavutil -lva-drm -ldrm -lvpl -lstdc++ -lva -latomic \
        -ltheoraenc -ltheoradec -lvorbis -lvorbisenc -logg -lx264 -lbluray -pthread \
        -ljansson -lturbojpeg -lSvtAv1Enc -lx265 -Wl,--end-group; \
    mkdir -p /usr/share/arm; \
    ./hb_schema_dump "${HANDBRAKE_VERSION}" > /usr/share/arm/handbrake-schema.json; \
    python3 -c 'import json, sys; d = json.load(open(sys.argv[1])); \
assert len(d["video_encoders"]) == 38, len(d["video_encoders"]); \
assert len(d["builtin_presets"]) == 106, len(d["builtin_presets"])' \
        /usr/share/arm/handbrake-schema.json

# ---- runtime image: base --------------------------------------------------
# `base` carries everything except the vendor VAAPI/QSV drivers; the `intel`
# and `amd` targets at the bottom layer those on. `base` is the CPU + NVENC
# image (NVENC needs nothing baked in, see below) and the fallback the backend
# uses for a vendor whose variant image is absent.
FROM python:3.14-slim-trixie AS base

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv

# tini reaps HandBrake / ffmpeg subprocesses; gosu drops privileges to PUID;
# handbrake-cli + ffmpeg + flac are the encoder toolchain. util-linux pulls in
# `flock` for the atomic-rename safety net.
#
# The dispatcher spawns this image ephemerally per task and injects the right
# device access. `base` bakes in only the vendor-neutral VAAPI loader:
#   - libva2 / libva-drm2 / vainfo — the VAAPI loader + a probe tool.
# The vendor drivers live in the `intel` / `amd` targets below.
# We apt-install `handbrake-cli` for its full runtime dependency closure, then
# (further down) overwrite the binary with our HW-enabled build from the builder
# stage. NVENC needs nothing baked here: `libnvidia-encode` is injected at
# runtime by the host's NVIDIA Container Toolkit. The kernel device nodes
# (/dev/dri/*, /dev/nvidia*) are passed in per-container by the dispatcher.
#
# `python:3.14-slim-trixie` ships its base sources in deb822 format, split
# into a trixie/trixie-updates stanza and a trixie-security stanza, each with
# `Components: main` only. Intel's QSV/VAAPI userspace (installed by the
# `intel` target, which inherits these sources from `base`) lives in `contrib`,
# `non-free` and `non-free-firmware`, so widen every stanza's Components line
# in place (preserving the image's own URIs/Suites/Signed-By) rather than
# appending a hand-written legacy sources.list line: a legacy line would need
# a matching `[signed-by=…]` option to avoid a "Conflicting values ...
# Signed-By" apt error against this file's `Signed-By:` directive. The `test`
# below asserts the rewrite touched every `Components:` stanza in the file, so
# a future base-image change that reshapes debian.sources fails the build
# loudly instead of silently apt-installing from `main` only.
RUN set -eux; \
    sed -i 's/^Components: main$/Components: main contrib non-free non-free-firmware/' \
        /etc/apt/sources.list.d/debian.sources; \
    test "$(grep -c '^Components: main contrib non-free non-free-firmware$' /etc/apt/sources.list.d/debian.sources)" \
        = "$(grep -c '^Components:' /etc/apt/sources.list.d/debian.sources)"
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tini \
        gosu \
        ca-certificates \
        curl \
        handbrake-cli \
        ffmpeg \
        flac \
        util-linux \
        libva2 \
        libva-drm2 \
        vainfo \
    && rm -rf /var/lib/apt/lists/*

# Replace Debian's HW-less HandBrakeCLI with the HW-enabled build (NVENC/QSV/VCE).
COPY --from=handbrake-builder /HandBrake/build/HandBrakeCLI /usr/bin/HandBrakeCLI
# The schema dumped from that same build (see the builder stage).
COPY --from=handbrake-builder /usr/share/arm/handbrake-schema.json /usr/share/arm/handbrake-schema.json

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /uvx /usr/local/bin/

WORKDIR /app

# Same workspace install dance as the ripper image: source must land before
# `uv sync` so hatchling can validate every workspace package's force-include.
COPY pyproject.toml /app/pyproject.toml
COPY uv.lock /app/uv.lock
COPY packages/arm_common /app/packages/arm_common
COPY services/backend/pyproject.toml /app/services/backend/pyproject.toml
COPY services/ripper/pyproject.toml /app/services/ripper/pyproject.toml
COPY services/transcode /app/services/transcode

RUN uv sync --frozen --package arm_transcode --no-dev

COPY services/_common/docker-entrypoint.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh

# Ship the project license in the image (placed late — it rarely changes, so
# it never busts the cache of the uv-sync layer above).
COPY LICENSE /LICENSE

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONPATH="/app/services/transcode"

WORKDIR /app/services/transcode

ENTRYPOINT ["/docker-entrypoint.sh"]
CMD ["python", "-m", "arm_transcode.main"]

# ---- runtime image: intel -------------------------------------------------
# Intel QSV/VAAPI userspace on top of `base`:
#   - intel-media-va-driver-non-free + i965-va-driver: Intel VAAPI drivers
#     (modern + legacy iGPUs). The newer driver lives in Debian `non-free`.
#     Trixie ships intel-media-va-driver-non-free 25.2.3 / libmfx-gen 25.1.4,
#     which add support for Intel Arc Battlemage (B580); bookworm's 23.1 / 23.x
#     predate it.
#   - libvpl2 + libmfx-gen1.2: oneVPL dispatcher (libvpl2) AND the modern
#     oneVPL GPU runtime (libmfx-gen). The GPU runtime is REQUIRED on Gen12+
#     Intel (Alder Lake / N-series, iHD 23.x): without it, oneVPL falls back to
#     the legacy Media SDK (libmfxhw64) which dies with "Error setting child
#     device handle: -17" (rc=3) on that silicon. Verified on an N97.
FROM base AS intel
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        intel-media-va-driver-non-free i965-va-driver libvpl2 libmfx-gen1.2 \
    && rm -rf /var/lib/apt/lists/*

# ---- runtime image: amd ---------------------------------------------------
# mesa-va-drivers: the AMD VAAPI driver (VCN encode) on top of `base`, from
# trixie-backports. Trixie's own Mesa 25.0.7 crashes the video engine of an
# RX 9070 (VCN 5) on every PAL-sized H.265 encode; 26.1.6 is the first version
# seen not to, and the build fails should backports ever ship an older one.
FROM base AS amd
RUN printf '%s\n' \
        'Types: deb' \
        'URIs: http://deb.debian.org/debian' \
        'Suites: trixie-backports' \
        'Components: main' \
        'Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp' \
        > /etc/apt/sources.list.d/backports.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends -t trixie-backports mesa-va-drivers \
    && dpkg --compare-versions "$(dpkg-query -W -f='${Version}' mesa-va-drivers)" ge 26.1.6 \
    && rm -rf /var/lib/apt/lists/*
# A spawned container keeps nothing, and Mesa complains in every encode's output
# when the PUID user cannot create the cache folder.
ENV MESA_SHADER_CACHE_DISABLE=true

# ---- default target -------------------------------------------------------
# Last stage, so a plain `docker build` (no --target) produces the base image.
FROM base AS default
