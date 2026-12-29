"""Shared in-memory fake `AsyncSession` for router tests.

Routes mostly do `select(Model).where(col(Model.id) == X)` then `scalar_one_or_none()`,
sometimes `select(Model.id, Model.field)` with `.all()`. This fake keys rows by
`(table_name, id)` and matches `where(col(Field) == value)` clauses recorded on
the SQLAlchemy `Select` AST. It also evaluates `.is_(None)` / `.is_not(None)`
(and `== False` style boolean constants), `startswith(...)`, `.not_in(...)`,
`or_(...)`, `.limit(n)`, and `func.count()` with an optional `group_by(...)`, so
routes can push those filters into SQL instead of scanning whole tables in
Python. A Core `delete(Model).where(col(Model.id).in_(select(...)))` removes the
rows the inner select matches and reports them as `rowcount`.
"""

from __future__ import annotations

import re
from typing import Any
from unittest.mock import MagicMock

from sqlalchemy.sql import Delete, Select, Update, operators
from sqlalchemy.sql.elements import BinaryExpression, BooleanClauseList, False_, Grouping, Null, True_
from sqlalchemy.sql.selectable import ScalarSelect
from sqlalchemy.sql.functions import count as _count_fn


def _all_filters(stmt: Select) -> list[BinaryExpression]:
    out: list[BinaryExpression] = []
    crit = stmt.whereclause
    if crit is None:
        return out
    if hasattr(crit, "clauses") and getattr(crit, "operator", None) is not operators.or_:
        out.extend(crit.clauses)
    else:
        out.append(crit)
    return out


def _extract_values(right: Any) -> list[Any] | None:
    """Pull the literal value(s) from the right side of a comparison clause.

    Handles ordinary `BindParameter` (``==``) and `BindParameterClauseList`
    used by ``in_(...)``, plus the NULL / TRUE / FALSE constants that
    ``.is_(None)`` and ``== False`` compile to.
    """
    if isinstance(right, Null):
        return [None]
    if isinstance(right, True_):
        return [True]
    if isinstance(right, False_):
        return [False]
    if hasattr(right, "value") and not hasattr(right, "clauses"):
        return [right.value]
    clauses = getattr(right, "clauses", None)
    if clauses is not None:
        return [c.value for c in clauses if hasattr(c, "value")]
    element = getattr(right, "element", None)
    if element is not None and hasattr(element, "clauses"):
        return [c.value for c in element.clauses if hasattr(c, "value")]
    return None


def _unescape_like(pattern: str, escape: str | None) -> str:
    """Undo `startswith(..., autoescape=True)`: drop each escape character."""
    if not escape:
        return pattern
    return re.sub(re.escape(escape) + "(.)", r"\1", pattern)


def _matches(row: Any, filters: list[BinaryExpression]) -> bool:
    for clause in filters:
        if isinstance(clause, Grouping):
            clause = clause.element  # type: ignore[assignment]
        if isinstance(clause, BooleanClauseList) and clause.operator is operators.or_:
            if not any(_matches(row, [c]) for c in clause.clauses):  # type: ignore[list-item]
                return False
            continue
        col_name = getattr(getattr(clause, "left", None), "name", None)
        if col_name is None:
            return False
        right = getattr(clause, "right", None)
        op_name = getattr(clause, "operator", None)
        op_repr = getattr(op_name, "__name__", "") if op_name else ""
        actual = getattr(row, col_name, None)
        if op_repr == "in_op":
            # `in_(...)` collapses the list into a single BindParameter whose
            # `.value` is the list itself.
            collection = getattr(right, "value", None)
            if not isinstance(collection, (list, tuple, set)):
                return False
            if actual not in collection:
                return False
        elif op_repr == "not_in_op":
            collection = getattr(right, "value", None)
            if not isinstance(collection, (list, tuple, set)) or actual in collection:
                return False
        elif op_repr in ("is_", "is_not"):
            values = _extract_values(right)
            if values is None or (actual is values[0]) != (op_repr == "is_"):
                return False
        elif op_repr == "startswith_op":
            values = _extract_values(right)
            prefix = _unescape_like(values[0], clause.modifiers.get("escape")) if values else None
            if not isinstance(actual, str) or prefix is None or not actual.startswith(prefix):
                return False
        elif op_repr == "lt":
            values = _extract_values(right)
            if values is None or actual is None:
                return False
            try:
                if not (actual < values[0]):
                    return False
            except TypeError:
                return False
        elif op_repr == "gt":
            values = _extract_values(right)
            if values is None or actual is None:
                return False
            try:
                if not (actual > values[0]):
                    return False
            except TypeError:
                return False
        else:
            values = _extract_values(right)
            if values is None or actual != values[0]:
                return False
    return True


