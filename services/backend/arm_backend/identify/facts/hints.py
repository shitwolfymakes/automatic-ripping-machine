"""Disc-text hint claims: what the disc's own names (BDMT title, ISO file name, volume label) say about the job.

Read from the one parsed `DiscFacts`; each text that says anything becomes a `hint:<source>` claim set. Every disc
type names itself by its title; only a DVD or Blu-ray proposes season and disc from its markers.
"""

from __future__ import annotations

from arm_common.enums import VIDEO_DISC_TYPES
from arm_common.schemas.identity import JobClaim, SourceClaims

from arm_backend.identify.facts.display import display_title
from arm_backend.identify.facts.model import DiscFacts, DiscText

# Reliability from which a text's strongest year was read from parentheses or brackets.
PAREN_YEAR_RELIABILITY = 0.8


def _paren_year(text: DiscText) -> int | None:
    """The bracketed release year (a range gives its start year); a bare year in the title is not one."""
    if text.year_reliability < PAREN_YEAR_RELIABILITY or not text.years:
        return None
    return text.year_range[0] if text.year_range else text.years[0]


def _disc_position(facts: DiscFacts, text: DiscText) -> tuple[int | None, int | None]:
    """Disc number and set size; for the BDMT text the studio's set position comes first."""
    position = facts.set_position
    if text.source == "bd_title" and position is not None and position.source == "bd_title":
        return position.disc, position.total if position.total is not None else text.disc_total
    return text.disc, text.disc_total


def _job_claim(facts: DiscFacts, text: DiscText) -> JobClaim:
    """What `text` says about the job: only the fields it names. A field it is silent on is left unclaimed, so a
    lower-ranked text that names it still fills it."""
    named: dict[str, str | int | None] = {"title": display_title(text) or None}
    if facts.disc_type in VIDEO_DISC_TYPES:
        disc, total = _disc_position(facts, text)
        named |= {"season": text.season, "disc_number": disc, "disc_total": total, "year": _paren_year(text)}
    return JobClaim.model_validate({name: value for name, value in named.items() if value is not None})


def hint_claims(facts: DiscFacts) -> dict[str, SourceClaims]:
    """`hint:<source>` claims for every text that carries a title or (on a DVD or Blu-ray) a season / disc
    marker."""
    claims: dict[str, SourceClaims] = {}
    for text in facts.texts:
        job = _job_claim(facts, text)
        if not job.model_dump(exclude_none=True):
            continue
        claims[f"hint:{text.source}"] = SourceClaims(
            run_at=facts.scan_at, status="ok", inputs={"text": text.original}, job=job
        )
    return claims
