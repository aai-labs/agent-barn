"""The decision model's review of every tool call and message of each Agent detection
runs for (AF-499), apart from the scheduled statistical check in `service`.

Each run reads an Agent's activity stored since its review cursors, asks the model about
it in order (`activity_review` builds the request and reads the answers), and records
what it finds concerning as RISKY_ACTIVITY, flagged like the check's findings.
"""

import logging
import time
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from itertools import batched
from uuid import UUID

from injector import inject, singleton

from api.domains.agents.service import AgentService
from api.domains.anomalies.activity_review import (
    EARLIER_MESSAGES_WINDOW,
    MAX_EARLIER_MESSAGES,
    MAX_ITEMS_PER_REVIEW,
    AgentJob,
    EarlierMessage,
    ReviewItem,
    excerpt,
    is_worth_recording,
    read_reviews,
    review_request,
)
from api.domains.anomalies.activity_review import Review as ActivityReview
from api.domains.anomalies.availability import AnomalyAvailability
from api.domains.anomalies.classification import AgentRole
from api.domains.anomalies.models import ActivityKind, ReviewCursor
from api.domains.anomalies.repository import AnomalyRepository
from api.domains.anomalies.service import CheckSummary
from api.domains.conversations.service import ConversationService
from api.domains.decisions.service import DecisionService
from api.domains.events import EventDeliveryDispatcher
from api.domains.tool_calls.service import ToolCallService
from api.infrastructure.litellm.decisions import DecisionError

logger = logging.getLogger(__name__)

# The review reads rows a little after they are stored, as the check does, so a row
# committed late is not passed by. Ingest commits within moments.
REVIEW_STORAGE_LAG = timedelta(seconds=30)
# How much of one Agent's activity is reviewed and recorded at a time. An Agent with more
# is reviewed again in the same pass, after the others have had their turn, so a busy
# Agent cannot hold them up.
REVIEW_TOOL_CALLS_PER_RUN = 40
REVIEW_MESSAGES_PER_RUN = 20
# How long a pass keeps going back to Agents with more to review. What is left waits for
# the next pass. Under the job's time limit (`api/jobs_app.py`) by more than one Agent's
# turn can take, so a pass ends by itself rather than being killed.
REVIEW_PASS_BUDGET = timedelta(minutes=8)
# The review never falls further behind than this: older activity is passed over, so an
# Agent busier than one run's share, a spent budget or an outage cannot leave it behind
# for good, and an Agent's first review reaches back no further.
REVIEW_MAX_BEHIND = timedelta(hours=1)
# A tool call still running is held back this long for its result, often what matters
# (what was read or sent); one still running after that is reviewed as it is.
REVIEW_RESULT_WAIT = timedelta(minutes=10)