def _table_for_stmt(stmt: Select) -> str | None:
    froms = stmt.get_final_froms()
    if froms:
        first = froms[0]
        name = getattr(first, "name", None)
        if isinstance(name, str):
            return name
    for c in stmt.selected_columns:
        tbl = getattr(c, "table", None)
        if tbl is not None:
            return tbl.name
    return None


def _apply_order(rows: list[Any], stmt: Select) -> list[Any]:
    """Honour `order_by(col(...).desc(), col(...))` the way Postgres would,
    applying the clauses from least to most significant so Python's stable
    sort yields the composite order. `None` sorts first ascending (last
    descending), which keeps unset timestamps out of a real row's way."""
    clauses = list(stmt._order_by_clauses)
    for clause in reversed(clauses):
        element = getattr(clause, "element", clause)
        name = getattr(element, "name", None)
        if name is None:
            continue
        descending = getattr(getattr(clause, "modifier", None), "__name__", "") == "desc_op"

        def key(row: Any, _name: str = name) -> tuple[int, Any]:
            value = getattr(row, _name, None)
            return (0, 0) if value is None else (1, value)

        try:
            rows = sorted(rows, key=key, reverse=descending)
        except TypeError:
            # Mixed, incomparable values: keep insertion order like before.
            return rows
    return rows


class _Result:
    def __init__(self, rows: list[Any], scalar_columns: list[str] | None = None) -> None:
        self.rows = rows
        self.scalar_columns = scalar_columns
        self.rowcount = len(rows)

    def scalar_one_or_none(self) -> Any | None:
        if not self.rows:
            return None
        return self.rows[0]

    def scalar_one(self) -> Any:
        return self.rows[0]

    def scalars(self) -> "_Scalars":
        return _Scalars(self.rows)

    def first(self) -> Any | None:
        return self.rows[0] if self.rows else None

    def all(self) -> list[Any]:
        if self.scalar_columns:
            named = []
            for r in self.rows:
                t = MagicMock()
                for c in self.scalar_columns:
                    setattr(t, c, getattr(r, c, None))
                named.append(t)
            return named
        return self.rows


class _Scalars:
    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows

    def all(self) -> list[Any]:
        return self.rows

    def first(self) -> Any | None:
        return self.rows[0] if self.rows else None


