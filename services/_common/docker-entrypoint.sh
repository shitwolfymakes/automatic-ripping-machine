#!/usr/bin/env bash
set -euo pipefail

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"

# WRITE_TEST answers "can the drop-uid write $d?". Production drops to `arm` via
# gosu so the result reflects NFSv4-ACL enforcement server-side (a root test
# lies under root_squash). `test -w` is a faccessat — read-only, no atime bump,
# no NFS write side-effect. Array form so it word-splits cleanly (SC2086-safe).
# The guard test pre-declares WRITE_TEST=(test -w) before sourcing this file;
# the `declare -p` check means "default it only if the caller hasn't set it".
if ! declare -p WRITE_TEST >/dev/null 2>&1; then
    WRITE_TEST=(gosu arm test -w)
fi

# MOUNT_TEST answers "is $d an actual mounted volume?" (vs an incidental
# root-owned dir baked into the base image, e.g. the ripper's /media, which
# this service never mounts and must not be gated). Array + declare-p seam so
# the guard test can substitute a stub; production uses `mountpoint -q`.
if ! declare -p MOUNT_TEST >/dev/null 2>&1; then
    MOUNT_TEST=(mountpoint -q)
fi

# RO_TEST answers "is $d mounted read-only?" (e.g. the transcode dispatcher
# mounts /staging ro on purpose — transcoders only read staged rips). `test -w` on an ro
# mount is always false, so gating write-ability there would crash-loop every
# transcoder. Reads /proc/self/mounts directly (no findmnt dependency — slim
# images may not ship util-linux's findmnt). Array + declare-p seam so the
# guard test can substitute a stub, same pattern as MOUNT_TEST/WRITE_TEST.
if ! declare -p RO_TEST >/dev/null 2>&1; then
    RO_TEST=(mount_is_readonly)
fi

mount_is_readonly() {  # <dir> -> rc 0 iff the mountpoint at <dir> is ro
    local d="$1"
    awk -v d="$d" '$2 == d && $4 ~ /(^|,)ro(,|$)/ { found=1 } END { exit !found }' /proc/self/mounts
}

# READ_TEST is WRITE_TEST's counterpart for the read-only-mount path: "can the
# drop-uid read $d?" Same gosu-drop rationale as WRITE_TEST (see above). The
# guard test pre-declares READ_TEST=(test -r) before sourcing this file.
if ! declare -p READ_TEST >/dev/null 2>&1; then
    READ_TEST=(gosu arm test -r)
fi

# Bounded retry so a TRANSIENT mount-not-ready (NFS server slow, net settling)
# does not trip the hard exit — which, under `restart: unless-stopped`, would
# become a crash-loop. A PERSISTENT misconfig still fails fast (~ATTEMPTS*DELAY).
WRITE_CHECK_ATTEMPTS="${WRITE_CHECK_ATTEMPTS:-5}"
WRITE_CHECK_DELAY="${WRITE_CHECK_DELAY:-2}"

