#!/usr/bin/env bash
# deploy/lib/selinux.sh: SELinux labels for the stack's bind mounts.
# Shared by devtools/setup-dev.sh and deploy/armctl.sh. Sourced, never executed.
# Needs deploy/lib/common.sh loaded first.
#
# Callers set, before calling anything here:
#   ARM_DIR           the ARM data folder (dev: <repo>/arm, production: ~/arm)
#   ENV_FILE          path of the stack's .env (ARM_SELINUX_LABELS is read there)
#   plus what common.sh's `compose` needs.
#
# On a host whose Docker daemon labels containers (Fedora, RHEL and their
# rebuilds), a container may only open a bind-mounted host path whose SELinux
# type is container_file_t. A matching owner is not enough: the entrypoint's
# write check then fails with "dir owner is 1000:1000" on a folder owned
# 1000:1000, and a world-readable certificate fails with [Errno 13]. A container
# that mounts the Docker socket cannot reach it under a label at all.
#
# write_selinux_overlay reads the resolved compose config and writes an overlay
# that, per bind mount:
#   - a socket (the Docker socket): runs that service with `label=disable`. A
#     container that drives the Docker socket can start a privileged container
#     anyway, so a label would not confine it.
#   - a file or folder inside ARM_DIR: adds `selinux: z` (the long form of
#     `:z`), so Docker gives it the shared container label when it creates the
#     container. Everything in ARM_DIR is ARM's own. A mount Compose cannot
#     label (below) gets the hint instead, like a folder outside.
#   - anything else (a NAS share, a media library, an ISO folder elsewhere):
#     left alone, like ownership (06-deployment.md: ARM never changes a user's
#     folders). Relabelling would replace a label something else may rely on,
#     such as a Samba share's. When its label would block the containers, the
#     run prints the command that fixes it.
#   - a device or runtime path (/dev/disk, anything on devtmpfs, proc or
#     sysfs): skipped. udev manages those labels, and relabelling them would
#     do harm.
# Compose merges an overlay's mounts into the template's by target path, so the
# overlay restates each mount's source, mode and create_host_path and adds the
# label. With nothing to label it is `services: {}`.
#
# Compose passes `selinux: z` on only for a mount it hands Docker the old way,
# as a -v string. A mount that turns create_host_path off, or sets propagation
# or recursive, goes through Docker's Mount API, which has no relabel option:
# the label would be dropped without a word (bindRequiresMountAPI and
# toBindString in compose's pkg/compose/create.go, Compose 2.40 and 5.8). Such
# a mount is left out of the overlay.
#
# `:z` also works for the backend, which runs with label=disable: Docker then
# gives the container the shared container mount label, so the backend's own
# mounts of raw/, media/ and logs/ are what labels the folders the rippers and
# transcoders it spawns use. Their files keep the shared label (plain s0), so
# one container can read what another wrote.
#
# Flow: selinux_bind_mounts (parse) -> selinux_plan (decide, one line per
# mount) -> selinux_report (hints and summary, stderr) and selinux_emit_overlay
# (YAML, stdout). selinux_apply is the entry point both callers share.
#
# Because the overlay restates each source, it holds them as they were when it
# was written. Between runs, a change to .env, an override or the compose files
# leaves it behind (selinux_overlay_drift). setup-dev.sh down and armctl compose
# leave out the entries that no longer match; a plain `docker compose` in dev
# cannot, which .env.example states.
#
# ARM_SELINUX_LABELS in .env: auto (default; follow `docker info`), on, off.

SELINUX_OVERLAY_EMPTY='services: {}'

# selinux_empty_overlay <path>: write the overlay that changes nothing.
selinux_empty_overlay() { printf '%s\n' "${SELINUX_OVERLAY_EMPTY}" > "$1"; }

# ensure_selinux_overlay_file <path>: create an empty overlay if none exists,
# so a compose file list that names it stays valid.
ensure_selinux_overlay_file() {
    [[ -f "$1" ]] || selinux_empty_overlay "$1"
}

# selinux_clear_overlay <path>: empty an overlay an earlier run wrote. It is
# never removed, so a file list naming it stays valid, and a host that never
# needed one gets no file.
selinux_clear_overlay() {
    [[ ! -f "$1" ]] || selinux_empty_overlay "$1"
}

# Filesystems that keep no per-file SELinux label: Docker cannot relabel a path
# on them, and asking it to (`:z`) makes container creation fail.
selinux_unlabelled_fs() {
    case "$1" in
        nfs*|cifs|smb*|fuse*|msdos|vfat|exfat|v9fs|9p|ntfs*|autofs) return 0 ;;
    esac
    return 1
}

