from __future__ import annotations

import json
import logging

from common import logs


def _capture(fn) -> dict:
    rec: list[str] = []

    class H(logging.Handler):
        def emit(self, record):
            rec.append(logs.JsonFormatter().format(record))

    root = logging.getLogger()
    h = H()
    root.addHandler(h)
    old = root.level
    root.setLevel(logging.DEBUG)
    try:
        fn()
    finally:
        root.removeHandler(h)
        root.setLevel(old)
    return json.loads(rec[-1])


def test_content_fields_are_withheld():
    log = logs.get_logger("t")
    out = _capture(
        lambda: log.info(
            "evt",
            quote="Jane Citizen signed",
            signed_url="https://x/y?sig=1",
            prompt="secret",
            filename="Jane CV.pdf",
            doc_id="03",
            page=2,
            tool_name="read_page",
            input_tokens=10,
        )
    )
    assert out["quote"] == out["signed_url"] == out["prompt"] == out["filename"] == "<withheld>"
    assert out["doc_id"] == "03" and out["page"] == 2 and out["tool_name"] == "read_page"
    assert out["input_tokens"] == 10


def test_free_text_is_scrubbed_and_truncated():
    log = logs.get_logger("t")
    out = _capture(
        lambda: log.warning(
            "evt",
            detail="mail jane@example.com call +61 400 123 456 see "
            "https://bucket.s3/x?X-Amz-Signature=abc " + "z" * 500,
        )
    )
    d = out["detail"]
    assert "jane@example.com" not in d and "400 123 456" not in d and "X-Amz" not in d
    assert d.endswith("…") and len(d) <= 201


def test_context_ids_and_owner_hash():
    log = logs.get_logger("t")
    with logs.log_context(request_id="r1", run_id="run1", case_id="c1", owner="sub-123"):
        out = _capture(lambda: log.info("evt"))
    assert out["request_id"] == "r1" and out["run_id"] == "run1" and out["case_id"] == "c1"
    assert out["owner_ref"] != "sub-123" and len(out["owner_ref"]) == 12
    assert "sub-123" not in json.dumps(out)


def test_exception_message_scrubbed_stack_has_no_values():
    log = logs.get_logger("t")

    def boom():
        try:
            raise ValueError("bad value for jane@example.com")
        except ValueError:
            log.exception("failed")

    out = _capture(boom)
    assert out["error_type"] == "ValueError"
    assert "jane@example.com" not in out["error_detail"]
    assert all(":" in f and " in " in f for f in out["stack"])


def test_jwt_and_aws_keys_scrubbed():
    fake_jwt = "eyJhbGciOiJSUzI1NiJ9" + ".eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJl"  # built in parts: fake test value
    s = logs.scrub(f"Bearer abc.def.ghi {fake_jwt} " + "AKIA" + "ABCDEFGHIJKLMNOP")
    assert "eyJ" not in s and "AKIA" not in s and "abc.def" not in s


def test_local_file_added_after_early_configure(tmp_path):
    """Regression: handler modules configure logging at import; `make dev` must still get .localdata/logs."""
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        logs.configure_logging()
        f = tmp_path / "logs" / "app.jsonl"
        logs.configure_logging(local_file=f)
        logs.configure_logging(local_file=f)  # idempotent: one file handler
        file_handlers = [h for h in root.handlers if isinstance(h, logging.FileHandler)]
        assert len([h for h in file_handlers if h.baseFilename == str(f.resolve())]) == 1
        logging.getLogger("t").info("probe", extra={"tool_name": "read_page"})
        for h in file_handlers:
            h.flush()
        assert json.loads(f.read_text().splitlines()[-1])["event"] == "probe"
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()
