"""SQLite implementation of KVTable for local development and tests."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from adapters.kv import All_, Any_, Condition, ConditionFailed, Item, TxPut


def _holds(condition: Condition | None, item: Item | None) -> bool:
    if condition is None:
        return True
    if isinstance(condition, All_):
        return all(_holds(c, item) for c in condition.items)
    if isinstance(condition, Any_):
        return any(_holds(c, item) for c in condition.items)
    if item is None or condition.attr not in item:
        return condition.op == "not_exists"
    value = item[condition.attr]
    match condition.op:
        case "eq":
            return bool(value == condition.value)
        case "lt":
            return bool(value < condition.value)
        case _:
            return False


def _contains_float(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_contains_float(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_float(v) for v in value)
    return isinstance(value, float)


def _serialise(item: Item) -> str:
    if _contains_float(item):  # DynamoDB refuses floats too
        raise TypeError("floats are not allowed in stored items; use str or int")
    return json.dumps(item, separators=(",", ":"), sort_keys=True)


class SqliteKV:
    def __init__(self, path: str | Path) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS kv (pk TEXT NOT NULL, sk TEXT NOT NULL, item TEXT NOT NULL, "
            "PRIMARY KEY (pk, sk))"
        )

    def _read(self, pk: str, sk: str) -> Item | None:
        row = self._conn.execute("SELECT item FROM kv WHERE pk=? AND sk=?", (pk, sk)).fetchone()
        return json.loads(row[0]) if row else None

    def get(self, pk: str, sk: str) -> Item | None:
        with self._lock:
            return self._read(pk, sk)

    def put(self, item: Item, condition: Condition | None = None) -> None:
        self.transact([TxPut(item, condition)])

    def delete(self, pk: str, sk: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM kv WHERE pk=? AND sk=?", (pk, sk))

    def query(
        self,
        pk: str,
        sk_prefix: str = "",
        *,
        limit: int | None = None,
        start_after: str | None = None,
        reverse: bool = False,
    ) -> list[Item]:
        sql = "SELECT item FROM kv WHERE pk=? AND substr(sk, 1, ?)=?"
        args: list[Any] = [pk, len(sk_prefix), sk_prefix]
        if start_after is not None:
            sql += " AND sk < ?" if reverse else " AND sk > ?"
            args.append(start_after)
        sql += " ORDER BY sk " + ("DESC" if reverse else "ASC")
        if limit is not None:
            sql += " LIMIT ?"
            args.append(limit)
        with self._lock:
            return [json.loads(row[0]) for row in self._conn.execute(sql, args)]

    def transact(self, puts: Sequence[TxPut]) -> None:
        keys = {(p.item["pk"], p.item["sk"]) for p in puts}
        if len(keys) != len(puts):  # DynamoDB refuses this too
            raise ValueError("a transaction may touch each item only once")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if not all(_holds(p.condition, self._read(p.item["pk"], p.item["sk"])) for p in puts):
                    raise ConditionFailed("condition failed")
                self._conn.executemany(
                    "INSERT OR REPLACE INTO kv (pk, sk, item) VALUES (?, ?, ?)",
                    [(p.item["pk"], p.item["sk"], _serialise(p.item)) for p in puts],
                )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