class FakeSession:
    """In-memory async session keyed by (table_name, id).

    Test fixtures push rows into `self.rows[table_name] = [obj, ...]` ahead of
    time; the fake matches `select`/`where`/`order_by` against those rows
    using attribute equality.
    """

    def __init__(self) -> None:
        self.rows: dict[str, list[Any]] = {}
        self.committed = 0
        self.deleted: list[Any] = []
        self.added: list[Any] = []
        self.flushed = 0
        self.commit_raises: Exception | None = None
        # `expire_all()` is a no-op here (this fake has no identity map to
        # expire), but a real AsyncSession's IS meaningful: a
        # test that can't model the staleness itself can still assert this
        # was called, and ordered before the fresh re-select, via
        # `expire_all_calls` / `call_log`.
        self.expire_all_calls = 0
        self.call_log: list[str] = []
        # Tables selected `FOR UPDATE`, in order (routers lock the job row
        # before its tracks). The fake takes no real lock.
        self.locked: list[str] = []

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        # Auto-extend the relevant table so subsequent reads see the new row.
        # Idempotent by identity (mirrors SQLAlchemy's identity map): re-adding
        # an object already tracked here — e.g. a resolver re-querying then
        # re-adding tracks a caller just added_all'd — must not duplicate the
        # row a later select() would return.
        tbl = obj.__class__.__tablename__
        bucket = self.rows.setdefault(tbl, [])
        if not any(r is obj for r in bucket):
            bucket.append(obj)

    def add_all(self, objs: list[Any]) -> None:
        for o in objs:
            self.add(o)

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)
        tbl = obj.__class__.__tablename__
        self.rows.setdefault(tbl, [])
        self.rows[tbl] = [r for r in self.rows[tbl] if r is not obj]

    async def commit(self) -> None:
        self.call_log.append("commit")
        if self.commit_raises is not None:
            raise self.commit_raises
        self.committed += 1

    async def rollback(self) -> None:
        self.call_log.append("rollback")
        return None

    async def flush(self) -> None:
        self.flushed += 1

    async def refresh(self, _obj: Any) -> None:
        return None

    def expire_all(self) -> None:
        """No real identity map here to expire -- this fake's rows are live
        object references, always "fresh". Recorded so a test that can't
        model the staleness `expire_all()` fixes for a real session can
        still assert it was called, and ordered before the next re-select."""
        self.expire_all_calls += 1
        self.call_log.append("expire_all")

    async def _execute_delete(self, stmt: Delete) -> _Result:
        """Core DELETE of `id IN (select ...)`: drop the rows the inner
        select returns; the result's rowcount is how many went."""
        clause = stmt.whereclause
        assert isinstance(clause, BinaryExpression) and isinstance(clause.right, ScalarSelect)
        doomed = (await self.execute(clause.right.element)).rows
        table = stmt.table.name  # type: ignore[attr-defined]
        self.rows[table] = [r for r in self.rows.get(table, []) if not any(r is d for d in doomed)]
        return _Result(doomed)

    async def execute(self, stmt: Any) -> _Result:
        self.call_log.append("execute")
        if isinstance(stmt, Update):
            # Core UPDATE: apply the literal values to every matching row.
            filters = _all_filters(stmt)  # type: ignore[arg-type]
            for row in self.rows.get(stmt.table.name, []):  # type: ignore[attr-defined]
                if _matches(row, filters):
                    for column, value in stmt._values.items():  # type: ignore[union-attr]
                        setattr(row, column.key if hasattr(column, "key") else str(column), value.value)
            return _Result([])
        if isinstance(stmt, Delete):
            return await self._execute_delete(stmt)
        if not isinstance(stmt, Select):
            return _Result([])

        table = _table_for_stmt(stmt)
        if stmt._for_update_arg is not None and table:
            self.locked.append(table)
        rows = list(self.rows.get(table, [])) if table else []
        filters = _all_filters(stmt)
        rows = [r for r in rows if _matches(r, filters)]
        rows = _apply_order(rows, stmt)

        # `select(func.count())` -> one int; `select(Model.a, func.count())
        # .group_by(Model.a)` -> (a, n) tuples, group columns first. Counted
        # before limit/offset, which a count query never carries.
        if any(isinstance(c, _count_fn) for c in stmt.selected_columns):
            group_names = [g.name for g in stmt._group_by_clauses]  # type: ignore[attr-defined]
            if not group_names:
                return _Result([len(rows)])
            groups: dict[tuple[Any, ...], int] = {}
            for r in rows:
                key = tuple(getattr(r, n, None) for n in group_names)
                groups[key] = groups.get(key, 0) + 1
            return _Result([(*k, n) for k, n in groups.items()])

        if stmt._offset is not None:
            rows = rows[stmt._offset :]
        if stmt._limit is not None:
            rows = rows[: stmt._limit]

        # Heuristic: `select(Model)` exposes >=5 columns (every model field);
        # `select(Model.id, Model.name)` has 1-3. Treat the small case as a
        # column projection so `.all()` returns row-tuples with named attrs.
        col_names = [c.name for c in stmt.selected_columns]
        scalar_cols = col_names if 0 < len(col_names) < 5 else None
        return _Result(rows, scalar_columns=scalar_cols)
