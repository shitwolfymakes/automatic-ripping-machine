#!/usr/bin/env bash
# Refresh the MakeMKV app_Key in ~/.MakeMKV/settings.conf.
#
# - If MAKEMKV_KEY is set in the environment (or passed as $1), use it.
#   Any value MakeMKV accepts — a purchased perma-key, a monthly beta
#   pasted in by the operator, or a beta key already scraped externally.
# - Otherwise scrape the current month's free beta key from the public
#   MakeMKV forum thread.
#
# Idempotent. Safe to invoke on every container start. Failures are
# non-fatal — the entrypoint masks the exit code so a transient scrape
# failure cannot block boot.
set -euo pipefail

makemkv_serial_url="https://forum.makemkv.com/forum/viewtopic.php?f=5&t=1053"
SUPPLIED_KEY="${MAKEMKV_KEY:-${1:-}}"

# Optional internal mirror: when MAKEMKV_MIRROR_URL is set,
# $MAKEMKV_MIRROR_URL/beta-key.txt is the FALLBACK after the forum scrape —
# upstream first, so a stale key on the mirror never shadows a fresh one.
# MAKEMKV_MIRROR_PASSWORD (optional) is sent as an X-SHARE-PASSWORD header
# (Filebrowser password-protected shares).
mirror_key() {
    local args=(-fsSL)
    if [[ -n "${MAKEMKV_MIRROR_PASSWORD:-}" ]]; then
        args+=(-H "X-SHARE-PASSWORD: ${MAKEMKV_MIRROR_PASSWORD}")
    fi
    curl "${args[@]}" "${MAKEMKV_MIRROR_URL}/beta-key.txt" | grep -oP 'T-[\w\d@]{66}' | head -n1
}

if [[ -n "$SUPPLIED_KEY" ]]; then
    echo "update_key: using MAKEMKV_KEY from env"
    KEY="$SUPPLIED_KEY"
else
    echo "update_key: scraping monthly beta key from forum"
    KEY="$(curl -fsSL "$makemkv_serial_url" | grep -oP 'T-[\w\d@]{66}' | head -n1 || true)"
    if [[ -z "$KEY" && -n "${MAKEMKV_MIRROR_URL:-}" ]]; then
        echo "update_key: forum scrape failed; falling back to the mirror" >&2
        KEY="$(mirror_key || true)"
    fi
    if [[ -z "$KEY" ]]; then
        echo "update_key: no beta key found in scrape; leaving settings.conf untouched" >&2
        exit 0
    fi
fi

MAKEMKV_DIR="${HOME:-/home/arm}/.MakeMKV"
mkdir -p "$MAKEMKV_DIR"
SETTINGS_FILE="$MAKEMKV_DIR/settings.conf"

# A scraped beta key only replaces a beta (T-) key: a registered key put into
# settings.conf by hand or with `makemkvcon reg` persists in the shared volume
# and stays. A key from MAKEMKV_KEY replaces any stored form.
if [[ -z "$SUPPLIED_KEY" && -f "$SETTINGS_FILE" ]]; then
    rc=0
    grep -q '^app_Key[[:space:]]*=[[:space:]]*"[^T]' "$SETTINGS_FILE" || rc=$?
    if [[ $rc -eq 0 ]]; then
        echo "update_key: settings.conf holds a registered key; leaving it untouched"
        exit 0
    elif [[ $rc -gt 1 ]]; then
        echo "update_key: cannot read $SETTINGS_FILE; leaving it untouched" >&2
        exit 1
    fi
fi

# One atomic rewrite (tmp in the same dir + mv) so several rippers sharing the
# persisted ~/.MakeMKV volume never see a half-written file. grep -v exits 1
# when nothing is left to keep (new or empty file), which is fine; a read
# error (exit 2) aborts so the other settings are never dropped.
tmp="$(mktemp "$SETTINGS_FILE.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
if [[ -f "$SETTINGS_FILE" ]]; then
    rc=0
    grep -v '^app_Key' "$SETTINGS_FILE" > "$tmp" || rc=$?
    if [[ $rc -gt 1 ]]; then
        echo "update_key: cannot read $SETTINGS_FILE; leaving it untouched" >&2
        exit 1
    fi
fi
echo "app_Key = \"$KEY\"" >> "$tmp"
mv "$tmp" "$SETTINGS_FILE"

echo "update_key: settings.conf written at $SETTINGS_FILE"