# selinux_never_label <real path> <fs type>: true for device and runtime trees.
# They are neither labelled nor reported: their labels belong to udev and the
# kernel, and the containers that mount them do not need container_file_t.
selinux_never_label() {
    case "$2" in
        devtmpfs|proc|sysfs|cgroup*|securityfs|debugfs|tracefs) return 0 ;;
    esac
    case "$1" in
        /dev|/dev/*|/proc|/proc/*|/sys|/sys/*|/run|/run/*) return 0 ;;
    esac
    return 1
}

# Probes, one function each so the tests can replace them.
selinux_fs_type()    { stat -f -c '%T' -- "$1" 2>/dev/null || true; }
# The SELinux type of a path (e.g. container_file_t), or nothing when the host
# keeps no labels.
selinux_label_type() {
    local ctx
    ctx="$(stat -c '%C' -- "$1" 2>/dev/null || true)"
    [[ "${ctx}" == *:*:*:* ]] || return 0
    cut -d: -f3 <<<"${ctx}"
}
selinux_is_socket()  { [[ -S "$1" ]]; }
selinux_bool_on()    { [[ "$(getsebool "$1" 2>/dev/null)" == *"--> on" ]]; }
# True when Docker labels the containers it starts. Podman's docker emulation
# is not detected; ARM_SELINUX_LABELS=on covers it.
docker_labels_containers() {
    local opts
    opts="$(docker info --format '{{json .SecurityOptions}}' 2>/dev/null)" || return 1
    [[ "${opts}" == *name=selinux* ]]
}

selinux_labels_mode() {
    local mode
    mode="$(env_file_value ARM_SELINUX_LABELS)"
    case "${mode}" in
        ""|auto) echo auto ;;
        on|off)  echo "${mode}" ;;
        *) arm_warn "ignoring ARM_SELINUX_LABELS='${mode}' (use auto, on or off)"; echo auto ;;
    esac
}

# True when this run should write a labelling overlay.
selinux_labels_needed() {
    case "$(selinux_labels_mode)" in
        on)  return 0 ;;
        off) return 1 ;;
    esac
    docker_labels_containers
}

# --- COMPOSE_FILE (setup-dev.sh) -------------------------------------------
# setup-dev puts the overlay on COMPOSE_FILE in .env, so manual `docker compose`
# commands get it too. armctl names its files with -f and does not use this.

# selinux_list_names <list> <separator> <name>: true when the list names <name>.
selinux_list_names() {
    [[ "$2$1$2" == *"$2$3$2"* ]]
}

# selinux_compose_separator: COMPOSE_PATH_SEPARATOR from .env, or compose's ':'.
selinux_compose_separator() {
    local sep
    sep="$(env_file_value COMPOSE_PATH_SEPARATOR)"
    printf '%s' "${sep:-:}"
}

# selinux_overlay_listed <name>: true when COMPOSE_FILE in .env names it.
selinux_overlay_listed() {
    selinux_list_names "$(env_file_value COMPOSE_FILE)" "$(selinux_compose_separator)" "$1"
}

# selinux_compose_files <COMPOSE_FILE> <separator> <overlay name> <override 0|1>:
# print the COMPOSE_FILE list setup-dev.sh keeps in .env while it names the
# overlay. Setting COMPOSE_FILE stops compose from loading
# docker-compose.override.yml by itself, so the list stands in for that: the
# override is added when the file exists (the last argument is 1) and dropped
# when it does not. The list starts from compose's default when empty, keeps
# every other entry in its order, and ends with the overlay, so its labels
# cover the mounts of every file before it.
selinux_compose_files() {
    local current="$1" sep="$2" overlay="$3" override="$4" f out="" listed=0
    local -a files=()
    IFS="${sep}" read -r -a files <<<"${current}"
    for f in "${files[@]}"; do
        [[ -n "${f}" && "${f}" != "${overlay}" ]] || continue
        if [[ "${f}" == docker-compose.override.yml ]]; then
            [[ "${override}" -eq 1 ]] || continue
            listed=1
        fi
        out+="${out:+${sep}}${f}"
    done
    [[ -n "${out}" ]] || out="docker-compose.yml"
    if [[ "${override}" -eq 1 && "${listed}" -eq 0 ]]; then
        out+="${sep}docker-compose.override.yml"
    fi
    printf '%s%s%s\n' "${out}" "${sep}" "${overlay}"
}

# selinux_warn_shell_compose_file <separator> <name>: a COMPOSE_FILE exported in
# the shell overrides the one in .env, so compose would not load the overlay.
selinux_warn_shell_compose_file() {
    [[ -n "${COMPOSE_FILE+x}" ]] || return 0
    selinux_list_names "${COMPOSE_FILE}" "$1" "$2" && return 0
    arm_warn "SELinux: COMPOSE_FILE is set in your shell (${COMPOSE_FILE}). It overrides .env, so docker compose will not load $2."
    arm_sub  "       Unset it, or add $2 to it."
}

# selinux_sync_compose_files add|keep <root dir> <overlay name>: bring
# COMPOSE_FILE in .env to the list selinux_compose_files gives. An override
# created or deleted after the overlay joined the list is picked up here, on
# the next run. `add` puts the overlay on the list; `keep` changes the list only
# if it already names the overlay.
selinux_sync_compose_files() {
    local mode="$1" root="$2" name="$3" sep files want override=0
    sep="$(selinux_compose_separator)"
    files="$(env_file_value COMPOSE_FILE)"
    if [[ "${mode}" == keep ]] && ! selinux_list_names "${files}" "${sep}" "${name}"; then
        return 0
    fi
    if [[ -f "${root}/docker-compose.override.yml" ]]; then override=1; fi
    want="$(selinux_compose_files "${files}" "${sep}" "${name}" "${override}")"
    selinux_warn_shell_compose_file "${sep}" "${name}"
    [[ "${want}" != "${files}" ]] || return 0
    env_set COMPOSE_FILE "${want}"
    arm_say "SELinux: COMPOSE_FILE in .env is now ${want}"
}

# selinux_dev_prepare <root dir> <overlay name>: run at the top of setup-dev,
# before any compose command (`down` included). Once .env names the overlay,
# the file must exist, and the list must follow docker-compose.override.yml.
selinux_dev_prepare() {
    selinux_overlay_listed "$2" || return 0
    ensure_selinux_overlay_file "$1/$2"
    selinux_sync_compose_files keep "$1" "$2"
}

# --- create_host_path, as each Compose version prints it --------------------
# Compose creates a missing host folder for a bind mount unless the mount turns
# create_host_path off. A mount with no `bind:` block creates it in every
# version. A `bind:` block that leaves the key out is where versions differ:
# Compose 2.40 prints `create_host_path: true` and leaves false out, so there
# it means false; Compose 5.8 prints `create_host_path: false` and leaves true
# out, so there it means true. SELINUX_CHP_UNSTATED holds what it means to the
# installed Compose (0 or 1); selinux_compose_style asks Compose once. The
# overlay always writes the key, which every version reads the same way.
SELINUX_CHP_UNSTATED="${SELINUX_CHP_UNSTATED:-}"

# selinux_compose_probe: how this Compose prints a short-form mount, which
# always creates its folder.
selinux_compose_probe() {
    printf 'services:\n  probe:\n    image: probe\n    volumes:\n      - /probe:/probe\n' \
        | docker compose --project-name arm-selinux-probe --project-directory / -f - config 2>/dev/null
}

# selinux_compose_style: set SELINUX_CHP_UNSTATED, once per shell. Callers run
# it before reading configs in subshells, which then inherit the answer. When
# Compose cannot run at all, nothing after it can either; it assumes Compose 5.
selinux_compose_style() {
    local out
    [[ -z "${SELINUX_CHP_UNSTATED}" ]] || return 0
    out="$(selinux_compose_probe)" || out=""
    if grep -q '^ *create_host_path: true$' <<<"${out}"; then
        SELINUX_CHP_UNSTATED=0
    else
        SELINUX_CHP_UNSTATED=1
    fi
}

# --- reading the compose config -------------------------------------------

# The bind mounts of a `docker compose config` document on stdin, one per line:
# service <TAB> target <TAB> read_only (0|1) <TAB> create_host_path (0|1, as
# Compose acts on it) <TAB> the options that send it through Docker's Mount API
# (propagation=<v>,recursive=<v>; - for none) <TAB> source. Compose prints every
# mount in the long form, keys at fixed indents. Values are read as YAML reads
# them: compose folds a long one at a space onto more-indented lines, which are
# joined back with one space each, and a quoted one is unquoted with every
# escape decoded in a single pass from the left.
#
# A bind mount whose source or target cannot be read, or holds what the plan
# (tab-separated lines) and the overlay cannot carry (a control character or a
# line break), is printed as: ! <TAB> service <TAB> what <TAB> why.
# awk runs with LC_ALL=C, so a path is bytes and passes through unchanged.
selinux_bind_mounts() {
    selinux_compose_style
    LC_ALL=C awk -v sq="'" -v chp_unstated="${SELINUX_CHP_UNSTATED}" '
        function ltrim(s) { sub(/^[ \t]+/, "", s); return s }
        function rtrim(s) { sub(/[ \t]+$/, "", s); return s }
        # The UTF-8 bytes of a code point.
        function utf8(cp) {
            if (cp < 128) return sprintf("%c", cp)
            if (cp < 2048) return sprintf("%c%c", 192 + int(cp / 64), 128 + cp % 64)
            if (cp < 65536) return sprintf("%c%c%c", 224 + int(cp / 4096), 128 + int(cp / 64) % 64, 128 + cp % 64)
            return sprintf("%c%c%c%c", 240 + int(cp / 262144), 128 + int(cp / 4096) % 64, 128 + int(cp / 64) % 64, 128 + cp % 64)
        }
        # The value of the n hex digits in s, or -1.
        function hexval(s, n,    i, d, v) {
            if (length(s) != n) return -1
            for (i = 1; i <= n; i++) {
                d = index("0123456789abcdef", tolower(substr(s, i, 1))) - 1
                if (d < 0) return -1
                v = v * 16 + d
            }
            return v
        }
        # True when s ends in an odd run of backslashes: its last one escapes
        # whatever follows it.
        function escapes_end(s,    n) {
            n = length(s)
            while (n > 0 && substr(s, n, 1) == "\\") n--
            return (length(s) - n) % 2
        }
        # Join two lines of a double-quoted value. The break is one space; a
        # break escaped by a backslash at the end of the line is nothing; an
        # escaped space just before the break is kept.
        function dq_join(a, b,    t) {
            t = rtrim(a)
            if (!escapes_end(t)) return t " " b
            if (t == a) return substr(t, 1, length(t) - 1) b
            return t substr(a, length(t) + 1, 1) " " b
        }
        # Join the lines of a value: each break between two lines is one
        # space. A blank line would be a line break inside the value.
        function fold(text, dq,    lines, n, i, out, line) {
            n = split(text, lines, "\n")
            out = lines[1]
            for (i = 2; i <= n; i++) {
                line = ltrim(lines[i])
                if (line == "") { err = unsafe_why; return "" }
                out = dq ? dq_join(out, line) : rtrim(out) " " line
            }
            return out
        }
        # What follows the closing quote at s[i] must be blank.
        function closed(s, i, out) {
            if (rtrim(substr(s, i + 1)) != "") err = "text after the closing quote"
            return out
        }
        # The escape at s[i] of a double-quoted value; sets adv to its length.
        function dq_escape(s, i,    e, h, cp) {
            e = substr(s, i + 1, 1)
            adv = 2
            if (e in esc) return esc[e]
            h = (e in hexlen) ? hexlen[e] : 0
            cp = h ? hexval(substr(s, i + 2, h), h) : -1
            if (cp < 1 || cp > 1114111 || (cp >= 55296 && cp < 57344)) {
                err = "an escape it cannot use (\\" e ")"
                return ""
            }
            adv += h
            return utf8(cp)
        }
        function dq_decode(s,    n, i, c, out) {
            n = length(s)
            for (i = 2; i <= n && err == ""; i += adv) {
                c = substr(s, i, 1)
                adv = 1
                if (c == "\"") return closed(s, i, out)
                if (c != "\\") out = out c
                else if (i < n) out = out dq_escape(s, i)
                else break
            }
            if (err == "") err = "no closing quote"
            return ""
        }
        # A single-quoted value: two quotes in a row are one quote.
        function sq_decode(s,    n, i, c, out) {
            n = length(s)
            for (i = 2; i <= n; i++) {
                c = substr(s, i, 1)
                if (c != sq) { out = out c; continue }
                if (substr(s, i + 1, 1) != sq) return closed(s, i, out)
                out = out sq
                i++
            }
            err = "no closing quote"
            return ""
        }
        # The value of a scalar from its lines (newline-separated, the first
        # one being what follows "key:"). Sets err when it cannot be read.
        function scalar(text,    c, s) {
            err = ""
            sub(/^\n[ \t]*/, "", text)
            c = substr(text, 1, 1)
            s = fold(text, c == "\"")
            if (err != "") return ""
            if (c == "\"") return dq_decode(s)
            if (c == sq) return sq_decode(s)
            if (c != "" && index("|>&*!{[%@`", c)) err = "a YAML form it cannot read"
            return rtrim(s)
        }
        # The value being read is complete: store it.
        function finish(    v) {
            if (pkey == "") return
            v = scalar(praw)
            if (err == "" && v ~ unsafe) err = unsafe_why
            if (pkey == "source") { src = v; srcbad = err }
            else if (pkey == "target") { tgt = v; tgtbad = err }
            else if (pkey == "type") type = v
            else if (pkey == "read_only") ro = (v == "true")
            pkey = ""
        }
        # create_host_path as Compose acts on it: the key when it is there;
        # with no bind: block, true (Compose hands Docker a -v string, and
        # Docker creates the folder); a bind: block without the key, what the
        # installed Compose means by that (chp_unstated).
        function chp_now() {
            if (chp != "") return chp == "true"
            return hasbind ? chp_unstated : 1
        }
        function mount_api_opts(    o) {
            if (prop != "") o = "propagation=" prop
            if (rec != "") o = o (o == "" ? "" : ",") "recursive=" rec
            return o == "" ? "-" : o
        }
        function emit() {
            if (tgtbad != "") printf "!\t%s\ta bind mount target\t%s\n", svc, tgtbad
            else if (srcbad != "") printf "!\t%s\tthe source for %s\t%s\n", svc, tgt, srcbad
            else if (src != "" && tgt != "") printf "%s\t%s\t%d\t%d\t%s\t%s\n", svc, tgt, ro, chp_now(), mount_api_opts(), src
        }
        # The end of one mount: print it if it is a bind mount.
        function flush() {
            finish()
            if (type == "bind") emit()
            type = ""; src = ""; tgt = ""; srcbad = ""; tgtbad = ""
            ro = 0; chp = ""; prop = ""; rec = ""; hasbind = 0; inbind = 0
        }
        # "key: value" at the indent of a mount: start reading its value.
        # source and target may also start on the next line.
        function key_line(line,    c) {
            finish()
            inbind = 0
            c = index(line, ":")
            if (c == 0) return
            pkey = substr(line, 1, c - 1)
            praw = ltrim(substr(line, c + 1))
            if (pkey == "bind") {
                hasbind = 1
                inbind = (praw == "")
                pkey = ""
                return
            }
            if (praw != "") return
            if (pkey != "source" && pkey != "target") pkey = ""
        }
        function bind_line() {
            if ($0 ~ /^          create_host_path: (true|false)$/) chp = $2
            else if ($0 ~ /^          propagation: [a-z]+$/) prop = $2
            else if ($0 ~ /^          recursive: [a-z]+$/) rec = $2
        }
        # A line of a volumes: list. After "key: value", any deeper line
        # continues that value.
        function volume_line(    ind) {
            match($0, /^ */)
            ind = RLENGTH
            if (pkey != "" && (ind > 8 || $0 == "")) praw = praw "\n" $0
            else if (ind == 8) key_line(substr($0, 9))
            else if (ind == 10 && inbind) bind_line()
        }
        BEGIN {
            esc["a"] = sprintf("%c", 7); esc["b"] = sprintf("%c", 8); esc["e"] = sprintf("%c", 27)
            esc["t"] = sprintf("%c", 9); esc[sprintf("%c", 9)] = sprintf("%c", 9); esc["n"] = sprintf("%c", 10)
            esc["v"] = sprintf("%c", 11); esc["f"] = sprintf("%c", 12); esc["r"] = sprintf("%c", 13)
            esc[" "] = " "; esc["\""] = "\""; esc["/"] = "/"; esc["\\"] = "\\"
            esc["N"] = utf8(133); esc["_"] = utf8(160); esc["L"] = utf8(8232); esc["P"] = utf8(8233)
            hexlen["x"] = 2; hexlen["u"] = 4; hexlen["U"] = 8
            # Never written back: C0 controls and DEL, C1 controls (U+0080 to
            # U+009F), U+2028, U+2029, U+FEFF, U+FFFE and U+FFFF. YAML reads
            # them as line breaks or refuses them.
            for (i = 1; i < 32; i++) c0 = c0 sprintf("%c", i)
            for (i = 128; i < 160; i++) c1 = c1 sprintf("%c", i)
            unsafe = "[" c0 sprintf("%c", 127) "]|" sprintf("%c", 194) "[" c1 "]|" \
                sprintf("%c%c[%c%c]", 226, 128, 168, 169) "|" sprintf("%c%c%c", 239, 187, 191) "|" \
                sprintf("%c%c[%c%c]", 239, 191, 190, 191)
            unsafe_why = "a control character or line break in the path"
        }
        /^[^ ]/            { flush(); insvc = ($0 == "services:"); invol = 0; next }
        !insvc             { next }
        /^  [^ ]/          { flush(); svc = substr($0, 3); sub(/:$/, "", svc); invol = 0; next }
        /^    [^ ]/        { flush(); invol = ($0 == "    volumes:"); next }
        !invol             { next }
        /^      - /        { flush(); $0 = "        " substr($0, 9) }
                           { volume_line() }
        END { flush() }
    '
}

