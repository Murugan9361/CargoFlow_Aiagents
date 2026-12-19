import pytest

from app.services.flow import ANSWER_KEYS, State, detect_language, next_turn


def test_first_message_greets_by_name_and_asks_about_trucks() -> None:
    turn = next_turn(State.NEW, "Hi, I saw your ad", "en", "Senthil Murugan")
    assert turn.state == State.TRUCKS
    assert turn.replies[0].startswith("Hi Senthil,")
    assert turn.replies[1] == "1. What would you like to ship?"


@pytest.mark.parametrize(
    ("state", "following"),
    [(State.TRUCKS, State.TRACKING), (State.TRACKING, State.TIMING), (State.TIMING, State.CALL)],
)
def test_each_answer_is_saved_and_advances(state: State, following: State) -> None:
    turn = next_turn(state, " some answer ", "en")
    assert turn.state == following
    assert turn.answer == (ANSWER_KEYS[state], "some answer")


@pytest.mark.parametrize("text", ["yes", "Yes, call me", "OK!", "sure", "ஆம்", "சரி"])
def test_yes_requests_a_call(text: str) -> None:
    assert next_turn(State.CALL, text, "en").state == State.CALL_REQUESTED


@pytest.mark.parametrize("text", ["no", "Not now.", "don't call me", "don’t", "later", "வேண்டாம்"])
def test_no_declines(text: str) -> None:
    assert next_turn(State.CALL, text, "en").state == State.DECLINED


@pytest.mark.parametrize("text", ["hmm", "nothing decided", "yesterday was busy"])
def test_unclear_answer_is_asked_again(text: str) -> None:
    turn = next_turn(State.CALL, text, "en")
    assert turn.state == State.CALL
    assert "YES or NO" in turn.replies[0]


@pytest.mark.parametrize("state", [State.NEW, State.TRUCKS, State.CALL, State.CALL_REQUESTED, State.DECLINED])
def test_asking_for_a_person_hands_off(state: State) -> None:
    turn = next_turn(state, "I want to talk to a person", "en")
    assert (turn.state, turn.handoff_reason) == (State.HANDED_OFF, "asked_for_person")


def test_mentioning_a_person_in_an_answer_is_not_a_handoff() -> None:
    assert next_turn(State.TRACKING, "one person phones each driver", "en").state == State.TIMING


def test_product_question_goes_to_a_human() -> None:
    turn = next_turn(State.TRACKING, "What does it cost?", "en")
    assert (turn.state, turn.handoff_reason) == (State.HANDED_OFF, "asks_price")


def test_agent_is_silent_after_handoff() -> None:
    assert next_turn(State.HANDED_OFF, "hello", "en").replies == ()


@pytest.mark.parametrize("state", [s for s in State if s != State.OPTED_OUT])
def test_stop_opts_out_from_any_state(state: State) -> None:
    assert next_turn(state, "STOP", "en").state == State.OPTED_OUT


def test_opted_out_lead_gets_nothing_until_start() -> None:
    assert next_turn(State.OPTED_OUT, "hi", "en").replies == ()
    assert next_turn(State.OPTED_OUT, "talk to a person", "en").replies == ()
    assert next_turn(State.OPTED_OUT, "START", "en").state == State.TRUCKS


def test_tamil() -> None:
    assert detect_language("வணக்கம்") == "ta"
    assert detect_language("42", "ta") == "ta"
    assert "பொருட்களை" in next_turn(State.NEW, "வணக்கம்", "ta").replies[1]
