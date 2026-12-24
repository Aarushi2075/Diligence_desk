"""Owner-scoped repository over the KV table and blob store.

Every key is derived from the verified owner `sub`, and no method accepts a raw key for a case record. A record that
belongs to another owner therefore cannot be read; it surfaces as NotFound (HTTP 404).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable
from itertools import batched
from typing import Any

from adapters.blobs import BlobStore
from adapters.kv import All_, Any_, Cond, ConditionFailed, Item, KVTable, TxPut
from common.logs import get_logger
from diligence.config_loader import PaidRuns
from diligence.models import Disposition, Gate, RunStatus, new_id, now_epoch, now_iso, utc_day

log = get_logger(__name__)

_ID = re.compile(r"^[a-z]{2,8}_[0-9a-f]{20}$")
_EVIDENCE_ID = re.compile(r"^E[0-9a-f]{12}$")
_BLOB_KINDS = ("raw", "derived", "manifests", "masks", "masked", "model", "reports")
_SYSTEM = "SYSTEM#LEASES"
_NEW = Cond("pk", "not_exists")
_TRANSACTION_SIZE = 25
_WINDOW_MS = 61_000  # one minute plus a second of slack
_CLOCK_SKEW_MS = 5_000


class NotFound(Exception):
    pass


class _Refused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class Conflict(_Refused):
    pass


class LimitExceeded(_Refused):
    pass


def _check_id(value: str, kind: str) -> None:
    if not _ID.match(value):
        raise NotFound(f"unknown {kind}")


def _strip(item: Item) -> Item:
    return {k: v for k, v in item.items() if k not in ("pk", "sk")}


class Repo:
    def __init__(self, kv: KVTable, blobs: BlobStore) -> None:
        self.kv = kv
        self.blobs = blobs

    # ---- keys -------------------------------------------------------------------------------
    @staticmethod
    def case_pk(owner: str, case_id: str) -> str:
        return f"USER#{owner}#CASE#{case_id}"

    @staticmethod
    def _user_pk(owner: str) -> str:
        return f"USER#{owner}"

    @staticmethod
    def prefix(kind: str, owner: str, case_id: str, *rest: str) -> str:
        """Blob key for one case. `kind` is the data class that IAM scopes (see adapters.blobs)."""
        if kind not in _BLOB_KINDS:
            raise ValueError(f"unknown blob kind {kind!r}")
        return "/".join([kind, owner, case_id, *rest])

    def _get(self, owner: str, case_id: str, sk: str, kind: str) -> Item:
        item = self.kv.get(self.case_pk(owner, case_id), sk)
        if not item:
            raise NotFound(f"unknown {kind}")
        return item

    def _list(self, owner: str, case_id: str, sk_prefix: str) -> list[Item]:
        return [_strip(i) for i in self.kv.query(self.case_pk(owner, case_id), sk_prefix)]

    # ---- audit events -----------------------------------------------------------------------
    def _event(self, owner: str, case_id: str, event: str, actor: str, data: Item, run_id: str | None) -> Item:
        ts = now_iso()
        return {
            "pk": self.case_pk(owner, case_id),
            "sk": f"EVENT#{ts}#{uuid.uuid4().hex[:12]}",
            "type": event,
            "actor": actor,
            "at": ts,
            "run_id": run_id,
            "data": data,
        }

    def append_event(
        self, owner: str, case_id: str, event: str, actor: str, data: Item | None = None, run_id: str | None = None
    ) -> None:
        self.kv.put(self._event(owner, case_id, event, actor, data or {}, run_id), _NEW)
        log.info("audit.append", event_type=event, actor_kind=actor.split(":")[0])

    def list_events(
        self,
        owner: str,
        case_id: str,
        limit: int = 50,
        cursor: str | None = None,
        run_id: str | None = None,
        newest_first: bool = False,
    ) -> tuple[list[Item], str | None]:
        """One page of events and the cursor of the next. With `run_id`, only that run's events and case-level ones."""
        items = self.kv.query(
            self.case_pk(owner, case_id), "EVENT#", limit=limit + 1, start_after=cursor, reverse=newest_first
        )
        if run_id:
            items = [i for i in items if i["run_id"] in (run_id, None)]
        next_cursor = items[limit - 1]["sk"] if len(items) > limit else None
        return [{**_strip(i), "id": i["sk"]} for i in items[:limit]], next_cursor

    # ---- cases ------------------------------------------------------------------------------
    def create_case(self, owner: str, name: str, actor: str) -> Item:
        case_id = new_id("case")
        ts = now_iso()
        meta = {
            "pk": self.case_pk(owner, case_id),
            "sk": "META",
            "case_id": case_id,
            "name": name,
            "created_at": ts,
            "updated_at": ts,
            "version": 1,
        }
        summary = {
            "pk": self._user_pk(owner),
            "sk": f"CASE#{case_id}",
            "case_id": case_id,
            "name": name,
            "created_at": ts,
            "latest_run_id": None,
            "latest_status": None,
            "latest_gate": None,
            "latest_disposition": None,
        }
        event = self._event(owner, case_id, "CASE_CREATED", actor, {}, None)
        self.kv.transact([TxPut(item, _NEW) for item in (meta, summary, event)])
        return _strip(summary)

    def list_cases(self, owner: str) -> list[Item]:
        items = [_strip(i) for i in self.kv.query(self._user_pk(owner), "CASE#")]
        return sorted(items, key=lambda i: i["created_at"], reverse=True)

    def get_case(self, owner: str, case_id: str) -> Item:
        _check_id(case_id, "case")
        return self._get(owner, case_id, "META", "case")

    def update_summary(self, owner: str, case_id: str, **fields: Any) -> None:
        item = self.kv.get(self._user_pk(owner), f"CASE#{case_id}")
        if item:
            self.kv.put({**item, **fields})

    # ---- uploads and documents ----------------------------------------------------------------
    def put_upload(self, owner: str, case_id: str, upload: Item) -> None:
        self.kv.put({"pk": self.case_pk(owner, case_id), "sk": f"UPLOAD#{upload['upload_id']}", **upload}, _NEW)

    def get_upload(self, owner: str, case_id: str, upload_id: str) -> Item:
        _check_id(upload_id, "upload")
        return self._get(owner, case_id, f"UPLOAD#{upload_id}", "upload")

    def complete_upload(self, upload: Item) -> None:
        self.kv.put({**upload, "status": "COMPLETED", "completed_at": now_iso()})

    def put_doc(self, owner: str, case_id: str, doc: Item) -> None:
        self.kv.put({"pk": self.case_pk(owner, case_id), "sk": f"DOC#{doc['doc_key']}", **doc})

    def get_doc(self, owner: str, case_id: str, doc_key: str) -> Item:
        return self._get(owner, case_id, f"DOC#{doc_key}", "document")

    def list_docs(self, owner: str, case_id: str) -> list[Item]:
        return self._list(owner, case_id, "DOC#")

    def put_inventory(self, owner: str, case_id: str, inventory: Item) -> None:
        self.kv.put({"pk": self.case_pk(owner, case_id), "sk": "INVENTORY", **inventory})

    def get_inventory(self, owner: str, case_id: str) -> Item | None:
        item = self.kv.get(self.case_pk(owner, case_id), "INVENTORY")
        return _strip(item) if item else None

    # ---- runs ---------------------------------------------------------------------------------
    def find_idempotent_run(self, owner: str, case_id: str, key: str) -> Item | None:
        item = self.kv.get(self.case_pk(owner, case_id), f"IDEMP#{key}")
        return self.get_run(owner, case_id, item["run_id"]) if item else None

    def create_run(
        self,
        owner: str,
        case_id: str,
        *,
        idem_key: str,
        run: Item,
        actor: str,
        lease_seconds: int,
        max_concurrent: int,
        daily_limits: PaidRuns | None,
    ) -> Item:
        """Reserve a run in one transaction: idempotency record, run, case lease, concurrency slot, audit event and,
        when `daily_limits` is set (paid runs), the daily counters. Returns the run already started with
        `idem_key`, if there is one."""
        existing = self.find_idempotent_run(owner, case_id, idem_key)
        if existing:
            return existing
        case = self.get_case(owner, case_id)
        now = now_epoch()
        if case.get("active_run_id") and case["active_run_until"] >= now:
            raise Conflict("RUN_ACTIVE", "This case already has an active run.")
        pk, run_id, until = self.case_pk(owner, case_id), run["run_id"], now + lease_seconds
        leased_case = {
            **case,
            "active_run_id": run_id,
            "active_run_until": until,
            "updated_at": now_iso(),
            "version": case["version"] + 1,
        }
        puts = [
            TxPut({"pk": pk, "sk": f"IDEMP#{idem_key}", "run_id": run_id, "at": now_iso()}, _NEW),
            TxPut(leased_case, Cond("version", "eq", case["version"])),
            TxPut(self._event(owner, case_id, "RUN_QUEUED", actor, {"model_mode": run["model_mode"]}, run_id), _NEW),
        ]
        if daily_limits:
            yours = "You have used all of your checks for today. The count restarts at midnight UTC."
            shared = "All checks for today are used up. The count restarts at midnight UTC."
            puts.append(self._count_paid_run(self._user_pk(owner), daily_limits.per_person, yours))
            puts.append(self._count_paid_run(_SYSTEM, daily_limits.everyone, shared))
        for slot in range(max_concurrent):
            run_item = {"pk": pk, "sk": f"RUN#{run_id}", **run, "slot": slot, "lease_until": until, "version": 1}
            slot_item = {
                "pk": _SYSTEM,
                "sk": f"SLOT#{slot}",
                "run_id": run_id,
                "owner_case": pk,
                "lease_until": until,
            }
            slot_is_free = Any_(Cond("lease_until", "not_exists"), Cond("lease_until", "lt", now))
            try:
                self.kv.transact([*puts, TxPut(run_item, _NEW), TxPut(slot_item, slot_is_free)])
            except ConditionFailed as exc:
                # Tell a busy slot (try the next one) from a lost race on the idempotency key or the case.
                existing = self.find_idempotent_run(owner, case_id, idem_key)
                if existing:
                    return existing
                if self.get_case(owner, case_id)["version"] != case["version"]:
                    raise Conflict("RUN_ACTIVE", "This case changed concurrently; retry.") from exc
            else:
                log.info("run.reserved", slot=slot, paid=daily_limits is not None)
                return _strip(run_item)
        raise LimitExceeded("CONCURRENCY_LIMIT", "Too many analyses are running; try again shortly.")

    def _count_paid_run(self, pk: str, limit: int, message: str) -> TxPut:
        sk = f"QUOTA#{utc_day()}"
        count = (self.kv.get(pk, sk) or {"count": 0})["count"]
        if count >= limit:
            raise LimitExceeded("DAILY_LIMIT", message)
        return TxPut({"pk": pk, "sk": sk, "count": count + 1}, Any_(_NEW, Cond("count", "eq", count)))

    def get_run(self, owner: str, case_id: str, run_id: str) -> Item:
        _check_id(run_id, "run")
        return self._get(owner, case_id, f"RUN#{run_id}", "run")

    def list_runs(self, owner: str, case_id: str) -> list[Item]:
        items = self.kv.query(self.case_pk(owner, case_id), "RUN#")
        runs = [_strip(i) for i in items if i["sk"].count("#") == 1]  # findings and evidence share the prefix
        return sorted(runs, key=lambda r: r["created_at"], reverse=True)

    def claim_run(self, owner: str, case_id: str, run_id: str, worker_token: str, lease_seconds: int) -> Item | None:
        """Take a QUEUED run for this worker. Returns None if it is already claimed or finished."""
        run = self.get_run(owner, case_id, run_id)
        if run["status"] != RunStatus.QUEUED:
            return None
        try:
            return self.update_run(
                run,
                status=RunStatus.RUNNING,
                worker_token=worker_token,
                lease_until=now_epoch() + lease_seconds,
                started_at=now_iso(),
            )
        except Conflict:
            return None

    def update_run(self, run: Item, **fields: Any) -> Item:
        """Version-checked update; a run claimed by a worker changes only while that worker still holds it."""
        new = {**run, **fields, "version": run["version"] + 1}
        unchanged: Cond | All_ = Cond("version", "eq", run["version"])
        if run.get("worker_token"):
            unchanged = All_(unchanged, Cond("worker_token", "eq", run["worker_token"]))
        try:
            self.kv.put(new, unchanged)
        except ConditionFailed as exc:
            raise Conflict("STALE_WRITE", "Run changed concurrently.") from exc
        return new

    def release_run(self, owner: str, case_id: str, run: Item) -> None:
        """Free the case lease and the concurrency slot, unless a newer run already holds them."""
        case = self.kv.get(self.case_pk(owner, case_id), "META")
        if case and case.get("active_run_id") == run["run_id"]:
            released = {**case, "active_run_id": None, "active_run_until": 0, "version": case["version"] + 1}
            try:
                self.kv.put(released, Cond("version", "eq", case["version"]))
            except ConditionFailed:
                log.warning("run.release.meta_conflict")
        try:
            self.kv.put(
                {"pk": _SYSTEM, "sk": f"SLOT#{run['slot']}", "lease_until": 0}, Cond("run_id", "eq", run["run_id"])
            )
        except ConditionFailed:
            log.info("run.release.slot_already_reused")

    def interrupt_if_expired(self, owner: str, case_id: str, run: Item) -> Item:
        """End a run whose worker stopped before finishing: its lease has expired but it still looks active."""
        active = (RunStatus.QUEUED, RunStatus.RUNNING)
        if run["status"] not in active or run["lease_until"] >= now_epoch():
            return run
        run_id = run["run_id"]
        current = self.get_run(owner, case_id, run_id)
        if current["status"] not in active:
            return current
        try:
            ended = self.update_run(
                current,
                worker_token=None,
                status=RunStatus.INCOMPLETE,
                abort_reason="INTERRUPTED",
                gate=current.get("gate") or Gate.FLAG,
                finished_at=now_iso(),
            )
        except Conflict:
            return self.get_run(owner, case_id, run_id)
        self.release_run(owner, case_id, ended)
        self.append_event(owner, case_id, "RUN_INTERRUPTED", "system:api", {}, run_id)
        self.update_summary(owner, case_id, latest_status=RunStatus.INCOMPLETE)
        log.warning("run.interrupted", run_id=run_id)
        return ended

    def reserve_model_call(self, now_ms: int, per_minute: int) -> int:
        """Take one model call from the account-wide allowance: `per_minute` calls per one-minute window, shared by
        all concurrent runs. A window opens with its first call; the next call after it ends opens a new one.
        Returns 0 when taken, otherwise the milliseconds to wait before asking again."""
        for _ in range(5):
            window = self.kv.get(_SYSTEM, "MODEL_CALLS")
            opened, used, version = (window["opened_ms"], window["used"], window["version"]) if window else (0, 0, 0)
            if not opened - _CLOCK_SKEW_MS <= now_ms < opened + _WINDOW_MS:
                opened, used = now_ms, 0
            if used >= per_minute:
                return opened + _WINDOW_MS - now_ms
            item = {
                "pk": _SYSTEM,
                "sk": "MODEL_CALLS",
                "opened_ms": opened,
                "used": used + 1,
                "version": version + 1,
            }
            try:
                self.kv.put(item, Cond("version", "eq", version) if window else _NEW)
                return 0
            except ConditionFailed:
                continue  # another run took one at the same moment
        return 1_000

    # ---- results ------------------------------------------------------------------------------
    def put_many(self, items: Iterable[Item]) -> None:
        for batch in batched(items, _TRANSACTION_SIZE):
            self.kv.transact([TxPut(item, _NEW) for item in batch])

    def finding_item(self, owner: str, case_id: str, run_id: str, finding: Item) -> Item:
        return {"pk": self.case_pk(owner, case_id), "sk": f"RUN#{run_id}#FINDING#{finding['finding_id']}", **finding}

    def evidence_item(self, owner: str, case_id: str, run_id: str, evidence: Item) -> Item:
        return {"pk": self.case_pk(owner, case_id), "sk": f"RUN#{run_id}#EVIDENCE#{evidence['eid']}", **evidence}

    def review_item(self, owner: str, case_id: str, review: Item) -> Item:
        return {"pk": self.case_pk(owner, case_id), "sk": f"REVIEW#{review['review_id']}", **review}

    def list_findings(self, owner: str, case_id: str, run_id: str) -> list[Item]:
        return self._list(owner, case_id, f"RUN#{run_id}#FINDING#")

    def list_evidence(self, owner: str, case_id: str, run_id: str) -> list[Item]:
        return self._list(owner, case_id, f"RUN#{run_id}#EVIDENCE#")

    def get_evidence(self, owner: str, case_id: str, run_id: str, eid: str) -> Item:
        if not _EVIDENCE_ID.match(eid):
            raise NotFound("unknown evidence")
        return _strip(self._get(owner, case_id, f"RUN#{run_id}#EVIDENCE#{eid}", "evidence"))

    # ---- human decisions ----------------------------------------------------------------------
    def list_reviews(self, owner: str, case_id: str, run_id: str | None = None) -> list[Item]:
        return [r for r in self._list(owner, case_id, "REVIEW#") if run_id in (None, r["run_id"])]

    def decide_review(
        self,
        owner: str,
        case_id: str,
        review_id: str,
        *,
        expected_version: int,
        action: str,
        reason: str,
        actor: str,
        new_status: str,
    ) -> Item:
        _check_id(review_id, "review")
        review = self._get(owner, case_id, f"REVIEW#{review_id}", "review")
        entry = {
            "action": action,
            "reason": reason,
            "actor": actor,
            "at": now_iso(),
            "from_status": review["status"],
            "to_status": new_status,
        }
        decided = {**review, "status": new_status, "history": [*review["history"], entry], "updated_at": entry["at"]}
        data = {"review_id": review_id, "action": action, "to_status": new_status, "rule_ids": review["rule_ids"]}
        event = self._event(owner, case_id, "REVIEW_DECISION", actor, data, review["run_id"])
        stale = Conflict("STALE_REVIEW", "This review was updated by someone else; reload it.")
        return self._save_decision(decided, expected_version, event, stale)

    def set_disposition(
        self,
        owner: str,
        case_id: str,
        run: Item,
        *,
        expected_version: int,
        disposition: str,
        reason: str,
        actor: str,
    ) -> Item:
        previous = run.get("disposition", Disposition.PENDING)
        entry = {
            "disposition": disposition,
            "reason": reason,
            "actor": actor,
            "at": now_iso(),
            "previous": previous,
        }
        decided = {
            **run,
            "disposition": disposition,
            "disposition_history": [*run.get("disposition_history", []), entry],
        }
        data = {"disposition": disposition, "previous": previous}
        event = self._event(owner, case_id, "DISPOSITION_SET", actor, data, run["run_id"])
        stale = Conflict("STALE_RUN", "The run changed; reload it.")
        return self._save_decision(decided, expected_version, event, stale)

    def _save_decision(self, record: Item, expected_version: int, event: Item, stale: Conflict) -> Item:
        """Write a decision and its audit event together, only if the analyst saw the current version."""
        if record["version"] != expected_version:
            raise stale
        saved = {**record, "version": expected_version + 1}
        try:
            self.kv.transact([TxPut(saved, Cond("version", "eq", expected_version)), TxPut(event, _NEW)])
        except ConditionFailed as exc:
            raise stale from exc
        return _strip(saved)

    # ---- JSON blobs ---------------------------------------------------------------------------
    def put_json(self, key: str, value: Any) -> None:
        self.blobs.put(key, json.dumps(value, default=str, separators=(",", ":")).encode(), "application/json")

    def get_json(self, key: str) -> Any:
        return json.loads(self.blobs.get(key))