selinux_real_path() { readlink -f -- "$1" 2>/dev/null || printf '%s' "$1"; }

# selinux_mount_api_why <chp> <options>: why Compose would hand this mount to
# Docker's Mount API, which ignores `selinux: z`; nothing when it hands it over
# as a -v string, where the label holds. On Compose 2.40 a `bind:` block that
# sets only propagation also has create_host_path off, so both are named.
selinux_mount_api_why() {
    local why="" opts
    if [[ "$1" -eq 0 ]]; then why="its create_host_path is off"; fi
    if [[ "$2" != - ]]; then
        opts="${2//=/: }"
        why="${why:+${why} and }it sets ${opts//,/ and }"
    fi
    if [[ -n "${why}" ]]; then printf '%s\n' "${why}"; fi
}

# selinux_mount_action <inside ARM_DIR 0|1> <fs type> <label type> [<Compose
# can label it 1|0, default 1>]: what to do with one existing, non-device bind
# mount. Prints one word:
#   label  inside ARM_DIR, on a filesystem that keeps labels, and a mount
#          Compose can label: add `selinux: z`
#   skip   already usable (container_file_t), or a host without labels
#   hint   anything else: leave it, tell the user how to fix it
selinux_mount_action() {
    if [[ "$1" -eq 1 && "${4:-1}" -eq 1 ]] && ! selinux_unlabelled_fs "$2"; then
        echo label
    elif [[ -z "$3" || "$3" == container_file_t ]]; then
        echo skip
    else
        echo hint
    fi
}

