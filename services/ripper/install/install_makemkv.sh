#!/usr/bin/env bash
# Build MakeMKV from upstream signed tarballs and install into /usr/local.
#
# Derived from
# https://github.com/tianon/dockerfiles/blob/master/makemkv/Dockerfile
# (Expat/MIT). Same recipe: scrape the current version, fetch oss + bin
# tarballs and the signed sha256 file, verify both, build oss, accept the
# bin EULA, install bin. No license is bundled — the runtime container
# acquires a working app_Key via update_key.sh, which the ripper runs
# before every rip (arm_ripper/makemkv_key.py).
set -euxo pipefail

# Optional internal mirror (MAKEMKV_MIRROR_URL) — a FALLBACK for
# makemkv.com, never a replacement: upstream is tried first for every
# artifact (version, signed sha file, tarballs) so a stale or dead mirror
# can never shadow a working upstream, and the mirror only has to answer
# during a makemkv.com outage or after upstream deleted the tarballs.
# Expected layout:
#   $MAKEMKV_MIRROR_URL/LATEST                      -> current version string
#   $MAKEMKV_MIRROR_URL/<ver>/makemkv-sha-<ver>.txt -> original signed sha file
#   $MAKEMKV_MIRROR_URL/<ver>/makemkv-{oss,bin}-<ver>.tar.gz
# MAKEMKV_MIRROR_PASSWORD (optional) is sent as an X-SHARE-PASSWORD header
# (Filebrowser password-protected shares) — to the mirror only, never to
# makemkv.com. The GPG + sha256 verification below is identical for both
# sources, so the mirror needs zero trust.
#
# Local directory (MAKEMKV_LOCAL_DIR, default /makemkv-local) — the LAST
# fallback, after the mirror, for when every remote source is gone. The
# Dockerfile bind-mounts the `makemkv-local` build context there, empty
# unless the build passes one:
#   docker buildx build --build-context makemkv-local=/path/to/dir ...
# Same layout as the mirror; files may also sit flat in the directory
# (the names already carry the version). Same verification as well.
#
# xtrace is suspended around password handling so the secret never lands in
# build logs; it is passed to curl via --config for the same reason.
{ set +x; } 2>/dev/null
MAKEMKV_MIRROR_URL="${MAKEMKV_MIRROR_URL:-}"
# Password sources, in order: env var, BuildKit secret mount. -s skips an
# empty secret file (CI passes the secret unconditionally; absent repo
# secret arrives as empty).
if [[ -z "${MAKEMKV_MIRROR_PASSWORD:-}" && -s /run/secrets/makemkv_mirror_password ]]; then
    MAKEMKV_MIRROR_PASSWORD="$(cat /run/secrets/makemkv_mirror_password)"
fi
MIRROR_CURL_CFG=""
if [[ -n "${MAKEMKV_MIRROR_PASSWORD:-}" ]]; then
    umask_prev="$(umask)"; umask 077
    MIRROR_CURL_CFG="$(mktemp)"
    printf 'header "X-SHARE-PASSWORD: %s"\n' "$MAKEMKV_MIRROR_PASSWORD" > "$MIRROR_CURL_CFG"
    umask "$umask_prev"
fi
set -x

UPSTREAM_BASE="https://www.makemkv.com/download"
MAKEMKV_LOCAL_DIR="${MAKEMKV_LOCAL_DIR:-/makemkv-local}"

fetch() { # fetch <url> [curl-args...] — the mirror auth header goes to the mirror only
    local url="$1"; shift
    if [[ -n "$MIRROR_CURL_CFG" && -n "$MAKEMKV_MIRROR_URL" && "$url" == "$MAKEMKV_MIRROR_URL"* ]]; then
        curl -fsSL --config "$MIRROR_CURL_CFG" "$@" "$url"
    else
        curl -fsSL "$@" "$url"
    fi
}

