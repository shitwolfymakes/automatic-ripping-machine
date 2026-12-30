"""Blu-ray BDMT disc-title hints (tier 4): the studio's disc name and set
position, sent by the ripper on ScanResult.bd_meta."""

from __future__ import annotations

from typing import Any

from arm_common import DiscType
from arm_common.schemas.identity import JobClaim, SourceClaims

from arm_backend.identity.sources.base import Capability, JobContext
from arm_backend.identity.sources.label_parser import claim_fields, parse_label
from arm_backend.identity.sources.year_hint import bracketed_year


class BdTitleSource:
    id = "bd_title"
    capability = Capability.DISC_HINT

    def applies_to(self, ctx: JobContext) -> str | None:
        if ctx.scan.disc_type != DiscType.BLURAY:
            return "not a Blu-ray"
        if ctx.scan.bd_meta is None:
            return "no BDMT disc title"
        return None

    def inputs(self, ctx: JobContext) -> dict[str, Any]:
        meta = ctx.scan.bd_meta
        return {} if meta is None else {k: v for k, v in meta.model_dump().items() if v is not None}

    def run(self, ctx: JobContext) -> SourceClaims:
        meta = ctx.scan.bd_meta
        assert meta is not None  # applies_to guarantees it
        hints = parse_label(meta.name)
        fields = claim_fields(hints, year=bracketed_year(meta.name, max_year=ctx.now.year + 1))
        # The disc's own set position beats what its name says.
        if meta.set_number is not None:
            fields["disc_number"] = meta.set_number
        if meta.num_sets is not None:
            fields["disc_total"] = meta.num_sets
        return SourceClaims(run_at=ctx.now, status="ok", inputs=self.inputs(ctx), job=JobClaim(**fields))


BD_TITLE = BdTitleSource()
