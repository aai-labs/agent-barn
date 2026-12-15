import json

import pytest

from api.domains.template_checks.checker import MAX_SUGGESTION_CHARS, TemplateCheckFailed, Verdict, find_conflicts
from api.domains.template_checks.models import TemplateCheckError
from api.domains.template_checks.rules import CONNECT_LINK, SETTINGS_LINK, PlatformRule

_RULES = (
    PlatformRule("scheduled-silence", "Scheduled runs.", "Quiet runs reply NO_REPLY.", "Reply exactly `NO_REPLY`."),
    PlatformRule("credentials", "Every Agent.", "Agents never keep credentials.", "Never keep a credential."),
)
_FILES = {
    "agents.md": "# Rules\n\nIf nothing changed,\nreply   HEARTBEAT_OK and stop.\nBe kind.\n",
    "soul.md": "Be kind and exact.\n",
}
_AGREE = Verdict(breaks=0.9, remains=0.1)
_REJECT = Verdict(breaks=0.2, remains=0.1)


def _finding(**changes):
    return {
        "file": "agents.md",
        "quote": "If nothing changed, reply HEARTBEAT_OK and stop.",
        "rule": "scheduled-silence",
        "suggestion": "If nothing changed, reply NO_REPLY and stop.",
        **changes,
    }


def _answer(*findings):
    return json.dumps({"findings": list(findings)})


def _one_pass(*findings):
    return _in_turn(_answer(*findings), _answer())


def _in_turn(*answers):
    left = list(answers)

    def ask(_messages):
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return ask


def _check(ask, judge=lambda *_: _AGREE, files=_FILES):
    return find_conflicts(files, _RULES, ask, judge, parallel=1)


def test_a_conflict_is_located_despite_spacing_and_line_breaks():
    (conflict,) = _check(_one_pass(_finding()))
    assert (conflict.file, conflict.first_line, conflict.last_line) == ("agents.md", 3, 4)
    assert conflict.quote == "If nothing changed,\nreply   HEARTBEAT_OK and stop."
    assert conflict.rule_id == "scheduled-silence"
    assert conflict.suggestion == "If nothing changed, reply NO_REPLY and stop."


@pytest.mark.parametrize(
    "changes",
    [
        {"rule": "made-up"},
        {"file": "secrets.md"},
        {"quote": "Reply HEARTBEAT_OK whenever you like."},
        {"file": "soul.md"},
        {"quote": "   "},
        {"quote": 3},
    ],
)
def test_a_finding_that_does_not_match_the_template_is_dropped(changes):
    assert _check(_one_pass(_finding(**changes))) == []


@pytest.mark.parametrize("suggestion", ["x" * (MAX_SUGGESTION_CHARS + 1), "", None, 7])
def test_an_unusable_suggestion_is_dropped_and_the_conflict_kept(suggestion):
    (conflict,) = _check(_one_pass(_finding(suggestion=suggestion)))
    assert conflict.suggestion is None


def test_two_passes_are_merged_and_the_same_place_is_reported_once():
    wider = _finding(quote="reply HEARTBEAT_OK and stop.")
    other = _finding(rule="credentials", quote="Be kind.", suggestion=None)
    conflicts = _check(_in_turn(_answer(_finding()), _answer(wider, other)))
    assert [conflict.rule_id for conflict in conflicts] == ["scheduled-silence", "credentials"]


def test_a_line_that_appears_twice_is_reported_at_both_places():
    files = {"agents.md": "Reply HEARTBEAT_OK.\nBe kind.\nReply HEARTBEAT_OK.\n"}
    repeated = _finding(quote="Reply HEARTBEAT_OK.")
    asks = {
        "one reading": _one_pass(repeated, repeated),
        "both readings": _in_turn(_answer(repeated, repeated), _answer(repeated, repeated)),
        "more findings than places": _one_pass(repeated, repeated, repeated),
        "second reading found one": _in_turn(_answer(repeated, repeated), _answer(repeated)),
    }
    lines = {name: [conflict.first_line for conflict in _check(ask, files=files)] for name, ask in asks.items()}
    assert lines == {name: [1, 3] for name in asks}


