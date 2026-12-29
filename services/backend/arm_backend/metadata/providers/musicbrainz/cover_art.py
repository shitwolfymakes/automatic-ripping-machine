"""Cover Art Archive: the front-cover URLs of a release and its release group, in each size it serves."""

from urllib.parse import urlparse

from arm_common.enums import MusicCoverSize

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
COVERART_HOST = "coverartarchive.org"
# Cover Art Archive 307s to archive.org, which 302s to a per-request data-node
# subdomain (e.g. dn710304.ca.archive.org): the final host is matched as the
# apex plus any subdomain.
COVERART_REDIRECT_HOST_SUFFIX = "archive.org"
_COVERART_PREFIX = f"https://{COVERART_HOST}/"
_COVERART_THUMBNAIL = "/front-250"
_COVERART_FRONT_BY_SIZE: dict[MusicCoverSize, str] = {
    MusicCoverSize.PX_250: "/front-250",
    MusicCoverSize.PX_500: "/front-500",
    MusicCoverSize.PX_1200: "/front-1200",
    MusicCoverSize.SOURCE: "/front",
}
# Where an embedded cover steps down to when one size is too large to embed.
_COVERART_SIZES_LARGEST_FIRST: tuple[MusicCoverSize, ...] = (
    MusicCoverSize.SOURCE,
    MusicCoverSize.PX_1200,
    MusicCoverSize.PX_500,
    MusicCoverSize.PX_250,
)


def sized_covers(url: str, size: MusicCoverSize) -> tuple[str, ...] | None:
    """A Cover Art Archive thumbnail URL in `size`, then in each smaller size; None for any other URL."""
    if not url.startswith(_COVERART_PREFIX):
        return None
    sizes = _COVERART_SIZES_LARGEST_FIRST[_COVERART_SIZES_LARGEST_FIRST.index(size) :]
    # A URL without the thumbnail suffix comes out the same in every size: try it once.
    return tuple(dict.fromkeys(url.replace(_COVERART_THUMBNAIL, _COVERART_FRONT_BY_SIZE[s], 1) for s in sizes))


def group_cover_url(release_url: str, fallback_group: str) -> str | None:
    """The release-group cover in the same size variant as `release_url`: a
    `front-N` thumbnail, or `front` for the original; `front-250` when it names
    neither. None for a URL that is not a Cover Art Archive one."""
    if not release_url.startswith(_COVERART_PREFIX):
        return None
    group_url = COVERART_GROUP_FRONT_URL_TEMPLATE.format(mbid=fallback_group)
    size = urlparse(release_url).path.rsplit("/", 1)[-1]
    if size == "front" or size.startswith("front-"):
        group_url = f"{group_url.rsplit('/', 1)[0]}/{size}"
    return group_url
