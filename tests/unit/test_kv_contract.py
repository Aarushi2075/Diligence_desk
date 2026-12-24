"""Storage adapter contract: identical behaviour for SQLite (local) and DynamoDB (moto)."""

from __future__ import annotations

import boto3
import pytest
from moto import mock_aws

from adapters.dynamo_kv import DynamoKV
from adapters.kv import All_, Any_, Cond, ConditionFailed, TxPut
from adapters.sqlite_kv import SqliteKV


@pytest.fixture(params=["sqlite", "dynamodb"])
def kv(request, tmp_path):
    if request.param == "sqlite":
        yield SqliteKV(tmp_path / "t.sqlite")
        return
    with mock_aws():
        res = boto3.resource("dynamodb", region_name="ap-southeast-2")
        res.create_table(
            TableName="t",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[
                {"AttributeName": "pk", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        yield DynamoKV("t", resource=res)


def test_put_get_roundtrip_preserves_types(kv):
    item = {"pk": "P", "sk": "A", "n": 3, "s": "1.50", "l": [1, "x"], "d": {"k": 2}, "b": True}
    kv.put(item)
    assert kv.get("P", "A") == item
    assert kv.get("P", "missing") is None


def test_not_exists_condition(kv):
    kv.put({"pk": "P", "sk": "A", "v": 1}, Cond("pk", "not_exists"))
    with pytest.raises(ConditionFailed):
        kv.put({"pk": "P", "sk": "A", "v": 2}, Cond("pk", "not_exists"))
    assert kv.get("P", "A")["v"] == 1


def test_version_condition(kv):
    kv.put({"pk": "P", "sk": "A", "version": 1})
    kv.put({"pk": "P", "sk": "A", "version": 2}, Cond("version", "eq", 1))
    with pytest.raises(ConditionFailed):
        kv.put({"pk": "P", "sk": "A", "version": 3}, Cond("version", "eq", 1))


def test_or_condition_for_lease(kv):
    kv.put({"pk": "L", "sk": "S0"})
    lease = Any_(Cond("lease_until", "not_exists"), Cond("lease_until", "lt", 100))
    kv.put({"pk": "L", "sk": "S0", "lease_until": 200}, lease)
    with pytest.raises(ConditionFailed):
        kv.put({"pk": "L", "sk": "S0", "lease_until": 300}, lease)
    kv.put(
        {"pk": "L", "sk": "S0", "lease_until": 300},
        Any_(Cond("lease_until", "not_exists"), Cond("lease_until", "lt", 250)),
    )


def test_and_condition_and_comparisons(kv):
    kv.put({"pk": "P", "sk": "C", "count": 4, "version": 1})
    kv.put({"pk": "P", "sk": "C", "count": 5, "version": 2}, All_(Cond("count", "lt", 5), Cond("version", "eq", 1)))
    with pytest.raises(ConditionFailed):
        kv.put({"pk": "P", "sk": "C", "count": 6, "version": 3}, Cond("count", "lt", 5))
    # comparisons on missing attributes are false
    with pytest.raises(ConditionFailed):
        kv.put({"pk": "P", "sk": "C"}, Cond("nope", "lt", 9))


def test_query_prefix_order_limit_and_pagination(kv):
    for i in range(5):
        kv.put({"pk": "P", "sk": f"EVENT#{i}"})
    kv.put({"pk": "P", "sk": "META"})
    kv.put({"pk": "Q", "sk": "EVENT#9"})
    got = kv.query("P", "EVENT#")
    assert [g["sk"] for g in got] == [f"EVENT#{i}" for i in range(5)]
    assert [g["sk"] for g in kv.query("P", "EVENT#", limit=2)] == ["EVENT#0", "EVENT#1"]
    assert [g["sk"] for g in kv.query("P", "EVENT#", limit=2, start_after="EVENT#1")] == ["EVENT#2", "EVENT#3"]
    assert [g["sk"] for g in kv.query("P", "EVENT#", limit=2, reverse=True)] == ["EVENT#4", "EVENT#3"]


def test_transaction_is_atomic(kv):
    kv.put({"pk": "P", "sk": "A", "version": 1})
    with pytest.raises(ConditionFailed):
        kv.transact(
            [
                TxPut({"pk": "P", "sk": "B", "x": 1}),
                TxPut({"pk": "P", "sk": "A", "version": 2}, Cond("version", "eq", 99)),
            ]
        )
    assert kv.get("P", "B") is None
    kv.transact(
        [
            TxPut({"pk": "P", "sk": "B", "x": 1}, Cond("pk", "not_exists")),
            TxPut({"pk": "P", "sk": "A", "version": 2}, Cond("version", "eq", 1)),
        ]
    )
    assert kv.get("P", "B") == {"pk": "P", "sk": "B", "x": 1}
    assert kv.get("P", "A")["version"] == 2


def test_delete(kv):
    kv.put({"pk": "P", "sk": "A"})
    kv.delete("P", "A")
    assert kv.get("P", "A") is None
    kv.delete("P", "A")  # deleting a missing item is not an error


def test_sqlite_rejects_floats(tmp_path):
    kv = SqliteKV(tmp_path / "f.sqlite")
    with pytest.raises(TypeError):
        kv.put({"pk": "P", "sk": "A", "x": 1.5})


def test_s3_presigned_urls_use_the_regional_virtual_host():
    from adapters.blobs import S3BlobStore

    s3 = S3BlobStore("example-data-bucket")
    post = s3.presign_post("raw/u/c/d/file.pdf", "application/pdf", 1000, 300)
    get = s3.presign_get("raw/u/c/d/file.pdf", 60, None, "application/pdf")
    host = "https://example-data-bucket.s3.ap-southeast-2.amazonaws.com"
    assert post.url.startswith(host)
    assert get.startswith(host)
    assert "X-Amz-Expires=60" in get