# v3 invariant (docs/developers/architecture/06-deployment.md): never chown a user-mounted volume.
# Ownership + setgid are host-prep (`armctl install` / `setup-dev.sh`: `chmod 2775`). Here we only
# VERIFY the drop-uid can write each mounted data dir and fail fast with a clear
# diagnostic if not — instead of silently corrupting ownership (which bricks
# NFSv4-ACL exports for every uid) or dying later with an opaque [Errno 13].
require_writable() {
    local d="$1"
    # Only gate dirs that are actually mounted volumes for THIS service. A bare
    # `-d` test is not enough: some base images ship an incidental root-owned
    # /media (or similar) that this service never mounts — gating it would fail
    # fast on a dir the service doesn't use. A mounted data volume is always a
    # mountpoint; an incidental image dir is not.
    [[ -d "$d" ]] || return 0                    # absent -> not mounted here -> skip
    "${MOUNT_TEST[@]}" "$d" || return 0          # present but not a mount -> incidental image dir -> skip

    # A read-only mount (e.g. /staging in a transcoder) can never satisfy a write
    # test by design — gate readability instead, since that is the equivalent
    # ownership/uid check for a mount the service only ever reads.
    if "${RO_TEST[@]}" "$d"; then
        local attempt=1
        while (( attempt <= WRITE_CHECK_ATTEMPTS )); do
            if "${READ_TEST[@]}" "$d"; then
                return 0
            fi
            if (( attempt < WRITE_CHECK_ATTEMPTS )); then
                echo "waiting for ${d} to become readable by arm (attempt ${attempt}/${WRITE_CHECK_ATTEMPTS})..." >&2
                sleep "${WRITE_CHECK_DELAY}"
            fi
            (( attempt++ ))
        done
        local ro_owner
        ro_owner="$(stat -c '%u:%g' "$d" 2>/dev/null || echo '?:?')"
        echo "FATAL: ${d} is not readable by arm (read-only mount) (PUID:PGID=${PUID}:${PGID}); dir owner is ${ro_owner}." >&2
        echo "       ARM does not chown user-mounted volumes (docs/developers/architecture/06-deployment.md)." >&2
        echo "       Fix host ownership so it matches PUID:PGID — e.g. a NAS export owned by a" >&2
        echo "       different uid, or a PUID that doesn't match the mount owner." >&2
        return 1
    fi

    local attempt=1
    while (( attempt <= WRITE_CHECK_ATTEMPTS )); do
        if "${WRITE_TEST[@]}" "$d"; then
            return 0
        fi
        if (( attempt < WRITE_CHECK_ATTEMPTS )); then
            echo "waiting for ${d} to become writable by arm (attempt ${attempt}/${WRITE_CHECK_ATTEMPTS})..." >&2
            sleep "${WRITE_CHECK_DELAY}"
        fi
        (( attempt++ ))
    done
    local owner
    owner="$(stat -c '%u:%g' "$d" 2>/dev/null || echo '?:?')"
    echo "FATAL: ${d} is not writable by arm (PUID:PGID=${PUID}:${PGID}); dir owner is ${owner}." >&2
    echo "       ARM does not chown user-mounted volumes (docs/developers/architecture/06-deployment.md)." >&2
    echo "       Fix host ownership so it matches PUID:PGID — e.g. a NAS export owned by a" >&2
    echo "       different uid, or a PUID that doesn't match the mount owner." >&2
    return 1
}

# ---------------------------------------------------------------- functions

