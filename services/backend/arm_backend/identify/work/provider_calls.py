"""The online providers one identify may call, and the record of every call it made.

`ProviderCalls` holds the enabled, configured sources for an identify and calls their capabilities through one
guard: each call runs within the provider deadline, and a provider's failure (a miss, a timeout, an HTTP or
lookup error) becomes a `ProviderCall` and a None answer instead of an exception. Programming errors still raise.
Build one per identify; its `attempts` are that identify's provider report and its `budget` what it may still
spend.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx
from arm_common import Config

from arm_backend.external_http import DEFAULT_TIMEOUT_S, LookupError, LookupMiss, LookupTimeout, call_deadline
from arm_backend.identify.profiles import RETRIEVAL, RetrievalLimits
from arm_backend.identify.work.model import ProviderCall, AttemptStatus
from arm_backend.metadata.base import ProviderRecord
from arm_backend.metadata.providers.id_keys import well_formed
from arm_backend.metadata.source_selection import fingerprint_sources, sources_for
from arm_backend.metadata.sources import OnlineSource, capability

# The wait_for around a call only fires for a provider that ignores its own deadline.
SAFETY_SLACK_S = 1.0
_KINDS = ("movie", "tv", "music")

# Failure -> attempt status, most specific first (LookupTimeout and LookupMiss are LookupErrors; httpx's
# timeouts are HTTPErrors).
_FAILURES: tuple[tuple[type[BaseException], AttemptStatus], ...] = (
    (TimeoutError, "timeout"),
    (LookupTimeout, "timeout"),
    (httpx.TimeoutException, "timeout"),
    (LookupMiss, "miss"),
    (LookupError, "error"),
    (httpx.HTTPError, "error"),
)
_CAUGHT = tuple(exc for exc, _ in _FAILURES)


def _failure_status(exc: BaseException) -> AttemptStatus:
    return next(status for kind, status in _FAILURES if isinstance(exc, kind))


def answer_count(answer: Any) -> int:
    """Rows in a list or tuple answer, 1 for a single record, 0 for none."""
    if answer is None:
        return 0
    if isinstance(answer, list | tuple):
        return len(answer)
    return 1


def _checked_answer(answer: Any) -> Any:
    """`answer` with the ids it carries (a record's, each listed record's, or an id set) cut to known keys in their
    formats: a provider's odd id is left out and never fails the identify."""
    if isinstance(answer, ProviderRecord):
        answer.ids = well_formed(answer.ids)[0]
    elif isinstance(answer, dict):
        return well_formed(answer)[0]
    elif isinstance(answer, list):
        for row in answer:
            _checked_answer(row)
    return answer


@dataclass
class CallBudget:
    """Calls one identify may still make, by step: `list`, `detail`, `year_retry`, `akas`."""

    left: dict[str, int] = field(default_factory=dict)

    @classmethod
    def start(cls, limits: RetrievalLimits = RETRIEVAL) -> CallBudget:
        return cls(
            {
                "list": limits.list_calls,
                "detail": limits.detail_calls,
                "year_retry": limits.year_retries,
                "akas": limits.aka_calls,
            }
        )

    def take(self, step: str) -> bool:
        """Spend one call of `step`; False when none is left."""
        if self.left.get(step, 0) <= 0:
            return False
        self.left[step] -= 1
        return True


class ProviderCalls:
    def __init__(
        self,
        cfg: Config,
        sources: Mapping[str, OnlineSource],
        *,
        timeout: float = DEFAULT_TIMEOUT_S,
        slack: float = SAFETY_SLACK_S,
    ) -> None:
        self.cfg = cfg
        self._sources = sources
        self._timeout = timeout
        self._slack = slack
        self.attempts: list[ProviderCall] = []
        self.budget = CallBudget.start()

    @classmethod
    def for_config(cls, cfg: Config, registry: Mapping[str, OnlineSource]) -> ProviderCalls:
        """The sources of `registry` that `cfg` enables and configures for any kind or for disc fingerprints."""
        usable = {str(s.id): s for kind in _KINDS for s in sources_for(cfg, kind, registry)}
        usable.update((str(s.id), s) for s in fingerprint_sources(cfg, registry))
        return cls(cfg, usable)

    def ordered(self, kind: str) -> tuple[str, ...]:
        """Provider ids for `kind`, in the operator's order."""
        return tuple(str(s.id) for s in sources_for(self.cfg, kind, self._sources))

    def fingerprinters(self, algo: str) -> tuple[str, ...]:
        """Provider ids that look up a disc fingerprint of `algo`, in order; only those the config enables."""
        return tuple(str(s.id) for s in fingerprint_sources(self.cfg, self._sources, algo))

    def supports(self, provider: str, name: str) -> bool:
        source = self._sources.get(provider)
        return source is not None and capability(source, name) is not None

    def record(self, provider: str, name: str, query: str | None, answer: Any) -> None:
        """Record an answer that came from the cache."""
        count = answer_count(answer)
        self.attempts.append(ProviderCall(provider, name, query, "ok" if count else "miss", count, 0, None))

    async def call(self, provider: str, name: str, *args: Any, query_text: str | None = None, **kwargs: Any) -> Any:
        """Call capability `name` of `provider` with the config first; None when the provider fails.
        `query_text` is what the attempt records as its query."""
        method = capability(self._sources.get(provider), name)
        if method is None:
            raise ValueError(f"no provider {provider} with capability {name}")
        started = time.monotonic()
        try:
            with call_deadline(self._timeout):
                answer = await asyncio.wait_for(method(self.cfg, *args, **kwargs), self._timeout + self._slack)
        except asyncio.CancelledError:
            # Cut from outside (the identify deadline): the call is recorded as unanswered, and the cancel goes on.
            self._note(provider, name, query_text, started, "timeout", 0, "cancelled before it answered")
            raise
        except _CAUGHT as exc:
            self._note(provider, name, query_text, started, _failure_status(exc), 0, str(exc) or type(exc).__name__)
            return None
        count = answer_count(answer)
        self._note(provider, name, query_text, started, "ok" if count else "miss", count, None)
        return _checked_answer(answer)

    def _note(
        self,
        provider: str,
        name: str,
        query: str | None,
        started: float,
        status: AttemptStatus,
        count: int,
        error: str | None,
    ) -> None:
        ms = round((time.monotonic() - started) * 1000)
        self.attempts.append(ProviderCall(provider, name, query, status, count, ms, error))