# selinux_plan_mount <ARM_DIR real path> <svc> <target> <ro> <chp> <options>
# <source>: the plan line for one bind mount, if it needs one.
selinux_plan_mount() {
    local root="$1" svc="$2" target="$3" ro="$4" chp="$5" opts="$6" src="$7"
    local real fs label inside=0 why labelable=1 reason=outside
    if selinux_is_socket "${src}"; then
        printf 'socket\t%s\n' "${svc}"
        return 0
    fi
    [[ -f "${src}" || -d "${src}" ]] || return 0
    real="$(selinux_real_path "${src}")"
    fs="$(selinux_fs_type "${real}")"
    selinux_never_label "${real}" "${fs}" && return 0
    label="$(selinux_label_type "${real}")"
    [[ "${real}" == "${root}/"* ]] && inside=1
    why="$(selinux_mount_api_why "${chp}" "${opts}")"
    if [[ -n "${why}" ]]; then
        labelable=0
        if [[ "${inside}" -eq 1 ]]; then reason="${why}"; fi
    fi
    case "$(selinux_mount_action "${inside}" "${fs}" "${label}" "${labelable}")" in
        label) printf 'label\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "${svc}" "${target}" "${ro}" "${chp}" "${opts}" "${src}" "${real}" ;;
        hint)  printf 'hint\t%s\t%s\t%s\t%s\t%s\t%s\n' "${svc}" "${src}" "${fs:--}" "${label}" "${real}" "${reason}" ;;
    esac
}