# Grant the arm user access to /dev/dri render nodes BEFORE the gosu drop —
# gosu resets supplementary groups, so a docker --group-add would not survive;
# membership must be written to /etc/group here.
#
# Resolution order:
#   1. Explicit RENDER_GID env (dispatcher override / legacy configs) — wins.
#   2. Self-derive: stat every mounted renderD* node. Device nodes keep their
#      HOST gid inside the container, so this is correct on whichever host the
#      container actually runs (local or remote offload) with zero config.
# No nodes and no RENDER_GID → silent no-op (backend/ripper/ui/CPU/NVENC).
# ARM_RENDER_NODE_DIR is a test seam; production always uses /dev/dri.
setup_render_access() {
    local dri_dir="${ARM_RENDER_NODE_DIR:-/dev/dri}"
    if [[ -n "${RENDER_GID:-}" ]]; then
        if [[ "${RENDER_GID}" == "0" ]]; then
            echo "render access: refusing explicit RENDER_GID=0 — never adding arm to gid 0" >&2
            return 0
        fi
        _join_render_gid "${RENDER_GID}" "render-host"
        echo "render access: RENDER_GID=${RENDER_GID} (explicit)"
        return 0
    fi
    local node gid g seen failed=0 found=0
    local gids=()
    for node in "${dri_dir}"/renderD*; do
        [[ -e "$node" ]] || continue
        found=1
        if ! gid="$(stat -c '%g' "$node" 2>/dev/null)"; then
            echo "render access: FAILED — cannot stat ${node}" >&2
            failed=1
            continue
        fi
        if [[ "$gid" == "0" ]]; then
            echo "render access: skipping ${node} (group root) — refusing to add arm to gid 0" >&2
            continue
        fi
        seen=0
        for g in "${gids[@]}"; do [[ "$g" == "$gid" ]] && seen=1; done
        [[ "$seen" == "1" ]] && continue
        gids+=("$gid")
        _join_render_gid "$gid" "render-host-${gid}"
    done
    if [[ "${#gids[@]}" -gt 0 ]]; then
        echo "render access: derived gid(s) ${gids[*]} from ${dri_dir}/renderD*"
    elif [[ "${ARM_GPU_DEVICE:-}" == /dev/dri/* ]]; then
        # The dispatcher assigned a render-node GPU but no usable gid was
        # derived — HandBrake will fail encoder init; make the cause greppable.
        # (Per-node stat failures already printed their own FAILED line.)
        if [[ "$found" == "0" ]]; then
            echo "render access: FAILED — ARM_GPU_DEVICE=${ARM_GPU_DEVICE} set but no ${dri_dir}/renderD* visible" >&2
        elif [[ "$failed" == "0" ]]; then
            echo "render access: FAILED — ARM_GPU_DEVICE=${ARM_GPU_DEVICE} set but no usable render gid (node group is root)" >&2
        fi
    fi
    return 0
}

# _join_render_gid <gid> <fallback_name>: adopt an existing group by gid, else
# create <fallback_name> with that gid; then append arm. Mirrors the
# CDROM_GID / docker.sock adopt-by-gid handling below.
_join_render_gid() {
    local gid="$1" fallback_name="$2" group
    group="$(getent group "${gid}" | cut -d: -f1 || true)"
    if [[ -z "${group}" ]]; then
        groupadd --gid "${gid}" "${fallback_name}"
        group="${fallback_name}"
    fi
    usermod --append --groups "${group}" arm
}

# ---------------------------------------------------------------- optical nodes
# The ripper is NOT given its drive via a compose/docker `devices:` bind. Docker
# resolves those at container-create time, so an absent drive fails creation
# before the restart policy can engage, and a drive replugged later never
# appears inside a running container (moby#46608, moby#19763). Instead the
# container's device cgroup is granted the optical majors (b 11 = sr*, c 21 =
# sg*) and the nodes are created here.
#
# This works for hotplug because the kernel binds names to numbers statically:
# sr<N> is always block 11:<N> and sg<N> is always char 21:<N>. A node for a
# minor with no hardware behind it is harmless — open() gets ENXIO — and the
# same node starts working the moment a drive is enumerated onto that minor.
# So a fixed range created up front covers drives that come and go, and drives
# that come back under a different number, with no runtime mknod and no extra
# privilege: CAP_MKNOD is in Docker's default set and the cgroup rule's `m`
# bit permits it for exactly these majors.
#
# Both sr and sg are required: MakeMKV enumerates drives from real device
# nodes in the container's own /dev (symlinks and sg-only were both verified
# to fail) and pairs each sr with its sg itself.
#
# Existing nodes are skipped. Defined above the SOURCE_ONLY seam so
# test-entrypoint-optical.sh can exercise it unprivileged.
precreate_optical_nodes() {  # <dev_dir> <sr_max> <sg_max> <group>
    local dev_dir="$1" sr_max="$2" sg_max="$3" group="$4"
    local n created=0
    for n in $(seq 0 "${sr_max}"); do
        [[ -e "${dev_dir}/sr${n}" ]] && continue
        mknod -m 0660 "${dev_dir}/sr${n}" b 11 "${n}"
        chgrp "${group}" "${dev_dir}/sr${n}"
        created=$((created + 1))
    done
    for n in $(seq 0 "${sg_max}"); do
        [[ -e "${dev_dir}/sg${n}" ]] && continue
        mknod -m 0660 "${dev_dir}/sg${n}" c 21 "${n}"
        chgrp "${group}" "${dev_dir}/sg${n}"
        created=$((created + 1))
    done
    echo "optical nodes: created ${created} (sr0..sr${sr_max}, sg0..sg${sg_max}) in ${dev_dir}"
}

# The service's TLS key (TLS_KEY_PATH; the backend's) is a file bind mount the
# installer wrote 0440 with the installing user's group. With PUID/PGID set to
# another user, as the docs suggest for matching a media server, the dropped
# arm user cannot read it and the service crash-loops. Root can, so hand arm a
# private copy before the drop, as the db container does for postgres. A key
# arm can already read is used as mounted. The copy is owned by PUID:PGID as
# numbers, which are arm's uid and primary gid after the remap below whatever
# the group is called (a PGID the image already has, e.g. 100 `users`, leaves
# no group named `arm`). install's own error is left on stderr so a failed copy
# says why. Defined above the SOURCE_ONLY seam so test-entrypoint-tls.sh can
# exercise it unprivileged.
TLS_KEY_COPY_DIR="${TLS_KEY_COPY_DIR:-/run/arm-tls}"
private_tls_key() {
    local key="${TLS_KEY_PATH:-}"
    [[ -n "${key}" && -f "${key}" ]] || return 0
    "${READ_TEST[@]}" "${key}" && return 0
    local copy="${TLS_KEY_COPY_DIR}/tls.key"
    if install -d -o "${PUID}" -g "${PGID}" -m 0700 "${TLS_KEY_COPY_DIR}" \
        && install -o "${PUID}" -g "${PGID}" -m 0400 "${key}" "${copy}"; then
        echo "TLS key ${key} is not readable by PUID:PGID=${PUID}:${PGID} (its group is the installer's); using a private copy" >&2
        TLS_KEY_PATH="${copy}"
        export TLS_KEY_PATH
    else
        echo "WARN: TLS key ${key} is not readable by PUID:PGID=${PUID}:${PGID} and could not be copied to ${TLS_KEY_COPY_DIR}" >&2
    fi
}

# Ripper-only: the persisted ~/.MakeMKV volume (armv3_arm-makemkv) outlives the
# container, so after a PUID/PGID change its files still belong to the old UID.
# Recursive chown (a few small files) at every start fixes that; the home dir
# itself is chowned non-recursively. Defined above the SOURCE_ONLY seam so
# test-entrypoint-makemkv.sh can exercise it unprivileged.
prepare_makemkv_dir() {  # <makemkv_dir>
    local dir="$1"
    mkdir -p "${dir}"
    if ! chown arm:arm "$(dirname "${dir}")" || ! chown -R arm:arm "${dir}"; then
        echo "WARN: could not give the arm user ownership of ${dir}; MakeMKV key and SDF refreshes may fail" >&2
    fi
}

# Ripper-only: copy the SDF baked into the image (the seed dir) into the
# volume. Docker seeds a named volume from the image only when it is first
# created, so a later image's newer baseline would never arrive on its own.
# Seed when the volume has no sentinel, or the seed's sentinel is newer
# (update_sdf.sh touches the volume's on every refresh, so a refreshed
# volume wins). The sentinel's mtime is copied so the comparison stays stable.
# Both files are written to a fresh temp file in the volume and renamed into
# place (like update_sdf.sh): another ripper reading sdf.bin keeps the old
# file, and a symlink the arm user planted in the volume is replaced, never
# written through as root. This runs as root before prepare_makemkv_dir, so
# on a volume root cannot write (NFS root_squash) it warns and leaves the
# volume as it is instead of aborting the entrypoint; MakeMKV then fetches
# the SDF itself.
seed_makemkv_sdf() {  # <seed_dir> <makemkv_dir>
    local seed="$1" dir="$2" tmp=""
    [[ -s "${seed}/sdf.bin" && -e "${seed}/.sdf_refreshed" ]] || return 0
    if [[ -e "${dir}/.sdf_refreshed" && ! "${seed}/.sdf_refreshed" -nt "${dir}/.sdf_refreshed" ]]; then
        return 0
    fi
    if tmp="$(mktemp "${dir}/sdf.bin.XXXXXX")" \
        && cp "${seed}/sdf.bin" "${tmp}" \
        && chmod 0644 "${tmp}" \
        && mv -fT "${tmp}" "${dir}/sdf.bin" \
        && tmp="$(mktemp "${dir}/.sdf_refreshed.XXXXXX")" \
        && chmod 0644 "${tmp}" \
        && touch -h -r "${seed}/.sdf_refreshed" "${tmp}" \
        && mv -fT "${tmp}" "${dir}/.sdf_refreshed"; then
        return 0
    fi
    if [[ -n "${tmp}" ]]; then
        rm -f "${tmp}" 2>/dev/null || true
    fi
    echo "WARN: could not seed the baked MakeMKV SDF into ${dir}; MakeMKV will download one when it first needs it" >&2
}

# Test seam: lets services/_common/test-entrypoint-render.sh source the
# functions above without executing the entrypoint (mirrors install.sh's
# ARM_INSTALL_SOURCE_ONLY). The sourced-ness check makes a leaked env var
# harmless when the entrypoint is EXECUTED (top-level `return` would abort).
[[ -n "${ARM_ENTRYPOINT_SOURCE_ONLY:-}" && "${BASH_SOURCE[0]}" != "$0" ]] && return 0

if [[ -f /etc/ssl/arm/arm-ca.crt ]]; then
    cp /etc/ssl/arm/arm-ca.crt /usr/local/share/ca-certificates/arm-ca.crt
    update-ca-certificates >/dev/null
fi

# Give the arm user primary gid PGID. If that gid ALREADY exists in the image
# (gid 100 `users` — a common primary gid on SUSE/Synology hosts — or any
# Debian system gid), adopt the existing group instead: groupadd/groupmod
# refuse a duplicate gid and the service would crash-loop. useradd/usermod
# below take the numeric gid directly, whatever group name owns it. Mirrors
# the CDROM_GID/RENDER_GID adopt-by-gid handling further down.
if ! getent group "${PGID}" >/dev/null; then
    if getent group arm >/dev/null; then
        groupmod --gid "${PGID}" arm
    else
        groupadd --gid "${PGID}" arm
    fi
fi

if ! id -u arm >/dev/null 2>&1; then
    useradd --no-create-home --uid "${PUID}" --gid "${PGID}" --shell /usr/sbin/nologin arm
else
    usermod --uid "${PUID}" --gid "${PGID}" arm
fi

if [[ -n "${CDROM_GID:-}" ]]; then
    cdrom_group="$(getent group "${CDROM_GID}" | cut -d: -f1 || true)"
    if [[ -z "${cdrom_group}" ]]; then
        groupadd --gid "${CDROM_GID}" cdrom-host
        cdrom_group="cdrom-host"
    fi
    usermod --append --groups "${cdrom_group}" arm
fi

# Ripper-only path: pre-create the optical device nodes (see
# precreate_optical_nodes above). Gated on ARM_DRIVE_ID so the shared
# entrypoint does nothing for backend/ui/transcode containers. Group-owned
# like the host's nodes (root:cdrom 0660) so the gosu-dropped arm user can
# open them through the cdrom membership set up just above.
if [[ -n "${ARM_DRIVE_ID:-}" ]]; then
    precreate_optical_nodes /dev "${ARM_OPTICAL_SR_MAX:-7}" "${ARM_OPTICAL_SG_MAX:-15}" "${cdrom_group:-root}"
fi

# Transcode-only path: VAAPI/QSV render-node access (see setup_render_access
# above — explicit RENDER_GID wins, else derived from the mounted nodes).
setup_render_access

# Backend-only path: when /var/run/docker.sock is bind-mounted in so the
# transcode dispatcher can spawn arm-transcode-* containers, the socket's
# host GID varies per distro (989 on Debian 13, 998/999 on Ubuntu, ...).
# Stat the socket and add `arm` to the matching group so docker-py can
# connect without running the backend as root. No-op for ripper/ui/
# transcode (they don't mount the socket).
if [[ -S /var/run/docker.sock ]]; then
    sock_gid="$(stat -c '%g' /var/run/docker.sock)"
    if [[ -n "${sock_gid}" && "${sock_gid}" != "0" ]]; then
        # `getent group <gid>` exits 2 when the GID isn't already a known
        # group inside the image — under `set -euo pipefail` that kills the
        # script. Tolerate the miss and let the next branch create the group.
        sock_group="$(getent group "${sock_gid}" | cut -d: -f1 || true)"
        if [[ -z "${sock_group}" ]]; then
            groupadd --gid "${sock_gid}" docker-host
            sock_group="docker-host"
        fi
        usermod --append --groups "${sock_group}" arm
    fi
fi

for d in /logs /raw /media /staging /data; do
    require_writable "$d" || exit 1
done

# Ripper-only: seed the baked SDF into the persisted ~/.MakeMKV volume and
# make the arm user own it, so the per-rip key refresh (arm_ripper/makemkv_key.py)
# can write settings.conf after a PUID/PGID remap. The key itself is not
# scraped at boot; the JobController runs update_key.sh before every rip.
# Gated on the ripper image's update_key.sh + makemkvcon so backend /
# transcode no-op past it. Seed first, chown last, so seeded files are arm's.
if [[ -x /usr/local/bin/update_key.sh ]] && command -v makemkvcon >/dev/null 2>&1; then
    mkdir -p /home/arm/.MakeMKV
    seed_makemkv_sdf /usr/local/share/arm/makemkv-seed /home/arm/.MakeMKV
    prepare_makemkv_dir /home/arm/.MakeMKV
fi

private_tls_key

umask 002
# gosu switches UID but preserves the inherited environment — including
# HOME=/root from the root-owned parent. Processes running as `arm` must see
# HOME=/home/arm so `~` resolves to the arm user's dotfiles: paramiko (via the
# transcode dispatcher's docker-py ssh:// client) reads ~/.ssh/known_hosts, and
# with HOME=/root it looks in the nonexistent /root/.ssh and the remote
# transcode host key is "not found in known_hosts" → dispatcher disabled.
export HOME=/home/arm
exec /usr/bin/tini -- gosu arm "$@"
