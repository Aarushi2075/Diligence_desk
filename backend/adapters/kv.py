"""Single-table key-value contract shared by the SQLite and DynamoDB adapters.

Items are plain dicts with string `pk` and `sk` plus JSON-compatible values. Money and other decimals are stored as
strings and floats are never stored, so both backends return exactly what was written.

Both backends evaluate conditions atomically with the write:
    Cond("pk", "not_exists")                 # the item must not exist
    Cond("version", "eq", 3)                 # optimistic concurrency
    Any_(Cond("lease_until", "not_exists"), Cond("lease_until", "lt", now))
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

Item = dict[str, Any]


@dataclass(frozen=True)
class Cond:
    """A comparison with a missing attribute is false, as in DynamoDB."""

    attr: str
    op: Literal["not_exists", "eq", "lt"]
    value: Any = None


@dataclass(frozen=True, init=False)
class All_:
    items: tuple[Condition, ...]

    def __init__(self, *items: Condition) -> None:
        object.__setattr__(self, "items", items)


@dataclass(frozen=True, init=False)
class Any_:
    items: tuple[Condition, ...]

    def __init__(self, *items: Condition) -> None:
        object.__setattr__(self, "items", items)


Condition = Cond | All_ | Any_


@dataclass(frozen=True)
class TxPut:
    item: Item
    condition: Condition | None = None


class ConditionFailed(Exception):
    """A conditional write or transaction was rejected."""


class KVTable(Protocol):
    def get(self, pk: str, sk: str) -> Item | None: ...

    def put(self, item: Item, condition: Condition | None = None) -> None: ...

    def delete(self, pk: str, sk: str) -> None: ...

    def query(
        self,
        pk: str,
        sk_prefix: str = "",
        *,
        limit: int | None = None,
        start_after: str | None = None,
        reverse: bool = False,
    ) -> list[Item]: ...

    def transact(self, puts: Sequence[TxPut]) -> None:
        """Write every item, or none if any condition fails."""
        ...
