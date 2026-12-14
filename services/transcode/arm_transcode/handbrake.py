"""HandBrakeCLI wrapper.

`HandBrakeCLI -i <input> -o <output> --preset "<preset_ref>"` emits
text-mode progress as one line per tick:

    Encoding: task 1 of 1, 12.34 % (45.67 fps, avg 23.45 fps, ETA 00h12m34s)

We parse each line as it streams in and surface %, ETA and the two frame
rates to the caller's `progress_callback`. Text mode beats `--json` here
because HandBrake's JSON output pretty-prints every block over a dozen
lines, which both floods the per-job log and defeats simple regex extraction (the
non-greedy `\\{.*?\\}` regex stops at the first inner `}` instead of the
outer one — `json.loads` then fails on truncated input and progress
silently never advances). Text mode is naturally one-liner per tick.

The caller (`main._encode_handbrake`) starts every run from the base preset
of the encoder family the dispatcher chose, so a plain run is just
`--preset <base>` and the base's own encoder is never overridden. A preset
with HandBrake settings instead imports a materialised one-preset file
(`--preset-import-file <file> --preset arm`) and its `encoder_args` come
from `materialise`. The resolved behaviours (deinterlacing, hardware
decoding) follow as flags, and `extra_args` from the user-defined preset
still appends last (escape hatch); extra args that set a deinterlace option
replace ARM's deinterlace flags.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from pathlib import Path
from typing import Awaitable, Callable

from arm_common.transcode_behaviours import ResolvedBehaviours

logger = logging.getLogger("arm_transcode.handbrake")

# (pct, eta_seconds, current_pass, fps, avg_fps); the last four are None
# until the engine reports them.
ProgressCallback = Callable[[int, int | None, str | None, float | None, float | None], Awaitable[None]]

# How many trailing stderr lines to attach to the rc!=0 error. HandBrake prints
# the verbose title/audio dump *before* the decisive failure line (e.g. the
# NVENC `Driver does not support the required nvenc API version` message), so a
# short tail silently drops the one line that explains the failure. The full
# stderr is always tee'd to the per-job log at DEBUG; this is just the inline
# excerpt carried in the exception → `transcode_tasks.last_error`.
_STDERR_TAIL_LINES = 1000


# `Encoding: task 2 of 3, 47.30 % (45.67 fps, avg 23.45 fps, ETA 00h12m34s)`
# `Encoding: task 1 of 1, 0.00 %`           ← no ETA yet (HandBrake hasn't
#                                              estimated frame rate)
# Anchored on `task N of M,` so we don't accidentally match `Scanning title 1
# of 1, 70.00 %` (which is title-scan progress, not encode progress). The fps
# pair and the ETA are matched independently so a tail with only one of them
# still yields that one.
_PROGRESS_LINE_RE = re.compile(
    r"task\s+(?P<pass>\d+)\s+of\s+(?P<pass_total>\d+),\s+(?P<pct>\d+(?:\.\d+)?)\s*%"
    r"(?:.*?\((?P<fps>\d+(?:\.\d+)?)\s*fps,\s*avg\s+(?P<avg_fps>\d+(?:\.\d+)?)\s*fps)?"
    r"(?:.*?ETA\s+(?P<h>\d+)h(?P<m>\d+)m(?P<s>\d+)s)?",
    re.IGNORECASE,
)


# The HandBrake decoder that pairs with each GPU encoder family prefix.
_HW_DECODERS = {"nvenc_": "nvdec", "qsv_": "qsv"}


def _hw_decoder(family: str | None) -> str | None:
    """The `--enable-hw-decoding` value for a GPU family HandBrake can decode on; None otherwise."""
    if family is None:
        return None
    return next((decoder for prefix, decoder in _HW_DECODERS.items() if family.startswith(prefix)), None)


# HandBrakeCLI 1.11.1's deinterlace options. Extra args naming any of them own deinterlacing:
# ARM's own flags would either clash (`--decomb` with `--no-decomb` is refused outright) or race them.
_DEINTERLACE_OPTIONS = frozenset(
    {
        "--decomb",
        "--no-decomb",
        "--deinterlace",
        "--no-deinterlace",
        "--bwdif",
        "--no-bwdif",
        "--comb-detect",
        "--no-comb-detect",
    }
)
# Short forms of --deinterlace and --decomb; a value attaches directly (`-5bob`).
_DEINTERLACE_SHORT_OPTIONS = ("-d", "-5")


def _extra_args_set_deinterlace(extra_args: str | None) -> bool:
    """Whether `extra_args` carry any HandBrakeCLI deinterlace option."""
    for token in (extra_args or "").split():
        if token.split("=", 1)[0] in _DEINTERLACE_OPTIONS:
            return True
        if not token.startswith("--") and token[:2] in _DEINTERLACE_SHORT_OPTIONS:
            return True
    return False


def behaviour_args(behaviours: ResolvedBehaviours | None, family: str | None, extra_args: str | None) -> list[str]:
    """The HandBrakeCLI flags for the resolved behaviours on `family`: deinterlacing, then hardware decoding.

    Deinterlacing is left to `extra_args` when they set it themselves.
    """
    if behaviours is None:
        return []
    args: list[str] = []
    if not _extra_args_set_deinterlace(extra_args):
        if behaviours.deinterlace is True:
            args += ["--comb-detect", "--decomb"]
        elif behaviours.deinterlace is False:
            # --no-decomb sets PictureDeinterlaceFilter off, which turns off yadif and bwdif too.
            args += ["--no-comb-detect", "--no-decomb"]
    decoder = _hw_decoder(family) if behaviours.hw_decode else None
    if decoder is not None:
        args += ["--enable-hw-decoding", decoder]
    return args


def _describe_behaviours(behaviours: ResolvedBehaviours | None, extra_args: str | None) -> str:
    """`deinterlace=<on|off|profile|extra_args> hw_decode=<on|off> eight_bit_only=<yes|no> languages=<preferences|profile>` for the per-job log."""
    deinterlace = None if behaviours is None else behaviours.deinterlace
    hw_decode = behaviours is not None and behaviours.hw_decode
    if deinterlace is None:
        deinterlace_text = "profile"
    elif _extra_args_set_deinterlace(extra_args):
        deinterlace_text = "extra_args"
    else:
        deinterlace_text = "on" if deinterlace else "off"
    eight_bit_only = behaviours is not None and behaviours.eight_bit_only
    from_preferences = behaviours is not None and (
        behaviours.audio_languages is not None or behaviours.subtitle_languages is not None
    )
    return (
        f"deinterlace={deinterlace_text} hw_decode={'on' if hw_decode else 'off'} "
        f"eight_bit_only={'yes' if eight_bit_only else 'no'} "
        f"languages={'preferences' if from_preferences else 'profile'}"
    )


def _preset_args(preset_ref: str | None, preset_file: Path | None) -> list[str]:
    """`--preset-import-file <file> --preset arm` for a settings run; today's `--preset <ref>` otherwise."""
    if preset_file is not None:
        return ["--preset-import-file", str(preset_file), "--preset", "arm"]
    # Only a settings run may lack a base preset; `main._encode` refuses the rest.
    if preset_ref is None:
        raise RuntimeError("a HandBrake encode without settings needs a preset_ref")
    return ["--preset", preset_ref]


