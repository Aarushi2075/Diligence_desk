"""DynamoDB implementation of KVTable (one on-demand table with string pk and sk)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from adapters.kv import All_, Any_, Condition, ConditionFailed, Item, TxPut
from common.settings import REGION

_COMPARISONS = {"eq": "=", "lt": "<"}


def _to_python(value: Any) -> Any:
    """boto3 returns every number as Decimal."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else str(value)
    if isinstance(value, dict):
        return {k: _to_python(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_python(v) for v in value]
    return value


def _condition_arguments(condition: Condition | None) -> dict[str, Any]:
    if condition is None:
        return {}
    names: dict[str, str] = {}
    values: dict[str, Any] = {}

    def expression(c: Condition) -> str:
        if isinstance(c, All_):
            return "(" + " AND ".join(expression(x) for x in c.items) + ")"
        if isinstance(c, Any_):
            return "(" + " OR ".join(expression(x) for x in c.items) + ")"
        name = f"#n{len(names)}"
        names[name] = c.attr
        if c.op == "not_exists":
            return f"attribute_not_exists({name})"
        value = f":v{len(values)}"
        values[value] = c.value
        return f"{name} {_COMPARISONS[c.op]} {value}"

    arguments: dict[str, Any] = {"ConditionExpression": expression(condition), "ExpressionAttributeNames": names}
    if values:
        arguments["ExpressionAttributeValues"] = values
    return arguments


class DynamoKV:
    def __init__(self, table_name: str, resource: Any = None) -> None:
        resource = resource or boto3.resource("dynamodb", region_name=REGION)
        # The resource's client converts Python types and, unlike a Table resource, is safe to share between threads.
        self._client = resource.meta.client
        self._table = table_name

    @contextmanager
    def _conditional(self) -> Iterator[None]:
        try:
            yield
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("ConditionalCheckFailedException", "TransactionCanceledException"):
                raise ConditionFailed("condition failed") from exc
            raise

    def get(self, pk: str, sk: str) -> Item | None:
        response = self._client.get_item(TableName=self._table, Key={"pk": pk, "sk": sk}, ConsistentRead=True)
        return _to_python(response.get("Item"))

    def put(self, item: Item, condition: Condition | None = None) -> None:
        with self._conditional():
            self._client.put_item(TableName=self._table, Item=item, **_condition_arguments(condition))

    def delete(self, pk: str, sk: str) -> None:
        self._client.delete_item(TableName=self._table, Key={"pk": pk, "sk": sk})

    def query(
        self,
        pk: str,
        sk_prefix: str = "",
        *,
        limit: int | None = None,
        start_after: str | None = None,
        reverse: bool = False,
    ) -> list[Item]:
        condition = Key("pk").eq(pk)
        if sk_prefix:
            condition &= Key("sk").begins_with(sk_prefix)
        arguments: dict[str, Any] = {
            "TableName": self._table,
            "KeyConditionExpression": condition,
            "ScanIndexForward": not reverse,
            "ConsistentRead": True,
        }
        if start_after is not None:
            arguments["ExclusiveStartKey"] = {"pk": pk, "sk": start_after}
        items: list[Item] = []
        while True:
            if limit is not None:
                arguments["Limit"] = limit - len(items)
            response = self._client.query(**arguments)
            items += [_to_python(i) for i in response["Items"]]
            next_key = response.get("LastEvaluatedKey")
            if not next_key or (limit is not None and len(items) >= limit):
                return items
            arguments["ExclusiveStartKey"] = next_key

    def transact(self, puts: Sequence[TxPut]) -> None:
        with self._conditional():
            self._client.transact_write_items(
                TransactItems=[
                    {"Put": {"TableName": self._table, "Item": p.item, **_condition_arguments(p.condition)}}
                    for p in puts
                ]
            )
