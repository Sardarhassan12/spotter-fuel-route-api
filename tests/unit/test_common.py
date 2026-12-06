import json
import logging

import pytest
from django.test import Client

from common.logging import JsonFormatter, OmitMapPathsFilter
from common.timing import StageTimer


def test_healthz_answers_ok_with_request_id():
    response = Client().get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response["X-Request-ID"].startswith("req_")


@pytest.mark.parametrize("incoming", ["short", "x" * 65, "bad\nid0000", "<script>alert</script>"])
def test_unsafe_caller_request_id_is_replaced(incoming):
    response = Client().get("/healthz", headers={"X-Request-ID": incoming})
    assert response["X-Request-ID"] != incoming


def test_safe_caller_request_id_is_echoed():
    response = Client().get("/healthz", headers={"X-Request-ID": "client-trace-0001"})
    assert response["X-Request-ID"] == "client-trace-0001"


def test_json_formatter_keeps_one_line_for_hostile_text():
    record = logging.makeLogRecord(
        {"msg": "line one\nfake line two \x1b[31m", "levelname": "INFO", "name": "t"}
    )
    record.route_key = "abc\ndef"
    line = JsonFormatter().format(record)
    assert "\n" not in line
    assert "\x1b" not in line
    assert json.loads(line)["route_key"] == "abc\ndef"


def test_map_paths_are_kept_out_of_access_logs():
    keep = logging.makeLogRecord({"msg": '"POST /api/v1/fuel-plans HTTP/1.1" 200'})
    drop = logging.makeLogRecord({"msg": '"GET /maps/eyJzIjpbNDEuODgs HTTP/1.1" 200'})
    assert OmitMapPathsFilter().filter(keep)
    assert not OmitMapPathsFilter().filter(drop)


def test_stage_timer_accumulates_and_formats():
    timer = StageTimer()
    with timer.stage("route"):
        pass
    with timer.stage("route"):
        pass
    assert set(timer.timings_ms) == {"route"}
    assert timer.server_timing_header().startswith("route;dur=")