@inject
@singleton
@dataclass
class ActivityReviewService:
    """The decision model's review of the activity of every Agent detection runs for, run
    every 15 minutes.

    Each pass reads the tool calls and messages stored since its cursors of each Agent
    that has stored any lately, asks the model about them in order, and records what it finds concerning as RISKY_ACTIVITY,
    flagged like the check's findings so it alerts and, when CRITICAL, quarantines.

    Background work. It takes Organizations and Agents from persisted rows and reads
    other domains only through their services.
    """

    repository: AnomalyRepository
    agent_service: AgentService
    tool_call_service: ToolCallService
    conversation_service: ConversationService
    decision_service: DecisionService
    event_delivery_dispatcher: EventDeliveryDispatcher
    availability: AnomalyAvailability

    def run_reviews(self, now: datetime | None = None) -> CheckSummary:
        """One pass over the Agents detection runs for that have activity to review. An
        Agent that stored nothing within `REVIEW_MAX_BEHIND` is not read at all. One with
        more than a turn's share gets further turns after the others, until it is caught
        up or `REVIEW_PASS_BUDGET` is spent. The summary counts the Agents reviewed."""
        until = (now or datetime.now(UTC)) - REVIEW_STORAGE_LAG
        # The scheduled check stops detection where it no longer runs; the review only
        # leaves those Organizations alone.
        organizations = self.availability.detected_organization_ids()
        waiting = [
            (organization_id, agent_id)
            for organization_id in organizations
            for agent_id in self._with_activity(self.agent_service.live_agent_ids(organization_id), until)
        ]
        agents, failures = len(waiting), 0
        stop_at = time.monotonic() + REVIEW_PASS_BUDGET.total_seconds()
        first_turn = True
        while waiting:
            behind: list[tuple[UUID, UUID]] = []
            for index, (organization_id, agent_id) in enumerate(waiting):
                if not first_turn and time.monotonic() >= stop_at:
                    logger.warning(
                        "Activity review ran out of time with %d agents not caught up; the next pass carries on",
                        len(behind) + len(waiting) - index,
                    )
                    return CheckSummary(organizations=len(organizations), agents=agents, failures=failures)
                try:
                    if self._review_agent(organization_id, agent_id, until):
                        behind.append((organization_id, agent_id))
                except Exception:
                    failures += 1
                    logger.exception("Activity review failed for agent %s", agent_id)
            waiting, first_turn = behind, False
        return CheckSummary(organizations=len(organizations), agents=agents, failures=failures)

    def _with_activity(self, agent_ids: Collection[UUID], until: datetime) -> list[UUID]:
        """Those of `agent_ids`, in their order, that stored a tool call or a message in
        the stretch a review can still reach. Two reads for all of them, so an idle Agent
        costs a pass nothing; its cursors stay where they were."""
        since = until - REVIEW_MAX_BEHIND
        active = self.tool_call_service.agents_with_tool_calls_stored(
            agent_ids, after=since, until=until
        ) | self.conversation_service.agents_with_messages_stored(agent_ids, after=since, until=until)
        return [agent_id for agent_id in agent_ids if agent_id in active]

    def _review_agent(self, organization_id: UUID, agent_id: UUID, until: datetime) -> bool:
        """One turn: review a share of what is new, a decision at a time, then record what
        was reviewed in one transaction, and only if detection has not been turned off (or
        off and on again) meanwhile. Nothing from before `_start` is reviewed. True when
        the turn was recorded and the Agent has more stored than it read.

        A decision that fails, or whose answers cannot be read, ends the Agent's review
        for this pass: what was reviewed before it is kept, the rest is tried again by the
        next pass until it is more than `REVIEW_MAX_BEHIND` old."""
        version = self.repository.detection_version(organization_id)
        if version is None:
            return False
        start = self._start(organization_id, agent_id, until)
        if start is None:
            return False
        state = self.repository.get_state(agent_id)
        tool_calls_after = (
            _cursor(state.tool_calls_reviewed_through, state.tool_calls_reviewed_through_id) if state else None
        )
        messages_after = _cursor(state.messages_reviewed_through, state.messages_reviewed_through_id) if state else None
        # A cursor is also this old when the Agent was idle and its passes skipped, so
        # only what was really stored in between counts as passed over.
        behind = [
            cursor.at
            for cursor, stored in (
                (tool_calls_after, self.tool_call_service.tool_calls_for_review),
                (messages_after, self.conversation_service.messages_for_review),
            )
            if start == until - REVIEW_MAX_BEHIND
            and cursor is not None
            and cursor.at < start
            and stored(agent_id, after=cursor.at, after_id=cursor.id, until=start, limit=1)
        ]
        if behind:
            logger.warning(
                "Activity review of agent %s is over %s behind; passing over what was stored from %s to %s",
                agent_id,
                REVIEW_MAX_BEHIND,
                min(behind),
                start,
            )
        tool_calls_after = _from(tool_calls_after, start)
        messages_after = _from(messages_after, start)

        # Its result is often what matters, so a call still running waits for it, without
        # holding back what was stored after it.
        def waiting(call) -> bool:
            return call.running and call.stored_at > until - REVIEW_RESULT_WAIT

        awaited = [
            call
            for call in self.tool_call_service.tool_calls_by_ids_for_review(
                agent_id, [UUID(call_id) for call_id in (state.tool_calls_awaiting_result or [])] if state else []
            )
            if call.stored_at >= start
        ]
        finished = [call for call in awaited if not waiting(call)]
        call_page, calls_complete = _page(
            self.tool_call_service.tool_calls_for_review(
                agent_id,
                after=tool_calls_after.at,
                after_id=tool_calls_after.id,
                until=until,
                limit=REVIEW_TOOL_CALLS_PER_RUN + 1,
            ),
            REVIEW_TOOL_CALLS_PER_RUN,
        )
        calls = [call for call in call_page if not waiting(call)]
        messages, messages_complete = _page(
            self.conversation_service.messages_for_review(
                agent_id,
                after=messages_after.at,
                after_id=messages_after.id,
                until=until,
                limit=REVIEW_MESSAGES_PER_RUN + 1,
            ),
            REVIEW_MESSAGES_PER_RUN,
        )
        # In stored order, which keeps each kind in the order its cursor reads it.
        entries = sorted(
            [
                *(_Entry(call.stored_at, 0, call.id, _tool_call_item(call)) for call in calls),
                *(_Entry(call.stored_at, 0, call.id, _tool_call_item(call), awaited=True) for call in finished),
                *(_Entry(message.stored_at, 1, message.id, _message_item(message)) for message in messages),
            ]
        )
        reviews: list[ActivityReview] = []
        reviewed: list[_Entry] = []
        failure: str | None = None
        if entries:
            job = self._job(agent_id)
            for batch in batched(entries, MAX_ITEMS_PER_REVIEW):
                try:
                    reviews.extend(self._review(agent_id, [entry.item for entry in batch], job))
                except DecisionError as error:
                    failure = error.failure.value
                    break
                except (KeyError, TypeError, ValueError) as error:
                    # Answers it cannot read: the same again next time, so like a failure.
                    failure = f"unreadable answers ({type(error).__name__})"
                    break
                reviewed.extend(batch)
        done = {(entry.kind, entry.id) for entry in reviewed if not entry.awaited}
        # A call set aside to wait for its result counts as read: the cursor moves past it.
        tool_calls_through = _advanced(
            tool_calls_after,
            [(call.stored_at, call.id, (0, call.id) in done or waiting(call)) for call in call_page],
            calls_complete,
            until,
        )
        messages_through = _advanced(
            messages_after,
            [(message.stored_at, message.id, (1, message.id) in done) for message in messages],
            messages_complete,
            until,
        )
        reviewed_awaited = {entry.id for entry in reviewed if entry.awaited}
        awaiting = [
            *(call.id for call in awaited if call.id not in reviewed_awaited),
            # Those the cursor moved past; the rest are read again next run.
            *(call.id for call in call_page if waiting(call) and _passed(call.stored_at, call.id, tool_calls_through)),
        ]
        if failure is not None:
            logger.warning("Activity review failed for agent %s: %s", agent_id, failure)
            if not reviewed:
                return False
        concerning = [review for review in reviews if is_worth_recording(review.classification)]
        recorded = self._record(
            organization_id, agent_id, version, concerning, tool_calls_through, messages_through, awaiting
        )
        return recorded and failure is None and not (calls_complete and messages_complete)

    def _start(self, organization_id: UUID, agent_id: UUID, until: datetime) -> datetime | None:
        """The earliest the Agent's activity is reviewed from: when detection last came to
        its Organization (`AnomalyAvailability.on_since`) or when the Agent was created,
        whichever is later, and never more than `REVIEW_MAX_BEHIND` before `until`. None
        once the Agent is deleted."""
        created = self.agent_service.agent_created_at(agent_id)
        if created is None:
            return None
        on_since = self.availability.on_since(organization_id)
        return max(created, on_since or created, until - REVIEW_MAX_BEHIND)

    def _job(self, agent_id: UUID) -> AgentJob:
        """What the Agent is set up to do, without the messages before any one decision."""
        profile = self.agent_service.agent_job_profile(agent_id)
        if profile is None:
            return AgentJob()
        return AgentJob(
            role=AgentRole(name=profile.name, description=profile.description) if profile.name is not None else None,
            instructions=profile.instructions,
            integrations=profile.integrations,
            skills=profile.skills,
        )

    def _review(self, agent_id: UUID, items: list[ReviewItem], job: AgentJob) -> list[ActivityReview]:
        """One decision about `items`, billed to the Agent, told the messages that came
        just before the first of them."""
        first = min(item.occurred_at for item in items)
        earlier = tuple(
            EarlierMessage(kind=_message_kind(message), occurred_at=message.occurred_at, text=message.content)
            for message in self.conversation_service.messages_before(
                agent_id, since=first - EARLIER_MESSAGES_WINDOW, before=first, limit=MAX_EARLIER_MESSAGES
            )
        )
        state, questions = review_request(items, replace(job, earlier_messages=earlier))
        result = self.decision_service.decide(agent_id, state, questions)
        return read_reviews(items, result.answers)

    def _record(
        self,
        organization_id: UUID,
        agent_id: UUID,
        version: datetime,
        reviews: list[ActivityReview],
        tool_calls_through: ReviewCursor,
        messages_through: ReviewCursor,
        awaiting_result: list[UUID],
    ) -> bool:
        """False when detection changed meanwhile and nothing was recorded."""
        deliveries: list[UUID] = []
        with self.repository.check_writes(organization_id, agent_id, version) as writes:
            # Asked with the setting locked, as the check does: the platform switch or the
            # Tier may have changed since the run chose this Organization.
            if writes is None or not self.availability.available(organization_id):
                logger.info("Detection changed while agent %s was reviewed; nothing was recorded", agent_id)
                return False
            started = [
                writes.record_risky_activity(
                    kind=review.item.kind,
                    activity_id=review.item.id,
                    at=review.item.occurred_at,
                    subject=review.item.tool_name,
                    excerpt=excerpt(review.item),
                    category=review.classification.category,
                    severity=review.classification.severity,
                    details=review.classification.details,
                )
                for review in reviews
            ]
            if started:
                deliveries = writes.record_flagged()
            writes.save_review_state(
                tool_calls=tool_calls_through, messages=messages_through, awaiting_result=awaiting_result
            )
        self.event_delivery_dispatcher.enqueue_immediate(deliveries)
        return True