# selinux_plan: read a `docker compose config` document on stdin, print one
# line per mount that matters, tab-separated:
#   socket <svc>
#   label  <svc> <target> <ro> <chp> <options> <source> <real path>
#   hint   <svc> <source> <fs type> <label type> <real path> <outside, or why
#          Compose cannot label it>
#   unread <svc> <what> <why>   (selinux_bind_mounts could not read it)
selinux_plan() {
    local root svc target ro chp opts src
    root="$(selinux_real_path "${ARM_DIR}")"
    while IFS=$'\t' read -r svc target ro chp opts src; do
        case "${svc}" in
            "")  ;;
            "!") printf 'unread\t%s\t%s\t%s\n' "${target}" "${ro}" "${chp}" ;;
            *)   selinux_plan_mount "${root}" "${svc}" "${target}" "${ro}" "${chp}" "${opts}" "${src}" ;;
        esac
    done < <(selinux_bind_mounts)
}

selinux_yaml_quote() {
    local s="$1"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    printf '"%s"' "${s}"
}

# selinux_mount_yaml <target> <ro> <chp> <options> <source>: one overlay mount.
# Compose replaces the template's whole `bind:` block with this one, so it
# carries create_host_path, always spelled out (a block without it means false
# to Compose 2.40 and true to Compose 5), and any other options.
selinux_mount_yaml() {
    local opt
    local -a opts=()
    printf '      - type: bind\n        source: %s\n        target: %s\n' \
        "$(selinux_yaml_quote "$5")" "$(selinux_yaml_quote "$1")"
    if [[ "$2" -eq 1 ]]; then printf '        read_only: true\n'; fi
    printf '        bind:\n'
    if [[ "$3" -eq 1 ]]; then
        printf '          create_host_path: true\n'
    else
        printf '          create_host_path: false\n'
    fi
    if [[ "$4" != - ]]; then IFS=, read -r -a opts <<<"$4"; fi
    for opt in "${opts[@]+"${opts[@]}"}"; do printf '          %s: %s\n' "${opt%%=*}" "${opt#*=}"; done
    printf '          selinux: z\n'
}

