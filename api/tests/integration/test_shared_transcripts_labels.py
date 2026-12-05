"""Shared Transcripts: a Conversations sharer may label each person in the share instead
of "User N". Labels are copied into the snapshot; a person's name never is."""

from fastapi import status
from hamcrest import assert_that, contains_exactly, contains_string, equal_to, not_

from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_shared_transcripts import (
    _THREAD,
    _given,
    _read_public,
    web_chat_thread_has_messages,
)
from api.tests.integration.test_shared_transcripts import (
    _share as _share_web_chat,
)
from api.tests.integration.test_shared_transcripts_conversations import _share, a_slack_channel_with_a_thread


def _labels(context, token: str) -> list[tuple[str, str]]:
    body = _read_public(context, token).json()
    return [(message["sender_label"], message["content"]) for message in body["messages"]]


def test_each_person_shows_under_the_label_the_sharer_gave_them():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        with when("the Owner labels the first person and leaves the second blank"):
            response = _share(context, participant_labels={"1": "  Customer   success ", "2": "  "})

        with then("the page shows the label, the default number, and no name"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            assert_that(
                _labels(context, response.json()["token"]),
                contains_exactly(
                    ("Customer success", "Billing export is failing"),
                    ("Helpful Agent", "Which account?"),
                    ("User 2", "Acme, since Monday"),
                    ("Customer success", "Same for Globex"),
                ),
            )
            assert_that(_read_public(context, response.json()["token"]).text, not_(contains_string("Alice")))


def test_labels_follow_the_shares_own_numbering():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        with when("the Owner shares from Bob's reply on and labels its first person"):
            response = _share(
                context,
                first_message_id=str(context.replies[1].id),
                last_message_id=str(context.replies[2].id),
                participant_labels={"1": "Reporter", "2": "Customer"},
            )

        with then("Bob, the share's first person, gets the first label"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            assert_that(
                _labels(context, response.json()["token"]),
                contains_exactly(("Reporter", "Acme, since Monday"), ("Customer", "Same for Globex")),
            )


def test_labels_must_tell_people_apart_and_name_only_people_in_the_share():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        cases = {
            "two people with one label": ({"1": "Customer", "2": "customer"}, "Two people"),
            "a label that is another person's number": ({"2": "user 1"}, "Two people"),
            "the Agent's name": ({"1": "helpful agent"}, "Agent's name"),
            "someone not in the share": ({"3": "Carol"}, "someone in the share"),
        }

        with when("the Owner shares with each bad set of labels"):
            responses = {case: _share(context, participant_labels=labels) for case, (labels, _) in cases.items()}

        with then("each is refused and says why"):
            for case, (_, reason) in cases.items():
                response = responses[case]
                assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), case)
                assert_that(response.json()["detail"], contains_string(reason), case)

        with then("a label longer than 40 characters is invalid"):
            too_long = _share(context, participant_labels={"1": "x" * 41})
            assert_that(too_long.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_a_web_chat_share_takes_no_labels():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        with when("the sharer labels the people in their own chat"):
            response = _share_web_chat(context, participant_labels={"1": "Me"})

        with then("it is refused: their own name is the only one they choose"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("Conversations"))
