"""An offline stand-in for the bedrock-runtime client, for local development and tests.

It answers Converse requests by simple rules, using only what the request contains, so the real connector, agents and
tools all run. Runs that use it are marked model_mode=fake and their reports say so.
"""

from __future__ import annotations

import json
import re
from typing import Any

from botocore.exceptions import ClientError

from diligence.extractors import PCT, parse_money

_COUNT_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9}
_CATEGORIES = [
    ("growth", re.compile(r"\b(grow|grown|growing|growth|month-over-month|per month|mom)\b.*%", re.I)),
    ("revenue", re.compile(r"\b(arr|annual recurring|recurring revenue|mrr|run[- ]rate)\b", re.I)),
    ("contracts", re.compile(r"\b(contracts?|customers?|clients?|agreements?)\b", re.I)),
    ("capitalisation", re.compile(r"\b(own|owns|ownership|equity|stake|shares|cap table)\b", re.I)),
    ("fundraising", re.compile(r"\b(rais(e|ing)|round|funding|investment round)\b", re.I)),
]
_SUBCLAIM = re.compile(r";\s+|,?\s+and\s+(?=[a-z ]*\b(?:grow|own|rais|sign))")
_LINE = re.compile(r"\[(DOC\w+:\d+)\]")


class FakeBedrock:
    def __init__(self, fail_with: str | None = None) -> None:
        self.fail_with = fail_with
        self.requests: list[dict[str, Any]] = []

    def converse(self, **request: Any) -> dict[str, Any]:
        self.requests.append(json.loads(json.dumps(request)))
        if self.fail_with:
            raise ClientError({"Error": {"Code": self.fail_with, "Message": "Injected failure"}}, "Converse")
        name, arguments = self.answer(self.requests[-1])
        tool_use = {"toolUseId": f"fake-{len(self.requests)}", "name": name, "input": arguments}
        return {
            "output": {"message": {"role": "assistant", "content": [{"toolUse": tool_use}]}},
            "stopReason": "tool_use",
            "usage": {"inputTokens": len(json.dumps(request)) // 4, "outputTokens": len(json.dumps(arguments)) // 4},
        }

    def answer(self, request: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        prompt = request["messages"][0]["content"][0]["text"]
        briefing = json.loads(prompt[prompt.index("{") :])
        if "needs" not in briefing:
            return "record_claims", self.claims(briefing)
        return self.investigate(request, briefing)

    def claims(self, briefing: dict[str, Any]) -> dict[str, Any]:
        statements: list[list[str]] = []
        for line in "\n".join(page["text"] for page in briefing["pages"]).splitlines():
            if re.match(r"\s*Claim\s+\d{1,2}\b", line):  # a heading; the claim is the text below it
                statements.append([])
            elif numbered := re.match(r"\s*\d{1,2}[.)]\s+(.*)$", line):
                statements.append([numbered[1].strip()])
            elif statements and line.strip():
                statements[-1].append(line.strip())
        claims = []
        for n, lines in enumerate(statements, start=1):
            parts = [part.strip() for part in _SUBCLAIM.split(" ".join(lines)) if part.strip()]
            for j, text in enumerate(parts, start=1):
                split = len(parts) > 1
                claim = {"claim_id": f"C{n}.{j}" if split else f"C{n}", "parent_id": f"C{n}" if split else None}
                claims.append(claim | {"text": text} | _classify(text))
        return {"claims": claims}

    def investigate(self, request: dict[str, Any], briefing: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        blocks = [block for message in request["messages"][1:] for block in message["content"]]
        parts = [part for b in blocks if "toolResult" in b for part in b["toolResult"]["content"]]
        results = [part["json"] for part in parts if "json" in part]  # a failed call returns only text
        shown = [line for r in results for d in r.get("documents", []) for line in d["lines"].splitlines()]
        read = {d["doc"] for r in results for d in r.get("documents", [])}
        if unread := [ref for ref in briefing["read_first"] if ref not in read]:
            return "read_documents", {"documents": unread}
        words = {word for need in briefing["needs"] for word in need["look_for"]}
        cited = [_LINE.match(line) for line in shown if any(w in line.lower() for w in words) or "," in line]
        return "record_evidence", {"lines": [m[1] for m in cited if m]}


def _classify(text: str) -> dict[str, Any]:
    category = next((name for name, words in _CATEGORIES if words.search(text)), "other")
    money, percent = parse_money(text), PCT.search(text)
    metric, value, currency = "other", None, None
    if category in ("revenue", "fundraising") and money:
        value, currency = str(money[0][0]), money[0][1]
        annual = re.search(r"\bARR\b|annual", text, re.I)
        metric = "raise_target" if category == "fundraising" else "arr" if annual else "mrr"
    elif category in ("growth", "capitalisation") and percent:
        value = percent["num"]
        monthly = re.search(r"\bMRR\b|revenue", text, re.I)
        metric = (
            "founder_ownership_pct" if category == "capitalisation" else "mrr_growth_pct" if monthly else "growth_pct"
        )
    elif category == "contracts" and (count := re.search(rf"\b(\d{{1,3}}|{'|'.join(_COUNT_WORDS)})\b", text, re.I)):
        metric, value = "signed_contracts", str(_COUNT_WORDS.get(count[1].lower(), count[1]))
    return {"category": category, "metric": metric, "value": value, "currency": currency}
