"""The show ids an operator's choice leaves on a job: a picked match states the whole show, an id edit changes only
the ids it sends."""

from __future__ import annotations

from collections.abc import Mapping

from arm_common.schemas.external_ids import CROSS_REFERENCE_ID
from arm_common.schemas import ExternalIds, ExternalIdsInput

from arm_backend.metadata.providers.registry import for_kind, kind_scoped_keys, specs


def _show_ids() -> tuple[str, ...]:
    """Ids that name a show (the cross-reference id and the TV providers' own id keys); a different value names a
    different show."""
    return tuple(dict.fromkeys((CROSS_REFERENCE_ID, *(s.id_key for s in for_kind("tv") if s.id_key))))


def _editable_show_ids() -> tuple[str, ...]:
    """Show ids an id edit may send: the cross-reference id and those of TV providers that answer details by their
    own id (the rest only a picked match states)."""
    return tuple(dict.fromkeys((CROSS_REFERENCE_ID, *(s.id_key for s in for_kind("tv") if s.id_key and s.detail_key))))


def _match_ids() -> tuple[str, ...]:
    """Ids a picked match states: the show ids and the TV providers' auxiliary keys; the rest are kept."""
    aux = (key for s in for_kind("tv") if s.id_key for key in s.aux_id_keys)
    return tuple(dict.fromkeys((*_show_ids(), *aux)))


def _editable_ids() -> tuple[str, ...]:
    """Ids an operator edit may set: the cross-reference id and every provider's own id key that it answers details
    by."""
    return tuple(dict.fromkeys((CROSS_REFERENCE_ID, *(s.id_key for s in specs() if s.id_key and s.detail_key))))


def updated(ids: ExternalIds, update: Mapping[str, str | None]) -> ExternalIds:
    """`ids` with `update` laid over them; a None in `update` removes that id."""
    merged = {**ids, **update}
    return {key: value for key, value in merged.items() if value is not None}


def cleared_keys(sent: ExternalIdsInput) -> frozenset[str]:
    """The id keys an operator edit sending `sent` clears: those sent as null that an edit may set."""
    return frozenset(key for key, value in sent.items() if value is None and key in _editable_ids())


def same_show(old: ExternalIds, sent: ExternalIds) -> bool:
    """Whether `sent` names the show `old` holds: at least one show id agrees and none disagrees. An id only one
    side knows proves nothing either way (a provider's record often lacks the other providers' ids)."""
    agree = False
    for name in _show_ids():
        a, b = old.get(name), sent.get(name)
        if a is None or b is None:
            continue
        if a != b:
            return False
        agree = True
    return agree


def _filled_in(old: ExternalIds, sent: ExternalIds) -> ExternalIds:
    """`old` with every match id `sent` knows; the ids it lacks are kept."""
    return updated(old, {name: sent[name] for name in _match_ids() if name in sent})


def _replaced(old: ExternalIds, sent: ExternalIds) -> ExternalIds:
    """`old` with its match ids replaced wholesale by `sent`'s, blanks included."""
    return updated(old, {name: sent.get(name) for name in _match_ids()})


def names_another_show(old: ExternalIds, sent: ExternalIds) -> bool:
    """Whether ids stating a whole show (`sent`) replace or clear a stored show id of another show."""
    if same_show(old, sent):
        return False
    return any(old.get(n) is not None and old.get(n) != sent.get(n) for n in _show_ids())


def picked_ids(old: ExternalIds, sent: ExternalIds) -> tuple[ExternalIds, bool]:
    """The ids after picking a match that states `sent`, and whether the show changed (`names_another_show`). The
    same show re-picked from another provider only fills in; another show replaces all the stored show ids."""
    if same_show(old, sent):
        return _filled_in(old, sent), False
    return _replaced(old, sent), names_another_show(old, sent)


def _edit_names_another_show(old: ExternalIds, sent: ExternalIdsInput) -> bool:
    """A sent editable show id that replaces a different stored value names another show. Filling a blank id, or
    an explicit null, names none."""
    return any(
        sent.get(name) is not None and old.get(name) is not None and sent.get(name) != old.get(name)
        for name in _editable_show_ids()
    )


def _without_old_show(ids: ExternalIds, sent: ExternalIdsInput) -> ExternalIds:
    """`ids` without the old show's ids the edit does not send: a kept old imdb would let providers find it again."""
    return updated(ids, {name: None for name in _match_ids() if name not in sent})


def _kind_tags(old: ExternalIds, sent: ExternalIdsInput) -> dict[str, str | None]:
    """The kind tags after the edit: each sent one, else unknown for a new kind-scoped id, else unchanged."""
    tags: dict[str, str | None] = {}
    for id_key, tag in kind_scoped_keys():
        if tag in sent:
            tags[tag] = sent[tag]
        elif id_key in sent and sent[id_key] != old.get(id_key):
            tags[tag] = None
    return tags


def edited_ids(old: ExternalIds, sent: ExternalIdsInput) -> tuple[ExternalIds, bool]:
    """The ids after an operator edit that sends `sent`: each id sent (null included) replaces the stored one, an id
    left out is kept, and an edit naming another show also drops the old show's ids it does not send. Returns the
    ids and whether the show changed."""
    changed = _edit_names_another_show(old, sent)
    ids = _without_old_show(old, sent) if changed else old
    overlay = {name: sent[name] for name in _editable_ids() if name in sent}
    return updated(ids, {**_kind_tags(old, sent), **overlay}), changed


def _contradicts(old: ExternalIds, sent: ExternalIds) -> bool:
    """A show id both sides hold differs (1399 against 999 for one provider). An id only one side holds is no evidence:
    another provider's record often lacks the ids the job already has."""
    return any(old.get(n) is not None and sent.get(n) is not None and old.get(n) != sent.get(n) for n in _show_ids())


def accepted_ids(old: ExternalIds, sent: ExternalIds) -> tuple[ExternalIds, bool]:
    """The ids after accepting a candidate whose record states `sent`, and whether the show changed. Ids already
    stored stay and `sent` fills the blanks. Only a record contradicting a stored show id names another show: its
    show ids then replace the stored ones (the other ids stay)."""
    if _contradicts(old, sent):
        return _replaced(old, sent), True
    return {**sent, **old}, False
