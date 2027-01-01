"""The covers a music track embeds."""

from arm_common import Job
from arm_common.enums import MusicCoverSize

from arm_backend.metadata.providers.registry import specs


def _is_http_url(url: str | None) -> bool:
    return isinstance(url, str) and url.startswith(("http://", "https://"))


def _sized(url: str, size: MusicCoverSize) -> tuple[str, ...]:
    """`url` in `size` and each smaller size, largest first, as the provider serving it sizes it; the URL alone
    when no provider sizes it."""
    sizers = (s.image_sizes for s in specs() if s.image_sizes is not None)
    return next((sized for sizer in sizers if (sized := sizer(url, size)) is not None), (url,))


def _automatic_cover_variants(url: str | None, size: MusicCoverSize) -> tuple[str, ...]:
    """The automatic cover's URLs to try, largest first: a provider's sized
    image in `size`, then in each smaller size; any other URL as given.
    Empty when there is no automatic cover."""
    if not _is_http_url(url):
        return ()
    return _sized(str(url), size)


def cover_art_candidates(job: Job, size: MusicCoverSize) -> list[tuple[str, ...]]:
    """The covers to try for a music track's embedded art, in order, each as
    the URLs to try for it, largest first.

    The operator's override first, used exactly as entered; then the
    automatic cover, a provider's sized cover in `size` and then each smaller
    size, so a cover over the session's file size limit can give way to a
    smaller one. Empty when the job has neither.
    """
    candidates: list[tuple[str, ...]] = []
    auto = _automatic_cover_variants(job.poster_url, size)
    manual = job.poster_url_manual
    # An override that is the automatic cover in this size is tried as the automatic cover, smaller sizes and all.
    if _is_http_url(manual) and auto[:1] != (manual,):
        candidates.append((str(manual),))
    if auto:
        candidates.append(auto)
    return candidates
