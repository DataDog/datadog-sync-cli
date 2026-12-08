# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

"""
Tests for the Log class, focusing on the NDJSON emit_json mode.

When emit_json=True, all log calls should write JSON lines to stdout
with {"type":"log", "level":"...", "message":"..."} and stderr should
receive no output.
"""

import json
from io import StringIO
from unittest.mock import patch

import pytest

from datadog_sync.utils.log import Log


class TestLogHumanMode:
    """Verify human mode (emit_json=False) still works as before."""

    def test_human_mode_uses_stderr(self):
        """In human mode, log output goes to stderr (via logging), not stdout."""
        buf = StringIO()
        logger = Log(verbose=False)
        with patch("sys.stdout", buf):
            logger.info("hello human")
        # stdout should be empty in human mode
        assert buf.getvalue() == ""

    def test_human_mode_exception_tracked(self):
        logger = Log(verbose=False)
        assert logger.exception_logged is False
        logger.error("something broke")
        assert logger.exception_logged is True


class TestLogJsonMode:
    """When emit_json=True, log calls emit NDJSON to stdout."""

    def test_info_emits_json_to_stdout(self):
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.info("starting sync")
        line = buf.getvalue().strip()
        parsed = json.loads(line)
        assert parsed["type"] == "log"
        assert parsed["level"] == "info"
        assert parsed["message"] == "starting sync"

    def test_debug_emits_json_to_stdout(self):
        logger = Log(verbose=True, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.debug("debug detail")
        line = buf.getvalue().strip()
        parsed = json.loads(line)
        assert parsed["type"] == "log"
        assert parsed["level"] == "debug"
        assert parsed["message"] == "debug detail"

    @pytest.mark.parametrize("method", ["debug", "info", "warning", "error", "exception"])
    @pytest.mark.parametrize(
        "msg,args,expected",
        [
            ("x=%s y=%d", ("a", 2), "x=a y=2"),
            ("100% complete", (), "100% complete"),
            ("%d", ("a",), "%d ('a',)"),
            ("bad %q", ("a",), "bad %q ('a',)"),
            ("%(k)s", ({"k": "value"},), "value"),
            ("%(missing)s", ({"k": "value"},), "%(missing)s {'k': 'value'}"),
        ],
    )
    def test_json_message_formatting(self, method, msg, args, expected):
        logger = Log(verbose=True, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            getattr(logger, method)(msg, *args, resource_type="monitors", _id="123")
        assert json.loads(buf.getvalue()) == {
            "type": "log",
            "level": "error" if method == "exception" else method,
            "message": expected,
            "resource_type": "monitors",
            "id": "123",
        }
        assert logger.exception_logged == (method in ("error", "exception"))

    @pytest.mark.parametrize("method", ["debug", "info", "warning", "error", "exception"])
    def test_json_message_with_broken_str_does_not_raise(self, method):
        class BrokenString:
            def __str__(self):
                raise RuntimeError("cannot format")

        arg = BrokenString()
        logger = Log(verbose=True, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            getattr(logger, method)("arg=%s", arg)
        assert json.loads(buf.getvalue())["message"] == f"arg=%s {(arg,)!r}"

    def test_warning_emits_json_to_stdout(self):
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.warning("careful now")
        parsed = json.loads(buf.getvalue().strip())
        assert parsed["type"] == "log"
        assert parsed["level"] == "warning"
        assert parsed["message"] == "careful now"

    def test_error_emits_json_to_stdout(self):
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.error("it broke")
        parsed = json.loads(buf.getvalue().strip())
        assert parsed["type"] == "log"
        assert parsed["level"] == "error"
        assert parsed["message"] == "it broke"

    def test_error_sets_exception_logged(self):
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.error("it broke")
        assert logger.exception_logged is True

    def test_exception_emits_json_to_stdout(self):
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.exception("unhandled")
        parsed = json.loads(buf.getvalue().strip())
        assert parsed["type"] == "log"
        assert parsed["level"] == "error"
        assert parsed["message"] == "unhandled"

    def test_exception_sets_exception_logged(self):
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.exception("unhandled")
        assert logger.exception_logged is True

    def test_resource_context_included(self):
        """resource_type and id should appear in the JSON when provided."""
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.info("syncing", resource_type="dashboards", _id="abc-123")
        parsed = json.loads(buf.getvalue().strip())
        assert parsed["resource_type"] == "dashboards"
        assert parsed["id"] == "abc-123"
        assert parsed["message"] == "syncing"

    def test_resource_context_absent_when_not_provided(self):
        """resource_type and id should not appear when not provided."""
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.info("general message")
        parsed = json.loads(buf.getvalue().strip())
        assert "resource_type" not in parsed
        assert "id" not in parsed

    def test_multiple_calls_produce_valid_ndjson(self):
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.info("first")
            logger.warning("second")
            logger.error("third")
        lines = [line for line in buf.getvalue().strip().split("\n") if line.strip()]
        assert len(lines) == 3
        for line in lines:
            parsed = json.loads(line)
            assert parsed["type"] == "log"

    def test_json_mode_silences_stderr(self):
        """In JSON mode, propagation is off and only an NDJSON handler is attached."""
        logger = Log(verbose=False, emit_json=True)
        assert logger.logger.propagate is False, "propagate should be False in JSON mode"
        assert len(logger.logger.handlers) == 1, f"Expected 1 handler, got {logger.logger.handlers}"
        from datadog_sync.utils.log import _NdjsonHandler

        assert isinstance(logger.logger.handlers[0], _NdjsonHandler)

    def test_debug_suppressed_when_not_verbose(self):
        """In non-verbose JSON mode, debug messages should be suppressed."""
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.debug("should not appear")
        assert buf.getvalue() == ""

    def test_debug_emitted_when_verbose(self):
        """In verbose JSON mode, debug messages should be emitted."""
        logger = Log(verbose=True, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.debug("should appear")
        assert buf.getvalue().strip() != ""
        parsed = json.loads(buf.getvalue().strip())
        assert parsed["level"] == "debug"

    def test_partial_context_resource_type_only(self):
        """resource_type provided without _id should include resource_type but not id."""
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.info("syncing type", resource_type="dashboards")
        parsed = json.loads(buf.getvalue().strip())
        assert parsed["resource_type"] == "dashboards"
        assert "id" not in parsed

    def test_partial_context_id_only(self):
        """_id provided without resource_type should include id but not resource_type."""
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.info("syncing id", _id="abc-123")
        parsed = json.loads(buf.getvalue().strip())
        assert parsed["id"] == "abc-123"
        assert "resource_type" not in parsed

    def test_info_does_not_set_exception_logged(self):
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.info("just info")
        assert logger.exception_logged is False

    def test_warning_does_not_set_exception_logged(self):
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.warning("just warning")
        assert logger.exception_logged is False

    def test_newline_in_message_produces_single_line(self):
        """Embedded newlines in message must be JSON-escaped, not split lines."""
        logger = Log(verbose=False, emit_json=True)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.info("line1\nline2")
        lines = [line for line in buf.getvalue().split("\n") if line.strip()]
        assert len(lines) == 1, f"Expected 1 line, got {len(lines)}: {lines}"
        parsed = json.loads(lines[0])
        assert "line1\nline2" in parsed["message"]


class TestStdlibLoggerInterop:
    """Verify that modules using logging.getLogger(LOGGER_NAME) directly
    (e.g. custom_client.py) produce valid NDJSON in --json mode instead
    of leaking bare text to stderr."""

    def test_stdlib_warning_produces_ndjson(self):
        """A stdlib logger.warning() should produce a valid NDJSON line on stdout."""
        import logging

        from datadog_sync.constants import LOGGER_NAME

        _ = Log(verbose=False, emit_json=True)
        stdlib_log = logging.getLogger(LOGGER_NAME)

        buf = StringIO()
        with patch("sys.stdout", buf):
            stdlib_log.warning("429, message='Too Many Requests'. retrying request after 4s")

        line = buf.getvalue().strip()
        parsed = json.loads(line)
        assert parsed["type"] == "log"
        assert parsed["level"] == "warning"
        assert "429" in parsed["message"]
        assert "retrying" in parsed["message"]

    def test_stdlib_info_produces_ndjson(self):
        import logging

        from datadog_sync.constants import LOGGER_NAME

        _ = Log(verbose=False, emit_json=True)
        stdlib_log = logging.getLogger(LOGGER_NAME)

        buf = StringIO()
        with patch("sys.stdout", buf):
            stdlib_log.info("Initialized HTTP session")

        line = buf.getvalue().strip()
        parsed = json.loads(line)
        assert parsed["type"] == "log"
        assert parsed["level"] == "info"

    def test_stdlib_debug_suppressed_when_not_verbose(self):
        import logging

        from datadog_sync.constants import LOGGER_NAME

        _ = Log(verbose=False, emit_json=True)
        stdlib_log = logging.getLogger(LOGGER_NAME)

        buf = StringIO()
        with patch("sys.stdout", buf):
            stdlib_log.debug("should not appear")

        assert buf.getvalue() == ""

    def test_stdlib_does_not_write_to_stderr(self):
        """Stdlib logger calls must not leak to stderr in JSON mode."""
        import logging

        from datadog_sync.constants import LOGGER_NAME

        _ = Log(verbose=False, emit_json=True)
        stdlib_log = logging.getLogger(LOGGER_NAME)

        stderr_buf = StringIO()
        stdout_buf = StringIO()
        with patch("sys.stderr", stderr_buf), patch("sys.stdout", stdout_buf):
            stdlib_log.warning("rate limited")

        assert stderr_buf.getvalue() == "", f"Leaked to stderr: {stderr_buf.getvalue()!r}"


class TestLogDefaultEmitJson:
    """Verify emit_json defaults to False for backward compatibility."""

    def test_default_is_human_mode(self):
        logger = Log(verbose=False)
        buf = StringIO()
        with patch("sys.stdout", buf):
            logger.info("hello")
        assert buf.getvalue() == ""
