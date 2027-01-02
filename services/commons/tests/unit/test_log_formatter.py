# Copyright 2026 masa@kugel
"""A logged request value cannot start a log record of its own (issue #305)."""
import io
import logging
from pathlib import Path

import pytest

from kugel_common.utils.log_formatter import SingleLineFormatter

SERVICES = Path(__file__).resolve().parents[3]
FORGED = "2026-01-01 00:00:00,000 [INFO] app: forged"


@pytest.fixture
def log():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SingleLineFormatter("[%(levelname)s] %(message)s"))
    logger = logging.Logger("test_log_formatter")
    logger.addHandler(handler)
    return logger, stream


@pytest.mark.parametrize("line_break", ["\n", "\r\n", "\r", "\x0b", "\x85", "\u2028"])
def test_a_line_break_in_a_value_is_escaped(log, line_break):
    logger, stream = log
    logger.info(f"keywords: {line_break}{FORGED}")
    assert len(stream.getvalue().splitlines()) == 1
    assert FORGED in stream.getvalue()


def test_ordinary_text_is_written_as_it_is(log):
    logger, stream = log
    logger.info("商品\tcode=%s", "A-1")
    assert stream.getvalue() == "[INFO] 商品\tcode=A-1\n"


def test_a_traceback_keeps_its_lines_and_none_reads_as_a_record(log):
    logger, stream = log
    try:
        raise ValueError(f"bad value\n{FORGED}")
    except ValueError:
        logger.exception("failed")
    first, *rest = stream.getvalue().splitlines()
    assert first == "[ERROR] failed"
    assert len(rest) > 3
    assert all(line.startswith("\t") for line in rest)


@pytest.mark.parametrize("conf", sorted(SERVICES.glob("*/app/logging.conf")) + [SERVICES / "commons/logging.conf"], ids=str)
def test_every_formatter_of_every_service_is_this_one(conf):
    text = conf.read_text()
    assert text.count("[formatter_") == text.count("class=kugel_common.utils.log_formatter.SingleLineFormatter") > 0
