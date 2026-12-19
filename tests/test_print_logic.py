"""Pure print-request logic (no Qt, no display)."""

import enum

import pytest

from niimblue_linux import util
from niimblue_linux.util import PrintRequest

UNKNOWN = PrintRequest()  # Qt < 6.8: printRequested() carries no frame
SUBFRAME = PrintRequest(is_main_frame=False, frame_url="about:srcdoc")  # Qt >= 6.8: printRequestedByFrame
MAIN = PrintRequest(is_main_frame=True)


# ---------------------------------------------------------------- merging the two Qt signals


def test_merge_first_report_wins_when_nothing_pending():
    assert util.merge_print_requests(None, UNKNOWN) is UNKNOWN


@pytest.mark.parametrize("first,second", [(UNKNOWN, SUBFRAME), (SUBFRAME, UNKNOWN)])
def test_merge_keeps_the_report_that_knows_the_frame(first, second):
    assert util.merge_print_requests(first, second) == SUBFRAME


def test_merge_never_overrides_a_known_frame():
    assert util.merge_print_requests(SUBFRAME, MAIN) is SUBFRAME
    assert util.merge_print_requests(MAIN, SUBFRAME) is MAIN


# ---------------------------------------------------------------- what to print

DOC = "<!DOCTYPE html><html><body><img src='data:image/png;base64,AAAA'></body></html>"


@pytest.mark.parametrize("request_", [UNKNOWN, SUBFRAME])
def test_plan_prints_the_captured_subframe_document(request_):
    plan = util.plan_print(request_, DOC)
    assert (plan.action, plan.html) == ("html", DOC)


def test_plan_main_frame_prints_the_page_even_with_a_stale_snapshot():
    assert util.plan_print(MAIN, DOC).action == "page"
    assert util.plan_print(MAIN, None).action == "page"


def test_plan_unknown_frame_without_snapshot_prints_the_page():
    assert util.plan_print(UNKNOWN, None).action == "page"
    assert util.plan_print(UNKNOWN, "").action == "page"


def test_plan_subframe_without_snapshot_is_an_error_not_a_print_of_the_editor_ui():
    plan = util.plan_print(SUBFRAME, None)
    assert plan.action == "error"
    assert "embedded frame" in plan.message


# ---------------------------------------------------------------- dialog result / texts / gate


class _Code(enum.Enum):  # shape of QDialog.DialogCode
    Rejected = 0
    Accepted = 1


@pytest.mark.parametrize(
    "result,expected", [(1, True), (0, False), (_Code.Accepted, True), (_Code.Rejected, False), (None, False)]
)
def test_dialog_accepted(result, expected):
    assert util.dialog_accepted(result) is expected


def test_print_error_text():
    assert util.print_error_text("print", "HP-LaserJet did not accept the job.") == (
        "The print job failed:\nHP-LaserJet did not accept the job."
    )
    assert util.print_error_text("timeout") == "The print job did not finish."
    assert util.print_error_text("whatever", "  x  ") == "Printing failed:\nx"
    assert util.print_error_text("dialog", None) == "Could not open the print dialog."  # type: ignore[arg-type]


def test_print_gate_is_single_flight_and_reusable():
    gate = util.PrintGate()
    assert not gate.busy
    assert gate.try_begin() is True
    assert gate.busy
    assert gate.try_begin() is False
    gate.end()
    assert not gate.busy
    assert gate.try_begin() is True
