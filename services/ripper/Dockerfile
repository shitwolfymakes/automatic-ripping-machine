# TODO(v3-release): pin both stages by @sha256:<digest> — see docs/developers/architecture/06-deployment.md

# Last-resort local source for the MakeMKV tarballs, signed sha file and
# sdf.bin, for when makemkv.com and the mirror both fail. Empty by default;
# a build fills it from a host directory (layout: see install_makemkv.sh):
#   docker buildx build --build-context makemkv-local=/path/to/dir ...
FROM scratch AS makemkv-local

# ---------- Stage 1: build MakeMKV from upstream signed tarballs ----------
FROM python:3.14-slim-bookworm AS mkv-build

ENV DEBIAN_FRONTEND=noninteractive

# Build deps for makemkv-oss + makemkv-bin. HandBrake is not built here; the
# transcode container carries it.
# qtbase5-dev is needed because MakeMKV's OSS configure builds a GUI that we
# never ship; we only copy makemkvcon out into the runtime stage.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        dirmngr \
        g++ \
        gcc \
        gnupg \
        libavcodec-dev \
        libexpat-dev \
        libssl-dev \
        make \
        pkg-config \
        qtbase5-dev \
        wget \
        zlib1g-dev \
        libtesseract-dev \
        libleptonica-dev \
    && rm -rf /var/lib/apt/lists/*

# Optional internal mirror for the MakeMKV artifacts (see install_makemkv.sh
# for the expected layout). The URL is a plain ARG in this discarded build
# stage; the password is a BuildKit secret so it never enters image history
# or logs (pass with --secret id=makemkv_mirror_password[,env=...]).
ARG MAKEMKV_MIRROR_URL=

# Pinned MakeMKV release (empty = whatever makemkv.com lists as current).
# Held at 1.18.4: MakeMKV 2.0.0's makemkvcon segfaults opening any
# UNENCRYPTED Blu-ray (no AACS directory), i.e. every decrypted backup -
# ISO or BDMV folder - while 1.18.4 reads the same disc fine. The crash is in
# the closed makemkvcon binary, independent of key, keydb, distro/glibc and
# Java (reproduced 2026-10-02; upstream thread: forum.makemkv.com t=42469).
# Retail (encrypted) discs may be fine on 2.0.0. Re-test a decrypted backup
# before raising this to a 2.0.x release.
ARG MAKEMKV_VERSION=1.18.4

COPY services/ripper/install/install_makemkv.sh /install_makemkv.sh
RUN --mount=type=secret,id=makemkv_mirror_password \
    --mount=type=bind,from=makemkv-local,target=/makemkv-local \
    chmod +x /install_makemkv.sh && /install_makemkv.sh

# ccextractor is built in the same stage so MakeMKV can call it as
# /usr/local/bin/mmccextr at runtime for closed-caption SRT extraction.
# Skipped by Debian since buster — built from upstream v0.94 with -without-rust
# to avoid the cargo toolchain + crates.io fetch (the slowest part of this
# stage). OCR is compiled in unconditionally by upstream, hence the tesseract/
# leptonica -dev deps above; see install_ccextractor.sh for the details.
COPY services/ripper/install/install_ccextractor.sh /install_ccextractor.sh
RUN chmod +x /install_ccextractor.sh && /install_ccextractor.sh

# ---------- Stage 2: runtime image ----------
# Named so publish-main.yml's nightly rebuild can refresh this stage alone
# (no-cache-filters) while reusing the pinned MakeMKV build above.
FROM python:3.14-slim-bookworm AS runtime

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv

# Runtime deps: MakeMKV handles its own DVD CSS, so we deliberately skip
# libdvd-pkg / libdvdcss here. Keeps the image to main-repo packages only and
# avoids enabling contrib / non-free.
# The JRE lets makemkvcon run a Blu-ray's BD-J program, which it uses to find
# the real title on discs with obfuscated playlists.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tini \
        gosu \
        ca-certificates \
        curl \
        abcde \
        cdparanoia \
        eject \
        file \
        flac \
        util-linux \
        libdiscid0 \
        libavcodec59 \
        libexpat1 \
        libssl3 \
        udftools \
        7zip \
        libtesseract5 \
        liblept5 \
        openjdk-17-jre-headless \
    && rm -rf /var/lib/apt/lists/*

# Pull MakeMKV binaries + libs from the build stage. The bin tarball installs
# libmakemkv*, libdriveio*, and libmmbd* under /usr/local/lib/; nothing else
# in the build stage targets /usr/local/lib/, so copying the whole tree is safe.
# `mmgplsrv` is built by makemkv-oss and invoked by makemkvcon for libavcodec-
# backed decode paths — without it, some Blu-rays log MSG:4041 and degrade or
# fail, even though simpler discs scan/rip fine.
COPY --from=mkv-build /usr/local/bin/makemkvcon /usr/local/bin/makemkvcon
COPY --from=mkv-build /usr/local/bin/mmgplsrv /usr/local/bin/mmgplsrv
COPY --from=mkv-build /usr/local/bin/ccextractor /usr/local/bin/ccextractor
# mmccextr is the path MakeMKV calls; recreate as a symlink here rather than
# COPYing the symlink (BuildKit dereferences single-file symlink COPYs and
# would duplicate the binary).
RUN ln -sfn /usr/local/bin/ccextractor /usr/local/bin/mmccextr
COPY --from=mkv-build /usr/local/lib/ /usr/local/lib/
COPY --from=mkv-build /usr/local/share/MakeMKV /usr/local/share/MakeMKV
RUN ldconfig

# Pre-create the arm user's home so update_key.sh has somewhere to write.
# The shared entrypoint creates the arm user with --no-create-home; we own
# /home/arm at PUID=1000 (the entrypoint will usermod it on PUID changes).
RUN mkdir -p /home/arm/.MakeMKV \
    && chown -R 1000:1000 /home/arm

COPY services/ripper/install/update_key.sh /usr/local/bin/update_key.sh
RUN chmod +x /usr/local/bin/update_key.sh

# Community-keydb (FindVUK) fetcher; run per-rip by the JobController. Needs
# `file` (ZIP validation, installed above) + python3 (zipfile extraction, from
# the base image) + curl (download). See arm_ripper/community_keydb.py.
COPY services/ripper/install/update_keydb.sh /usr/local/bin/update_keydb.sh
RUN chmod +x /usr/local/bin/update_keydb.sh

COPY services/ripper/install/mirror_fetch.sh /usr/local/bin/mirror_fetch.sh
COPY services/ripper/install/update_sdf.sh /usr/local/bin/update_sdf.sh
RUN chmod +x /usr/local/bin/update_sdf.sh

# Bake a baseline MakeMKV SDF so protected-disc scans never hang on the
# first-boot SDF download (the runtime update_sdf.sh keeps it current).
# It lives in a seed dir, not in ~/.MakeMKV (a named volume since #701): the
# entrypoint's seed_makemkv_sdf copies it in when the volume has none or the
# seed is newer.
# Upstream first, then the optional internal mirror — same order as the
# runtime script, so the build rides out a makemkv.com outage — and the
# makemkv-local build context's sdf.bin only when every remote fails.
ARG MAKEMKV_MIRROR_URL=
RUN --mount=type=secret,id=makemkv_mirror_password \
    --mount=type=bind,from=makemkv-local,target=/makemkv-local \
    set -eu; \
    mkdir -p /usr/local/share/arm/makemkv-seed; \
    . /usr/local/bin/mirror_fetch.sh; \
    if [ -s /run/secrets/makemkv_mirror_password ]; then \
        MAKEMKV_MIRROR_PASSWORD="$(cat /run/secrets/makemkv_mirror_password)"; \
    fi; \
    sdf_mirror="$(mirror_url_for sdf.bin)"; \
    for url in https://www.makemkv.com/svq/sdf.bin https://www.makemkv.info/svq/sdf.bin $sdf_mirror; do \
        set --; \
        if mirror_is_mirror_url "$url" && [ -n "${MAKEMKV_MIRROR_PASSWORD:-}" ]; then \
            set -- -H "X-SHARE-PASSWORD: ${MAKEMKV_MIRROR_PASSWORD}"; \
        fi; \
        curl -fsSL --connect-timeout 15 --max-time 120 "$@" \
            -o /usr/local/share/arm/makemkv-seed/sdf.bin "$url" && break; \
        rm -f /usr/local/share/arm/makemkv-seed/sdf.bin; \
    done; \
    if [ "$(stat -c %s /usr/local/share/arm/makemkv-seed/sdf.bin 2>/dev/null || echo 0)" -lt 262144 ] \
        && [ -s /makemkv-local/sdf.bin ]; then \
        echo "every remote sdf.bin source failed; using /makemkv-local/sdf.bin"; \
        cp /makemkv-local/sdf.bin /usr/local/share/arm/makemkv-seed/sdf.bin; \
    fi; \
    test "$(stat -c %s /usr/local/share/arm/makemkv-seed/sdf.bin)" -ge 262144 \
    && touch /usr/local/share/arm/makemkv-seed/.sdf_refreshed

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /uvx /usr/local/bin/

WORKDIR /app

# Source must land before `uv sync` because hatchling validates each workspace
# package's force-include (e.g. arm_ripper/py.typed) at install time.
COPY pyproject.toml /app/pyproject.toml
COPY uv.lock /app/uv.lock
COPY packages/arm_common /app/packages/arm_common
COPY services/backend/pyproject.toml /app/services/backend/pyproject.toml
COPY services/ripper /app/services/ripper

RUN uv sync --frozen --package arm_ripper --no-dev

COPY services/_common/docker-entrypoint.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh

# Ship the project license in the image (placed late — it rarely changes, so
# it never busts the cache of the uv-sync layer above).
COPY LICENSE /LICENSE

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONPATH="/app/services/ripper"

WORKDIR /app/services/ripper

ENTRYPOINT ["/docker-entrypoint.sh"]
CMD ["python", "-m", "arm_ripper.main"]