# selinux_emit_overlay <writer>: read a plan on stdin, print the overlay.
selinux_emit_overlay() {
    local kind svc target ro chp prop src
    local -a order=()
    local -A body=() unconfined=() listed=()
    while IFS=$'\t' read -r kind svc target ro chp prop src _; do
        case "${kind}" in
            socket) unconfined["${svc}"]=1 ;;
            label)  body["${svc}"]+="$(selinux_mount_yaml "${target}" "${ro}" "${chp}" "${prop}" "${src}")"$'\n' ;;
            *)      continue ;;
        esac
        if [[ -z "${listed[${svc}]+x}" ]]; then listed["${svc}"]=1; order+=("${svc}"); fi
    done
    printf '# Generated by %s (deploy/lib/selinux.sh). Do not edit: it is rewritten on every run.\n' "$1"
    if [[ ${#order[@]} -eq 0 ]]; then
        printf '%s\n' "${SELINUX_OVERLAY_EMPTY}"
        return 0
    fi
    printf 'services:\n'
    for svc in "${order[@]}"; do
        printf '  %s:\n' "${svc}"
        if [[ -n "${unconfined[${svc}]+x}" ]]; then printf '    security_opt:\n      - label=disable\n'; fi
        if [[ -n "${body[${svc}]+x}" ]]; then printf '    volumes:\n%s' "${body[${svc}]}"; fi
    done
}

# selinux_fs_hint <path> <fs type>: a path on a filesystem without per-file
# labels: name the boolean that lets containers use it, if there is one.
selinux_fs_hint() {
    local bool=""
    case "$2" in
        nfs*)       bool=virt_use_nfs ;;
        cifs|smb*)  bool=virt_use_samba ;;
        fuse*)      bool=virt_use_fusefs ;;
    esac
    if [[ -z "${bool}" ]]; then
        arm_warn "SELinux: $1 is on $2, which has no per-file labels, so containers cannot use it."
        arm_sub  "       Mount it with context=\"system_u:object_r:container_file_t:s0\", or move it to a Linux filesystem."
        return 0
    fi
    selinux_bool_on "${bool}" && return 0
    arm_warn "SELinux: $1 is on $2, which has no per-file labels, so containers cannot use it yet."
    arm_sub  "       Allow containers on $2 once with: sudo setsebool -P ${bool} 1"
}

# selinux_hint <path> <fs type> <label type> [<why>]: warn about a mount whose
# label would block the containers, with the command that fixes it. <why> is
# `outside` (the default) for a path outside ARM_DIR, or why Compose cannot
# label one inside it (selinux_mount_api_why). On a filesystem without labels,
# the filesystem's own hint.
selinux_hint() {
    if selinux_unlabelled_fs "$2"; then
        selinux_fs_hint "$1" "$2"
        return 0
    fi
    if [[ "${4:-outside}" != outside ]]; then
        arm_warn "SELinux: $1 is labelled $3, which containers cannot use, and Compose cannot relabel it: $4, so Docker mounts it through its Mount API, which ignores selinux: z."
        arm_sub  "       Give it the container label once: sudo chcon -R -t container_file_t '$1'"
        return 0
    fi
    arm_warn "SELinux: $1 is labelled $3, which containers cannot use. It is outside ${ARM_DIR}, so ARM leaves its label alone."
    arm_sub  "       To give it to ARM: sudo chcon -R -t container_file_t '$1'"
    arm_sub  "       That replaces its current label; check first that nothing else on this host relies on $3."
}

# selinux_unread_hint <svc> <what> <why>: a bind mount the config reader could
# not read is left out of the overlay; say which one, and how to label it.
selinux_unread_hint() {
    arm_warn "SELinux: $1: could not read $2 from the compose config ($3), so that mount is not labelled."
    arm_sub  "       If $1 cannot open that path, give it the container label: sudo chcon -R -t container_file_t '<path>'"
}