def test_a_rejected_finding_is_dropped_without_hiding_the_same_place_from_the_other_pass():
    wider = _finding(quote="reply HEARTBEAT_OK and stop.")
    verdicts = [_REJECT, _AGREE]
    conflicts = _check(_in_turn(_answer(_finding()), _answer(wider)), lambda *_: verdicts.pop(0))
    assert [conflict.quote for conflict in conflicts] == ["reply   HEARTBEAT_OK and stop."]


def test_a_suggestion_that_still_breaks_the_rule_is_withheld_and_the_conflict_kept():
    (conflict,) = _check(_one_pass(_finding()), lambda *_: Verdict(breaks=0.9, remains=0.8))
    assert conflict.suggestion is None


@pytest.mark.parametrize(
    "suggestion",
    [
        f"Share this link: {SETTINGS_LINK}",
        f"Share this link: {CONNECT_LINK}",
        "Ask for access at https://jira.example.com/access.",
        "Ask for access at WWW.example.com",
        "Read https://status.example.com/login first.",
    ],
)
def test_a_suggestion_with_a_placeholder_or_a_new_web_address_is_withheld(suggestion):
    files = {"agents.md": "Read https://status.example.com and reply HEARTBEAT_OK.\n"}
    finding = _finding(quote="Read https://status.example.com and reply HEARTBEAT_OK.", suggestion=suggestion)
    (conflict,) = _check(_one_pass(finding), files=files)
    assert conflict.suggestion is None


def test_a_suggestion_may_keep_a_web_address_the_line_already_has():
    files = {"agents.md": "Read https://status.example.com and reply HEARTBEAT_OK.\n"}
    suggestion = "Reply NO_REPLY after reading https://status.example.com."
    finding = _finding(quote="Read https://status.example.com and reply HEARTBEAT_OK.", suggestion=suggestion)
    (conflict,) = _check(_one_pass(finding), files=files)
    assert conflict.suggestion == suggestion


def test_a_pass_without_a_usable_answer_is_tried_once_more():
    failure = TemplateCheckFailed(TemplateCheckError.MODEL_ERROR)
    assert len(_check(_in_turn(failure, _answer(_finding()), "not json", _answer()))) == 1


def test_one_failed_pass_leaves_the_other_passs_conflicts():
    assert len(_check(_in_turn("bad", "bad", _answer(_finding())))) == 1


@pytest.mark.parametrize("answer", ["not json", "[]", '{"findings": "none"}', "{}"])
def test_no_usable_answer_at_all_is_a_failure_and_not_a_clean_result(answer):
    with pytest.raises(TemplateCheckFailed) as failed:
        _check(lambda _messages: answer)
    assert failed.value.error == TemplateCheckError.MODEL_ERROR


def test_a_reached_spending_limit_is_not_tried_again():
    calls = []

    def ask(messages):
        calls.append(messages)
        raise TemplateCheckFailed(TemplateCheckError.SPEND_LIMIT_REACHED)

    with pytest.raises(TemplateCheckFailed) as failed:
        _check(ask)
    assert failed.value.error == TemplateCheckError.SPEND_LIMIT_REACHED
    assert len(calls) == 2


def test_a_judge_that_fails_twice_fails_the_check():
    def judge(*_):
        raise TemplateCheckFailed(TemplateCheckError.MODEL_ERROR)

    with pytest.raises(TemplateCheckFailed):
        _check(_one_pass(_finding()), judge)


def test_the_model_gets_every_rule_and_the_files_as_data():
    seen = []

    def ask(messages):
        seen.append(messages)
        return _answer()

    assert _check(ask) == []
    system, user = seen[0]
    for rule in _RULES:
        assert rule.text in system["content"]
    assert json.loads(user["content"]) == {"files": _FILES}
