"""End-to-end runs over rooms whose evidence is printed in PDFs (offline, fake model)."""

from __future__ import annotations

import json

import pytest

from adapters.fake_bedrock import FakeBedrock
from tests.fixtures.pdf_room import build_pdf_room
from tests.helpers import client, make_runtime, run_case

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_adverse_pdf_room_finds_every_risk_and_leaks_no_names(tmp_path, seed):
    room, model = build_pdf_room(seed, "adverse"), FakeBedrock()
    _, detail = run_case(client(make_runtime(tmp_path, model_factory=lambda: model)), room.files)
    run = detail["run"]
    fired = {r["rule_id"] for r in run["gate_detail"]["rules"]}
    assert run["gate"] == "FAIL" and fired == set(room.key["expected_rules"])
    assert run["summary"]["cap_total_pct"] == room.key["cap_total_pct"]
    assert run["summary"]["runway_months"] == room.key["runway_months"]
    sent = json.dumps(model.requests, ensure_ascii=False)
    assert [p for p in room.people if p in sent] == []


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_healthy_pdf_room_passes(tmp_path, seed):
    room = build_pdf_room(seed, "positive")
    _, detail = run_case(client(make_runtime(tmp_path)), room.files)
    assert detail["run"]["gate"] == "PASS", detail["run"]["gate_detail"]["reasons"]


class Forgetful(FakeBedrock):
    """Records nothing before reading, then does the work."""

    def investigate(self, request, briefing):
        if len(request["messages"]) == 1:
            return "record_evidence", {"lines": []}
        return super().investigate(request, briefing)


def test_the_agent_is_told_what_is_missing_and_goes_on_in_the_same_conversation(tmp_path):
    room, model = build_pdf_room(1, "adverse"), Forgetful()
    _, detail = run_case(client(make_runtime(tmp_path, model_factory=lambda: model)), room.files)
    second = model.requests[2]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    result = second[2]["content"][0]["toolResult"]
    assert result["toolUseId"] == second[1]["content"][0]["toolUse"]["toolUseId"]
    reply = result["content"][0]["json"]
    assert "DOC02" in reply["not_read_yet"] and reply["still_missing"]
    stages = {s["name"]: s["counts"] for s in detail["run"]["stages"]}
    assert stages["investigate"]["open"] == 0


class Mislabels(FakeBedrock):
    """Files the ownership claim under another category, or leaves it out."""

    def __init__(self, drop: bool) -> None:
        super().__init__()
        self.drop = drop

    def claims(self, briefing):
        claims = super().claims(briefing)["claims"]
        for c in claims:
            if c["category"] == "capitalisation":
                c.update(category="other", metric="other", value=None)
        return {"claims": [c for c in claims if not (self.drop and "founders" in c["text"])]}


@pytest.mark.parametrize("drop", [False, True])
def test_cap_table_is_checked_however_the_model_labels_claims(tmp_path, drop):
    room = build_pdf_room(4, "adverse")
    _, detail = run_case(client(make_runtime(tmp_path, model_factory=lambda: Mislabels(drop))), room.files)
    run = detail["run"]
    assert "INVALID_CAP_TOTAL" in run["gate_detail"]["blocking_rules"]
    assert run["summary"]["cap_total_pct"] == room.key["cap_total_pct"]
