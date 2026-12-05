"""Cover Art Archive endpoints, and the covers a music track embeds."""

from arm_common import Job

# Cover Art Archive front-cover endpoints (sized `front-250` variant, matching
# the web UI). Both 404 for entities with no uploaded art.
#
# Cover-art strategy (the canonical MusicBrainz Picard model): use the
# per-RELEASE cover as the primary so distinct pressings show distinct covers,
# and carry the album's release-GROUP id as a `fallback_group` query param so
# the image proxy can fall back to the group cover when the specific release
# has no art. Per-release art keeps covers distinct; the group rescues the
# (common) case of an art-less regional pressing.
COVERART_RELEASE_FRONT_URL_TEMPLATE = "https://coverartarchive.org/release/{mbid}/front-250"
COVERART_GROUP_FRONT_URL_TEMPLATE = "https://coverartarchive.org/release-group/{mbid}/front-250"
# The cover embedded in a music file: the 500px variant, not the UI thumbnail.
_COVERART_PREFIX = "https://coverartarchive.org/"
_COVERART_THUMBNAIL = "/front-250"
_COVERART_EMBED = "/front-500"


def _is_http_url(url: str | None) -> bool:
    return isinstance(url, str) and url.startswith(("http://", "https://"))


def cover_art_urls(job: Job) -> list[str]:
    """The covers to try for a music track's embedded art, in order.

    The operator's override first, used exactly as entered; then the
    automatic cover, with a Cover Art Archive thumbnail swapped for its
    500px variant. Empty when the job has neither.
    """
    urls: list[str] = []
    if _is_http_url(job.poster_url_manual):
        urls.append(str(job.poster_url_manual))
    if _is_http_url(job.poster_url):
        auto = str(job.poster_url)
        if auto.startswith(_COVERART_PREFIX):
            auto = auto.replace(_COVERART_THUMBNAIL, _COVERART_EMBED, 1)
        if auto not in urls:
            urls.append(auto)
    return urls