def build_handbrake_command(
    *,
    input_path: Path,
    output_path: Path,
    preset_ref: str | None,
    extra_args: str | None,
    encoder_args: list[str],
    behaviour_args: list[str],
    preset_file: Path | None = None,
) -> list[str]:
    """The HandBrakeCLI argv for one encode.

    Input, output and preset come first (the imported `arm` preset when
    `preset_file` is given, else the built-in `preset_ref`), then the
    encoder args, then the behaviour args, then any extra args split on
    whitespace.
    """
    cmd: list[str] = ["HandBrakeCLI", "-i", str(input_path), "-o", str(output_path)]
    cmd.extend(_preset_args(preset_ref, preset_file))
    cmd.extend(encoder_args)
    cmd.extend(behaviour_args)
    if extra_args:
        cmd.extend(extra_args.split())
    return cmd


async def transcode_handbrake(
    *,
    input_path: Path,
    output_path: Path,
    preset_ref: str | None,
    extra_args: str | None,
    encoder_args: list[str],
    behaviours: ResolvedBehaviours | None,
    family: str | None,
    progress_callback: ProgressCallback,
    preset_file: Path | None = None,
) -> int:
    """Run HandBrakeCLI; stream text progress; return final file size in bytes.

    `behaviours` become flags for `family`, the encoder family the run uses.
    Raises `RuntimeError` on non-zero exit. The caller is responsible for
    catching and dispatching to `BackendClient.fail`.
    """
    cmd = build_handbrake_command(
        input_path=input_path,
        output_path=output_path,
        preset_ref=preset_ref,
        extra_args=extra_args,
        encoder_args=encoder_args,
        behaviour_args=behaviour_args(behaviours, family, extra_args),
        preset_file=preset_file,
    )

    logger.info("transcode behaviours: %s", _describe_behaviours(behaviours, extra_args))
    logger.info("HandBrakeCLI command: %s", " ".join(cmd))
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert proc.stdout is not None
    assert proc.stderr is not None

    stderr_buf: list[str] = []
    stderr_task = asyncio.create_task(_drain_stderr(proc.stderr, stderr_buf))

    try:
        await _consume_progress(proc.stdout, progress_callback)
        rc = await proc.wait()
    finally:
        with contextlib.suppress(asyncio.CancelledError):
            await stderr_task

    if rc != 0:
        tail = "\n".join(stderr_buf[-_STDERR_TAIL_LINES:])
        raise RuntimeError(f"HandBrakeCLI exited rc={rc}\nstderr tail:\n{tail}")

    return output_path.stat().st_size