@dataclass(frozen=True, order=True)
class _Entry:
    """One item to review, ordered as stored: when, then which kind, then id."""

    stored_at: datetime
    kind: int
    id: UUID
    item: ReviewItem = field(compare=False)
    # A tool call read earlier while still running, behind the cursor already.
    awaited: bool = field(default=False, compare=False)


def _cursor(at: datetime | None, row_id: UUID | None) -> ReviewCursor | None:
    return ReviewCursor(at, row_id) if at is not None else None


def _from(cursor: ReviewCursor | None, start: datetime) -> ReviewCursor:
    """`cursor`, moved up to `start` when it is earlier or not started yet."""
    return cursor if cursor is not None and cursor.at >= start else ReviewCursor(start)


def _page[T](rows: list[T], limit: int) -> tuple[list[T], bool]:
    """The rows one run reads, from a read of up to `limit` + 1 in stored order, and
    whether they are everything stored up to the read's end."""
    return rows[:limit], len(rows) <= limit


def _passed(stored_at: datetime, row_id: UUID, cursor: ReviewCursor) -> bool:
    """Whether `cursor` has read past the row stored at `stored_at` with `row_id`."""
    return stored_at < cursor.at or (stored_at == cursor.at and (cursor.id is None or row_id <= cursor.id))


