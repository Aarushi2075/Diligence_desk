"""The figures Python reads from the documents, each tied to checked evidence."""

from __future__ import annotations

from common.logs import get_logger
from diligence.citations import validate_citation
from diligence.corpus import Corpus, CorpusDoc
from diligence.evaluate import VFact
from diligence.extractors import Fact, extract_lines, extract_statement, extract_table

log = get_logger(__name__)


def read_facts(corpus: Corpus) -> list[VFact]:
    """Every figure in every document, whatever the agents chose to read."""
    facts: list[VFact] = []
    for doc in corpus.docs:
        for fact in _extract(doc):
            check = validate_citation(
                corpus,
                doc_ref=doc.ref,
                page=fact.page,
                row=fact.row,
                quote=fact.quote,
                fact=None if fact.metric == "incorporation_date" else fact,
            )
            if check.evidence:
                fact.extra["evidence"] = check.evidence
                facts.append(VFact(fact, check.evidence["eid"], doc.role, doc.independent, doc.limited))
            else:
                log.info("python_fact.rejected", metric=fact.metric, doc_ref=doc.ref, error_code=check.code)
    return facts


def _extract(doc: CorpusDoc) -> list[Fact]:
    if doc.kind == "csv":
        rows = [{"line": r.line, "cells": r.cells, "kind": r.kind, "raw": r.raw} for r in doc.parsed.rows]
        return extract_table(doc.ref, rows, doc.parsed.title)
    facts: list[Fact] = []
    for page in doc.parsed.pages:
        facts += extract_lines(doc.ref, page.number, page.text)
        if doc.role == "FINANCIAL":
            facts += extract_statement(doc.ref, page.number, page.text)
    return facts