# fetch_any <file> <name> [sha256] — fetch artifact <name> into <file> from
# upstream ($UPSTREAM_BASE/<name>; makemkv.com keeps older releases under
# $UPSTREAM_BASE/old/), then the mirror ($MIRROR/<ver>/<name>), then the local
# directory ($MAKEMKV_LOCAL_DIR/<ver>/<name> or $MAKEMKV_LOCAL_DIR/<name>).
# A source only counts once its file checks out: against <sha256> when given,
# otherwise it must name this version's oss tarball (the signed sha file).
# makemkv.com answers a request for a release it no longer hosts by
# redirecting to the current one, so a 200 alone proves nothing. Fails only
# when no source has a good copy. Needs MAKEMKV_VERSION.
fetch_any() {
    local out="$1" name="$2" sha="${3:-}" src
    for src in "$UPSTREAM_BASE/$name" "$UPSTREAM_BASE/old/$name" \
        ${MAKEMKV_MIRROR_URL:+"$MAKEMKV_MIRROR_URL/$MAKEMKV_VERSION/$name"} \
        "$MAKEMKV_LOCAL_DIR/$MAKEMKV_VERSION/$name" "$MAKEMKV_LOCAL_DIR/$name"; do
        rm -f "$out"
        if [[ "$src" == /* ]]; then
            [[ -s "$src" ]] && cp "$src" "$out"
        else
            fetch "$src" -o "$out" || rm -f "$out"  # never keep a partial download
        fi
        if [[ ! -s "$out" ]]; then
            echo "WARNING: ${src} unavailable" >&2
        elif [[ -n "$sha" ]] && ! echo "$sha  $out" | sha256sum -c --quiet - >/dev/null 2>&1; then
            echo "WARNING: ${src} does not match the signed sha256" >&2
        elif [[ -z "$sha" ]] && ! grep -q "makemkv-oss-${MAKEMKV_VERSION}\.tar\.gz" "$out"; then
            echo "WARNING: ${src} is not the ${MAKEMKV_VERSION} sha file" >&2
        else
            echo "fetched ${name} from ${src}"
            return 0
        fi
    done
    rm -f "$out"
    return 1
}

# Version: an explicit MAKEMKV_VERSION (build arg) wins, so an image can pin a
# known-good release when the current one misbehaves (2.0.0 segfaults opening
# DVDFab UDF 2.50 Blu-ray images); otherwise upstream's download page, and the
# mirror's LATEST only when upstream cannot be scraped, and the local
# directory's LATEST only when the mirror cannot answer either.
if [[ -n "${MAKEMKV_VERSION:-}" ]]; then
    echo "Building MakeMKV ${MAKEMKV_VERSION} (pinned by MAKEMKV_VERSION)"
else
    MAKEMKV_VERSION="$(curl -fsSL "$UPSTREAM_BASE/" 2>/dev/null | grep -oP '[0-9]+\.[0-9]+\.[0-9]+' | head -n1 || true)"
fi
if [[ -z "$MAKEMKV_VERSION" && -n "$MAKEMKV_MIRROR_URL" ]]; then
    echo "WARNING: makemkv.com unreachable; resolving the version from the mirror" >&2
    MAKEMKV_VERSION="$(fetch "$MAKEMKV_MIRROR_URL/LATEST" | tr -d '[:space:]' || true)"
fi
if [[ -z "$MAKEMKV_VERSION" && -s "$MAKEMKV_LOCAL_DIR/LATEST" ]]; then
    echo "WARNING: no remote source answered; resolving the version from ${MAKEMKV_LOCAL_DIR}" >&2
    MAKEMKV_VERSION="$(tr -d '[:space:]' < "$MAKEMKV_LOCAL_DIR/LATEST")"
fi
if [[ -z "$MAKEMKV_VERSION" ]]; then
    echo "FATAL: cannot resolve the MakeMKV version from makemkv.com, the mirror or ${MAKEMKV_LOCAL_DIR}" >&2
    exit 1
fi
echo "Building MakeMKV ${MAKEMKV_VERSION}"

work="$(mktemp -d)"
cd "$work"

fetch_any sha256sums.txt.sig "makemkv-sha-${MAKEMKV_VERSION}.txt"

GNUPGHOME="$(mktemp -d)" && export GNUPGHOME
# Fetch the MakeMKV signing key (DSA 2ECF23305F1FC0B32001673394E3083A18042697,
# owned by GuinpinSoft). `keys.openpgp.org` strips user IDs by policy which
# makes the key unusable for signature verification, so it's the LAST
# fallback after the keyservers that preserve UIDs. Each attempt retries
# 3× with 5s sleep to ride out transient DNS / connection blips.
KEY_FPR="2ECF23305F1FC0B32001673394E3083A18042697"
got_key=0
for ks in keyserver.ubuntu.com pgp.mit.edu; do
    for attempt in 1 2 3; do
        if gpg --batch --keyserver "hkps://$ks" --recv-keys "$KEY_FPR"; then
            # Confirm the key has at least one user ID — keys.openpgp.org's
            # UID-stripping behaviour would silently break verification below.
            if gpg --batch --list-keys "$KEY_FPR" | grep -q "^uid"; then
                got_key=1
                break 2
            fi
            echo "keyserver $ks returned key without UIDs; trying next"
            break
        fi
        echo "keyserver $ks attempt $attempt failed"
        sleep 5
    done
done
[[ $got_key -eq 1 ]] || { echo "all keyservers failed"; exit 1; }
gpg --batch --decrypt --output sha256sums.txt sha256sums.txt.sig
gpgconf --kill all
rm -rf "$GNUPGHOME" sha256sums.txt.sig

PREFIX="/usr/local"
for ball in makemkv-oss makemkv-bin; do
    expected="$(grep "  ${ball}-${MAKEMKV_VERSION}.tar.gz\$" sha256sums.txt | cut -d' ' -f1)"
    test -n "$expected"
    fetch_any "${ball}-${MAKEMKV_VERSION}.tar.gz" "${ball}-${MAKEMKV_VERSION}.tar.gz" "$expected"
    echo "$expected  ${ball}-${MAKEMKV_VERSION}.tar.gz" | sha256sum -c -

    mkdir -p "$ball"
    tar -xf "${ball}-${MAKEMKV_VERSION}.tar.gz" -C "$ball" --strip-components=1
    rm "${ball}-${MAKEMKV_VERSION}.tar.gz"

    pushd "$ball" >/dev/null
    if [[ -f configure ]]; then
        ./configure --prefix="$PREFIX"
    else
        mkdir -p tmp
        touch tmp/eula_accepted
    fi
    make -j "$(nproc)" PREFIX="$PREFIX"
    make install PREFIX="$PREFIX"
    popd >/dev/null
done

cd /
rm -rf "$work"
if [[ -n "$MIRROR_CURL_CFG" ]]; then rm -f "$MIRROR_CURL_CFG"; fi
ldconfig
