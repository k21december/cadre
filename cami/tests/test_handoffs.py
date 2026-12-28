"""The hand-offs between agents, end to end on a temp board with fakes: Cami to Edith, Jarvis and Karen, and texts in."""
from cami import board, edith, relay


def test_board_gate_and_result_callback():
    board.selftest()


def test_edith_asks_and_resumes_with_the_answer():
    edith.selftest()


def test_texts_can_ask_but_never_start_a_job():
    relay.selftest()