async def _drain_stderr(stream: asyncio.StreamReader, buf: list[str]) -> None:
    """Read stderr line-by-line. Buffer the tail for the rc!=0 error
    message and tee each line through the logger at DEBUG so the per-job
    log captures the full stderr — same shape as the MakeMKV
    `makemkv-raw` log lines.
    """
    while True:
        raw = await stream.readline()
        if not raw:
            break
        line = raw.decode(errors="replace").rstrip()
        buf.append(line)
        logger.debug("handbrake-stderr: %s", line)


def _split_progress_lines(pending: str) -> tuple[list[str], str]:
    """Split buffered stdout on `\\r` and `\\n` into complete lines and the unterminated remainder."""
    # Treat both `\r` and `\n` as line breaks. HandBrake uses `\r` between
    # progress updates and `\n` for everything else.
    parts = re.split(r"[\r\n]", pending)
    # The final segment may be incomplete — keep it in `pending` until the
    # next chunk delivers its terminator.
    return parts[:-1], parts[-1]


async def _consume_progress(stream: asyncio.StreamReader, cb: ProgressCallback) -> None:
    """Read stdout, split on the carriage return + newline HandBrake uses
    as the progress separator, log each logical line at DEBUG, and fire
    `cb` on every `task N of M, P %` match.

    HandBrake's text mode rewrites the progress line in-place using `\\r`:

        Encoding: task 1 of 1, 0.87 %\\rEncoding: task 1 of 1, 1.81 %\\r…

    `StreamReader.readline()` only honours `\\n`, so a naive readline loop
    blocks until the trailing newline (effectively until the encode
    finishes) and then handles ~hundreds of progress updates as a single
    giant line — the regex `search()` finds only the first match (0 %)
    and the UI bar never advances. Reading bounded chunks and re-
    splitting on `\\r\\n` keeps both pathways working: progress updates
    fire one-by-one, and `\\n`-terminated lines (HandBrake's startup
    banner, JSON Title Set, the audio-encoder lines) still look like
    discrete entries in the log.
    """
    last_emitted = -1
    pending = ""
    while True:
        chunk = await stream.read(4096)
        if not chunk:
            # Process any trailing bit before exiting (rare — usually the
            # final progress line is followed by `\n` so it's already drained).
            if pending:
                await _process_progress_line(pending, cb, last_emitted)
            break
        pending += chunk.decode(errors="replace")
        lines, pending = _split_progress_lines(pending)
        for line in lines:
            new_emitted = await _process_progress_line(line, cb, last_emitted)
            if new_emitted >= 0:
                last_emitted = new_emitted


async def _process_progress_line(line: str, cb: ProgressCallback, last_emitted: int) -> int:
    """Log one logical line, fire `cb` if it's a new progress %, return the
    pct that was emitted (or `last_emitted` unchanged when the line wasn't
    a new tick). Returning the pct lets the caller chain the dedupe state
    without globals.
    """
    if not line:
        return last_emitted
    logger.debug("handbrake-stdout: %s", line)
    match = _PROGRESS_LINE_RE.search(line)
    if match is None:
        return last_emitted
    pct = int(round(float(match.group("pct"))))
    if pct == last_emitted:
        return last_emitted
    eta = _parse_eta(match)
    # `current_pass` ships as `"N/M"` so the UI can render the HandBrake
    # internal pass count (e.g. `1/1` for a single-pass encode, `1/2`/`2/2`
    # for a two-pass encode) without having to know the schema's history.
    current_pass = f"{match.group('pass')}/{match.group('pass_total')}"
    fps, avg_fps = _parse_fps(match)
    await _notify_progress(cb, pct, eta, current_pass, fps, avg_fps)
    return pct


async def _notify_progress(
    cb: ProgressCallback, pct: int, eta: int | None, current_pass: str, fps: float | None, avg_fps: float | None
) -> None:
    """Hand one progress tick to the callback; a raising callback is logged at debug and ignored."""
    try:
        await cb(pct, eta, current_pass, fps, avg_fps)
    except Exception as exc:  # noqa: BLE001
        # Swallowing the error is current behaviour, tracked in issue #412.
        logger.debug("progress_callback raised: %s", exc)


def _parse_eta(match: re.Match[str]) -> int | None:
    """Convert the regex match's `h/m/s` groups to total seconds, or None
    if HandBrake hasn't surfaced an ETA yet (early ticks lack the fps/ETA tail).
    """
    if match.group("h") is None:
        return None
    return int(match.group("h")) * 3600 + int(match.group("m")) * 60 + int(match.group("s"))


def _parse_fps(match: re.Match[str]) -> tuple[float | None, float | None]:
    """The instantaneous and average frame rate from the `(N fps, avg M fps, ...)`
    tail, or (None, None) on the early ticks that have no tail yet.
    """
    if match.group("fps") is None:
        return None, None
    return float(match.group("fps")), float(match.group("avg_fps"))