# selinux_report: read a plan on stdin; print each hint once per real path,
# then what was labelled and which services run unlabelled.
selinux_report() {
    local svc
    local -a f=() sockets=()
    local -A seen=() relabelled=() listed=()
    while IFS=$'\t' read -r -a f; do
        [[ ${#f[@]} -gt 0 ]] || continue
        case "${f[0]}" in
            label) relabelled["${f[7]}"]=1 ;;
            socket)
                if [[ -z "${listed[${f[1]}]+x}" ]]; then listed["${f[1]}"]=1; sockets+=("${f[1]}"); fi ;;
            hint)
                if [[ -z "${seen[${f[5]}]+x}" ]]; then seen["${f[5]}"]=1; selinux_hint "${f[2]}" "${f[3]}" "${f[4]}" "${f[6]:-outside}"; fi ;;
            unread) selinux_unread_hint "${f[1]}" "${f[2]}" "${f[3]}" ;;
        esac
    done
    if [[ ${#relabelled[@]} -gt 0 ]]; then
        arm_say "SELinux: labelling ${#relabelled[@]} bind-mounted path(s) under ${ARM_DIR} for containers"
    fi
    for svc in "${sockets[@]+"${sockets[@]}"}"; do
        arm_say "SELinux: ${svc} mounts the Docker socket; running it with label=disable"
    done
}

# selinux_overlay_from_config <writer>: read a `docker compose config` document
# on stdin, print the overlay. Notes and warnings go to stderr.
selinux_overlay_from_config() {
    local plan
    plan="$(selinux_plan)"
    selinux_report <<<"${plan}" >&2
    selinux_emit_overlay "$1" <<<"${plan}"
}

# write_selinux_overlay <path> <writer>: rewrite the overlay from the stack's
# resolved config. The caller has already put <path> on the compose file list.
# The overlay is emptied before the config is read: otherwise the previous run's
# overlay would be part of the input, and its replacements (not the template's
# mounts) would be what this run copies. On failure it stays empty, which
# leaves the stack as it would be without SELinux handling.
write_selinux_overlay() {
    local overlay="$1" writer="$2" cfg tmp
    selinux_compose_style
    selinux_empty_overlay "${overlay}"
    if ! cfg="$(compose config)"; then
        arm_err "could not read the compose config to write ${overlay}"
        return 1
    fi
    tmp="${overlay}.tmp"
    selinux_overlay_from_config "${writer}" <<<"${cfg}" > "${tmp}" || { rm -f "${tmp}"; return 1; }
    mv "${tmp}" "${overlay}"
}

# selinux_apply <overlay> <writer> <register command...>: the step both callers
# run. When labels are needed, create the overlay, run <register command> to
# put it on the compose file list (armctl: use_env_file; setup-dev: the
# COMPOSE_FILE sync), then write it. When they are not, an overlay from an
# earlier run is emptied (selinux_clear_overlay).
selinux_apply() {
    local overlay="$1" writer="$2"
    shift 2
    if selinux_labels_needed; then
        ensure_selinux_overlay_file "${overlay}"
        "$@"
        write_selinux_overlay "${overlay}" "${writer}"
    else
        selinux_clear_overlay "${overlay}"
    fi
}

# --- an overlay the settings have moved past -------------------------------
# Compose takes no bind mount without a source, and replaces a mount by its
# target, so the overlay restates each source and option it labels. Written by
# one run, it then holds them as they were: after a change to .env, an override
# or the compose files, layering it on would mount the old folder, bring back a
# mount the files have dropped, or, for a service they no longer define, make
# every compose command fail. setup-dev.sh up and armctl up rewrite it; these
# are for the commands in between.

# selinux_services: the service names of a compose document on stdin.
selinux_services() {
    awk '/^[^ ]/ { insvc = ($0 == "services:"); next }
         insvc && /^  [^ ]/ { s = substr($0, 3); sub(/:$/, "", s); print s }'
}

# selinux_unconfined_services: the services an overlay on stdin runs with
# label=disable.
selinux_unconfined_services() {
    awk '/^[^ ]/     { svc = ""; so = 0; next }
         /^  [^ ]/   { svc = substr($0, 3); sub(/:$/, "", svc); so = 0; next }
         /^    [^ ]/ { so = ($0 == "    security_opt:"); next }
         so && svc != "" && $0 == "      - label=disable" { print svc }'
}

# selinux_overlay_has_entries <path>: true when the file is an overlay that
# changes something (not missing, not `services: {}`).
selinux_overlay_has_entries() {
    [[ -f "$1" ]] && grep -qx 'services:' "$1"
}

# selinux_overlay_drift <overlay>: compare the overlay with the config of the
# stack without it (`docker compose config` on stdin). Prints one line per
# overlay entry that no longer matches, tab-separated:
#   <svc> <target, or - for the whole service> <why>
selinux_overlay_drift() {
    local overlay="$1" cfg svc target ro chp prop src now
    local -A base=() defined=()
    cfg="$(cat)"
    while IFS= read -r svc; do
        [[ -n "${svc}" ]] || continue
        defined["${svc}"]=1
    done < <(selinux_services <<<"${cfg}")
    while IFS=$'\t' read -r svc target ro chp prop src; do
        [[ -n "${svc}" && "${svc}" != "!" ]] || continue
        base["${svc}"$'\t'"${target}"]="${ro}"$'\t'"${chp}"$'\t'"${prop}"$'\t'"${src}"
    done < <(selinux_bind_mounts <<<"${cfg}")
    while IFS= read -r svc; do
        [[ -n "${svc}" && -z "${defined[${svc}]+x}" ]] || continue
        printf '%s\t-\tno longer defined\n' "${svc}"
    done < <(selinux_services < "${overlay}")
    while IFS=$'\t' read -r svc target ro chp prop src; do
        # The mounts of a service that is gone were reported with it.
        [[ -n "${svc}" && -n "${defined[${svc}]+x}" ]] || continue
        now="${base[${svc}$'\t'${target}]-}"
        if [[ -z "${now}" ]]; then
            printf '%s\t%s\tno longer a bind mount\n' "${svc}" "${target}"
        elif [[ "${now##*$'\t'}" != "${src}" ]]; then
            printf '%s\t%s\tsource is now %s (the overlay has %s)\n' "${svc}" "${target}" "${now##*$'\t'}" "${src}"
        elif [[ "${now}" != "${ro}"$'\t'"${chp}"$'\t'"${prop}"$'\t'"${src}" ]]; then
            printf '%s\t%s\tits read_only, create_host_path, propagation or recursive changed\n' "${svc}" "${target}"
        fi
    done < <(selinux_bind_mounts < "${overlay}")
}

# selinux_overlay_without <overlay> <drift> <writer>: print the overlay without
# the entries <drift> (selinux_overlay_drift's lines) names. What still matches
# keeps its label; the rest falls back to the compose files' own mounts.
selinux_overlay_without() {
    local overlay="$1" drift="$2" writer="$3" svc target ro chp prop src
    local -A gone=() unconfined=() mounts=()
    while IFS=$'\t' read -r svc target _; do
        [[ -n "${svc}" ]] || continue
        gone["${svc}"$'\t'"${target}"]=1
    done <<<"${drift}"
    while IFS= read -r svc; do
        [[ -n "${svc}" ]] || continue
        unconfined["${svc}"]=1
    done < <(selinux_unconfined_services < "${overlay}")
    while IFS=$'\t' read -r svc target ro chp prop src; do
        [[ -n "${svc}" && "${svc}" != "!" && -z "${gone[${svc}$'\t'${target}]+x}" ]] || continue
        mounts["${svc}"]+="label"$'\t'"${svc}"$'\t'"${target}"$'\t'"${ro}"$'\t'"${chp}"$'\t'"${prop}"$'\t'"${src}"$'\n'
    done < <(selinux_bind_mounts < "${overlay}")
    while IFS= read -r svc; do
        [[ -n "${svc}" && -z "${gone[${svc}$'\t'-]+x}" ]] || continue
        if [[ -n "${unconfined[${svc}]+x}" ]]; then printf 'socket\t%s\n' "${svc}"; fi
        printf '%s' "${mounts[${svc}]-}"
    done < <(selinux_services < "${overlay}") | selinux_emit_overlay "${writer}"
}

# selinux_drift_warning <overlay> <drift> <what happens> <command that rewrites
# it>: all on stderr, so `armctl compose config` output stays clean.
selinux_drift_warning() {
    local svc target why
    {
        arm_warn "SELinux: $1 no longer matches the compose files or .env; $3:"
        while IFS=$'\t' read -r svc target why; do
            [[ -n "${svc}" ]] || continue
            if [[ "${target}" == - ]]; then
                arm_sub "         ${svc}: ${why}"
            else
                arm_sub "         ${svc} ${target}: ${why}"
            fi
        done <<<"$2"
        arm_sub "       '$4' writes it again for the current settings."
    } >&2
}

# selinux_dev_drop_drift <root dir> <overlay name>: setup-dev.sh down, before
# its first compose command. When .env's COMPOSE_FILE (or one exported in the
# shell) loads the overlay, compare it with the config of the other files and
# drop the entries that no longer match, so compose accepts the project and a
# manual `docker compose up` does not reach for an old folder. What still
# matches stays, label=disable included.
selinux_dev_drop_drift() {
    local root="$1" name="$2" overlay="$1/$2" sep files f rest="" cfg drift
    local -a list=()
    sep="$(selinux_compose_separator)"
    files="${COMPOSE_FILE-$(env_file_value COMPOSE_FILE)}"
    selinux_list_names "${files}" "${sep}" "${name}" || return 0
    selinux_overlay_has_entries "${overlay}" || return 0
    IFS="${sep}" read -r -a list <<<"${files}"
    for f in "${list[@]}"; do
        [[ -n "${f}" && "${f}" != "${name}" ]] || continue
        rest+="${rest:+${sep}}${f}"
    done
    selinux_compose_style
    # Compose reports a broken file list itself, on the command that follows.
    cfg="$(COMPOSE_FILE="${rest:-docker-compose.yml}" compose config 2>/dev/null)" || return 0
    drift="$(selinux_overlay_drift "${overlay}" <<<"${cfg}")"
    [[ -n "${drift}" ]] || return 0
    selinux_drift_warning "${overlay}" "${drift}" "dropping these entries from it" "bash devtools/setup-dev.sh up"
    if selinux_overlay_without "${overlay}" "${drift}" devtools/setup-dev.sh > "${overlay}.tmp"; then
        mv "${overlay}.tmp" "${overlay}"
    else
        rm -f "${overlay}.tmp"
        selinux_empty_overlay "${overlay}"
    fi
}