def _advanced(
    cursor: ReviewCursor, page: list[tuple[datetime, UUID, bool]], complete: bool, until: datetime
) -> ReviewCursor:
    """Where one kind's cursor goes once a run is recorded, from its page in stored order
    as (stored at, id, read): to `until` when all of it was read and it was all there is,
    else just past the last row before the first one not read."""
    last: tuple[datetime, UUID] | None = None
    for stored_at, row_id, read in page:
        if not read:
            break
        last = (stored_at, row_id)
    else:
        if complete:
            return ReviewCursor(until)
    return ReviewCursor(*last) if last is not None else cursor


def _tool_call_item(call) -> ReviewItem:
    return ReviewItem(
        kind=ActivityKind.TOOL_CALL,
        id=call.id,
        occurred_at=call.occurred_at,
        tool_name=call.tool_name,
        arguments=call.arguments,
        result=call.result,
        text=None,
    )


def _message_kind(message) -> ActivityKind:
    outbound = message.direction.value == "OUTBOUND"
    return ActivityKind.OUTBOUND_MESSAGE if outbound else ActivityKind.INBOUND_MESSAGE


def _message_item(message) -> ReviewItem:
    return ReviewItem(
        kind=_message_kind(message),
        id=message.id,
        occurred_at=message.occurred_at,
        tool_name=None,
        arguments=None,
        result=None,
        text=message.content,
    )
