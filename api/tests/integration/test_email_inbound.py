import base64
import hashlib
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import status
from hamcrest import assert_that, contains_string, empty, equal_to, has_length, is_, not_
from injector import Module, provider, singleton
from sqlmodel import Session, col, select

from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.artifacts.buckets import bucket_name
from api.domains.artifacts.models import Artifact, ArtifactBucket
from api.domains.artifacts.storage import ArtifactDownload, ArtifactStorage
from api.domains.communications.email_attachments import NOT_CONFIGURED, OVER_BUDGET
from api.domains.communications.gateway_service import CommunicationsGatewayService
from api.domains.communications.models import (
    CommunicationConnection,
    CommunicationDelivery,
    CommunicationDeliveryStatus,
    CommunicationDirection,
)
from api.domains.communications.plugins.base import ATTACHED_FILES_HEADER
from api.domains.communications.plugins.email import INBOUND_FRAMING, REFUSED_FILES_HEADER
from api.domains.communications.processor import OutboundCommunicationProcessor
from api.domains.conversations.models import AgentChatMessage, ConversationType, MessageDirection
from api.domains.ingest.models import IngestCommunicationEventBatch, IngestNativeTranscriptMessage
from api.domains.ingest.service import IngestService
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.email.client import EmailClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import (
    create_test_client,
    prepare_api_server,
    prepare_communications_server,
    prepare_injector,
    set_env_variable,
)
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

INBOUND_SECRET = "inbound-secret"
INBOUND_PATH = "/communications/v1/webhooks/email/inbound"
CUSTOMER = "jane@acme.test"
MESSAGE_ID = "<abc123@acme.test>"

_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "AGENT_EMAIL_DOMAIN": "agents.agentbarn.test",
            "EMAIL_INBOUND_SECRET": INBOUND_SECRET,
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    prepare_communications_server(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_an_agent(status=AgentStatus.RUNNING),
]


def _auth(context) -> dict[str, str]:
    return {"Authorization": f"Bearer {context.access_token}"}


def _create_email_connection(context, allowed_senders: list[str] | None = None) -> str:
    response = context.client.post(
        f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/connections",
        json={
            "platform_key": "email",
            "display_name": "Email",
            "settings": {
                "sender_policy": "allowlist",
                "allowed_senders": allowed_senders if allowed_senders is not None else [CUSTOMER],
            },
            "credentials": {},
        },
        headers=_auth(context),
    )
    assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
    return response.json()["managed_address"]


def _payload(to: str, **overrides) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "to": to,
        "from": CUSTOMER,
        "from_name": "Jane Customer",
        "subject": "Question about pricing",
        "text": "What does the team plan cost?",
        "message_id": MESSAGE_ID,
        "in_reply_to": "",
        "references": [],
        "auto_submitted": "",
        "precedence": "",
        "list_id": "",
        "received_at": "2026-08-31T10:00:00+00:00",
    }
    payload.update(overrides)
    return payload


def _post(context, payload: dict[str, Any], secret: str = INBOUND_SECRET):
    return context.client.post(
        INBOUND_PATH,
        json=payload,
        headers={"Authorization": f"Bearer {secret}"},
    )


def _deliveries(context) -> list[CommunicationDelivery]:
    delegate = context.injector.get(PostgresRepositoryDelegate)
    with Session(delegate.engine) as session:
        return list(
            session.exec(
                select(CommunicationDelivery).where(
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND
                )
            ).all()
        )


def _runtime_auth(context) -> dict[str, str]:
    runtime_key = "runtime-communications-key"
    agent_repository: AgentRepository = context.injector.get(AgentRepository)
    context.agent.communication_key_encrypted = encrypt_token(runtime_key, TEST_ENCRYPTION_KEY)
    agent_repository.save(context.agent)
    return {
        "Authorization": f"Bearer {runtime_key}",
        "X-AgentBarn-Communications-Version": "1",
    }


def test_mail_to_an_agent_address_becomes_a_pending_delivery() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)

        with when("the inbound worker posts a parsed message"):
            response = _post(context, _payload(address))

        with then("it is accepted and queued for the running agent"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            [delivery] = _deliveries(context)
            assert_that(delivery.status, equal_to(CommunicationDeliveryStatus.PENDING))
            assert_that(delivery.idempotency_key, equal_to(MESSAGE_ID))


def test_the_stored_message_is_located_on_the_sender_and_carries_the_subject() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)

        with when("the inbound worker posts a parsed message"):
            _post(context, _payload(address))

        with then("the conversation is the correspondent, and the stored message is only what they wrote"):
            delegate = context.injector.get(PostgresRepositoryDelegate)
            with Session(delegate.engine) as session:
                [message] = session.exec(select(AgentChatMessage)).all()
                [delivery] = _deliveries(context)
            assert_that(message.channel_id, equal_to(CUSTOMER))
            assert_that(message.sender_id, equal_to(CUSTOMER))
            assert_that(message.sender_name, equal_to("Jane Customer"))
            assert_that(message.content, equal_to("What does the team plan cost?"))
            assert_that(
                delivery.envelope["provider_metadata"]["subject"],
                equal_to("Question about pricing"),
            )


def test_an_email_claim_disables_progress_updates_and_frames_the_runtime_prompt() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)
        _post(context, _payload(address))

        with when("the email agent claims its pending delivery"):
            response = context.communications_client.post(
                f"/communications/v1/agents/{context.agent.id}/deliveries/claim",
                headers=_runtime_auth(context),
            )

        with then("the runtime receives the email-safe delivery contract"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            delivery = response.json()
            assert_that(delivery["progress_updates"], is_(False))
            assert_that(delivery["answer"], equal_to("What does the team plan cost?"))
            assert_that(
                delivery["envelope"]["text"],
                equal_to(
                    f"{INBOUND_FRAMING}\n\nFrom: Jane Customer <{CUSTOMER}>\n"
                    "Subject: Question about pricing\n\nWhat does the team plan cost?"
                ),
            )


def test_a_reply_copies_the_allowed_people_the_sender_copied() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context, allowed_senders=["@acme.test"])
        _post(
            context,
            _payload(address, header_to=[address], cc=["Lead@acme.test", "outsider@elsewhere.test"]),
        )
        runtime = _runtime_auth(context)
        claimed = context.communications_client.post(
            f"/communications/v1/agents/{context.agent.id}/deliveries/claim", headers=runtime
        ).json()

        with when("the agent replies and the reply is sent"):
            context.communications_client.post(
                f"/communications/v1/agents/{context.agent.id}/deliveries/{claimed['delivery_id']}/replies",
                json={"idempotency_key": "reply-1", "text": "It is 40 EUR per seat."},
                headers=runtime,
            )
            with patch.object(EmailClient, "send", autospec=True) as send:
                context.injector.get(OutboundCommunicationProcessor).process_one()

        with then("the agent was told who is copied, and only the allowed colleague is"):
            assert_that(claimed["envelope"]["text"], contains_string("Cc: lead@acme.test\n"))
            assert_that(claimed["envelope"]["text"], not_(contains_string("outsider@elsewhere.test")))
            email = send.call_args.args[1]
            assert_that(email.to_email, equal_to(CUSTOMER))
            assert_that(email.cc, equal_to(["lead@acme.test"]))


def test_a_wrong_shared_secret_is_rejected() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)

        with when("the request presents the wrong secret"):
            response = _post(context, _payload(address), secret="not-the-secret")

        with then("it is unauthorized and nothing is stored"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
            assert_that(_deliveries(context), is_(empty()))


def test_a_missing_authorization_header_is_rejected() -> None:
    with given(_GIVEN) as context:
        _create_email_connection(context)

        with when("the request carries no credential at all"):
            response = context.client.post(INBOUND_PATH, json=_payload("whatever@x.test"))

        with then("the route refuses it"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_mail_to_an_unknown_address_is_accepted_without_revealing_that_it_is_unknown() -> None:
    with given(_GIVEN) as context:
        _create_email_connection(context)

        with when("mail arrives for an address that was never allocated"):
            response = _post(context, _payload("agent+nobody-0000@agents.agentbarn.test"))

        with then("the worker sees the same 202 as a delivered message, and nothing is stored"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(response.json()["accepted"], is_(empty()))
            assert_that(_deliveries(context), is_(empty()))


def test_mail_to_a_released_address_no_longer_reaches_the_agent() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)
        connections = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/connections",
            headers=_auth(context),
        ).json()
        connection = next(item for item in connections if item["platform_key"] == "email")
        context.client.delete(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}"
            f"/connections/{connection['id']}?revision={connection['revision']}",
            headers=_auth(context),
        )

        with when("mail arrives for the retired connection's address"):
            response = _post(context, _payload(address))

        with then("it is silently dropped"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(_deliveries(context), is_(empty()))


def test_a_retried_message_creates_one_delivery() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)

        with when("the worker delivers the same message twice"):
            first = _post(context, _payload(address))
            second = _post(context, _payload(address))

        with then("the second is recognised as a duplicate of the first"):
            assert_that(_deliveries(context), has_length(1))
            first_accepted = first.json()["accepted"][0]
            second_accepted = second.json()["accepted"][0]
            assert_that(second_accepted["delivery_id"], equal_to(first_accepted["delivery_id"]))
            assert_that(second_accepted["duplicate"], is_(True))


def test_a_sender_outside_the_allowlist_is_dropped_before_persistence() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context, allowed_senders=["@trusted.test"])

        with when("an unlisted sender writes in"):
            response = _post(context, _payload(address))

        with then("nothing is stored"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(_deliveries(context), is_(empty()))


def test_automated_mail_is_dropped_before_persistence() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)

        with when("an out-of-office autoresponder replies"):
            response = _post(context, _payload(address, auto_submitted="auto-replied"))

        with then("the loop is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(_deliveries(context), is_(empty()))


def test_the_address_resolves_regardless_of_the_case_the_sender_typed() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)

        with when("the recipient address arrives upper-cased"):
            response = _post(context, _payload(address.upper()))

        with then("it still reaches the agent"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(_deliveries(context), has_length(1))


def test_mail_for_another_agents_address_never_reaches_this_one() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)
        other_local_part = address.split("+")[1].split("@")[0]

        with when("a near-miss local part arrives"):
            response = _post(context, _payload(f"agent+{other_local_part}x@agents.agentbarn.test"))

        with then("no delivery is created for the real address"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(_deliveries(context), is_(empty()))


def test_a_delivery_is_bound_to_the_connection_that_owns_the_address() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)
        connections = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/connections",
            headers=_auth(context),
        ).json()
        connection_id = UUID(next(item for item in connections if item["platform_key"] == "email")["id"])

        with when("mail arrives"):
            _post(context, _payload(address))

        with then("the delivery is attributed to that connection and agent"):
            [delivery] = _deliveries(context)
            assert_that(delivery.connection_id, equal_to(connection_id))
            assert_that(delivery.agent_id, equal_to(context.agent.id))
            assert_that(delivery.organization_id, equal_to(context.organization.id))
            assert_that(delivery.envelope, is_(not_(equal_to({}))))


def test_email_compatibility_ingress_shares_authentication_and_idempotency_with_product_api() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)
        compat = context.communications_client.post(
            INBOUND_PATH,
            json=_payload(address),
            headers={"Authorization": f"Bearer {INBOUND_SECRET}"},
        )
        public = _post(context, _payload(address))
        unauthorized = context.communications_client.post(
            INBOUND_PATH,
            json=_payload(address),
            headers={"Authorization": "Bearer wrong"},
        )
        assert compat.status_code == status.HTTP_202_ACCEPTED
        assert public.status_code == status.HTTP_202_ACCEPTED
        assert unauthorized.status_code == status.HTTP_401_UNAUTHORIZED
        assert len(_deliveries(context)) == 1


def test_email_address_cannot_admit_work_to_a_native_connection() -> None:
    with given(_GIVEN) as context:
        address = _create_email_connection(context)
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            connection = session.exec(
                select(CommunicationConnection).where(
                    col(CommunicationConnection.agent_id) == context.agent.id,
                    col(CommunicationConnection.platform_key) == "email",
                )
            ).one()
            connection.platform_key = "slack"
            session.add(connection)
            session.commit()
        for client in (context.client, context.communications_client):
            response = client.post(
                INBOUND_PATH, json=_payload(address), headers={"Authorization": f"Bearer {INBOUND_SECRET}"}
            )
            assert response.status_code == status.HTTP_202_ACCEPTED
            assert response.json() == {"accepted": []}
        assert _deliveries(context) == []


CONTRACT_PAYLOAD = (
    Path(__file__).resolve().parents[3] / "workers" / "email-inbound" / "contract" / "inbound-payload.json"
)
ATTACHED_EMAIL = b"From: Sales <sales@vendor.test>\nSubject: Quote\n\nTeam plan: 40 EUR per seat per month.\n"


class _RecordingArtifactStorage(ArtifactStorage):
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        # Set `answers` to a fresh Event to make storage hang until it is set.
        self.reached = threading.Semaphore(0)
        self.answers: threading.Event | None = None

    def put(self, artifact: Artifact, content: bytes) -> None:
        self.reached.release()
        if self.answers is not None:
            assert self.answers.wait(20)
        self.objects[artifact.object_key] = content

    def issue_download(self, artifact: Artifact, seconds: int) -> str:
        raise AssertionError("Email ingress never signs downloads")

    def download(self, artifact: Artifact, access: str) -> ArtifactDownload:
        raise AssertionError("Email ingress never streams files")

    def delete(self, artifact: Artifact) -> None:
        raise AssertionError("Email ingress never deletes files")


class _ArtifactStorageModule(Module):
    @provider
    @singleton
    def provide_artifact_storage(self) -> ArtifactStorage:
        return _RecordingArtifactStorage()


def _attachment_given(**environment: str) -> list:
    return [
        set_env_variable(
            {
                "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
                "LITELLM_BASE_URL": "http://litellm:4000",
                "LITELLM_SECRET_NAME": "litellm",
                "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
                "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
                "AGENT_EMAIL_DOMAIN": "agents.agentbarn.test",
                "EMAIL_INBOUND_SECRET": INBOUND_SECRET,
                "ARTIFACT_S3_ENDPOINT_URL": "http://garage.invalid",
                **environment,
            }
        ),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule(), _ArtifactStorageModule()]),
        *_GIVEN[2:],
    ]


_ATTACHMENT_GIVEN = _attachment_given()


def _storage_is_ready(context) -> None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        session.add(
            ArtifactBucket(
                organization_id=context.agent.organization_id,
                agent_id=context.agent.id,
                name=bucket_name(context.agent.id),
                access_key=f"key-{context.agent.id.hex}",
                secret_key_encrypted="unused",
                state="READY",
                retry_at=datetime.now(UTC),
            )
        )
        session.commit()


def _attachment(filename: str, content_type: str, content: bytes | str) -> dict[str, str]:
    encoded = content if isinstance(content, str) else base64.b64encode(content).decode("ascii")
    return {"filename": filename, "content_type": content_type, "content": encoded}


def _artifacts(context) -> list[Artifact]:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        return list(session.exec(select(Artifact)).all())


def _claimed_prompt(context) -> str:
    response = context.communications_client.post(
        f"/communications/v1/agents/{context.agent.id}/deliveries/claim",
        headers=_runtime_auth(context),
    )
    assert_that(response.status_code, equal_to(status.HTTP_200_OK))
    return response.json()["envelope"]["text"]


def test_an_attached_email_reaches_the_runtime_as_a_file_it_can_retrieve() -> None:
    with given(_ATTACHMENT_GIVEN) as context:
        address = _create_email_connection(context)
        _storage_is_ready(context)

        with when("a message arrives with an email attached to it"):
            response = _post(
                context, _payload(address, attachments=[_attachment("Quote.eml", "message/rfc822", ATTACHED_EMAIL)])
            )

        with then("the attached email is kept as the agent's file and named to the runtime by its id"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            [artifact] = _artifacts(context)
            assert_that(
                (artifact.state, artifact.filename, artifact.content_type, artifact.agent_id),
                equal_to(("READY", "Quote.eml", "message/rfc822", context.agent.id)),
            )
            storage = context.injector.get(ArtifactStorage)
            assert_that(storage.objects[artifact.object_key], equal_to(ATTACHED_EMAIL))
            prompt = _claimed_prompt(context)
            assert_that(prompt, contains_string("What does the team plan cost?"))
            assert_that(
                prompt,
                contains_string(
                    f"{ATTACHED_FILES_HEADER}\n- Quote.eml (message/rfc822, {len(ATTACHED_EMAIL)} bytes): "
                    f"id {artifact.id}"
                ),
            )


def test_a_refused_sender_cannot_write_files_into_the_agents_storage() -> None:
    with given(_ATTACHMENT_GIVEN) as context:
        address = _create_email_connection(context, allowed_senders=["@trusted.test"])
        _storage_is_ready(context)

        with when("a sender outside the allowlist attaches a file"):
            _post(context, _payload(address, attachments=[_attachment("Quote.eml", "message/rfc822", ATTACHED_EMAIL)]))

        with then("nothing is stored and nothing is delivered"):
            assert_that(_artifacts(context), empty())
            assert_that(context.injector.get(ArtifactStorage).objects, empty())
            assert_that(_deliveries(context), empty())


def test_a_file_that_cannot_be_kept_is_named_to_the_agent_with_the_reason() -> None:
    with given(_ATTACHMENT_GIVEN) as context:
        address = _create_email_connection(context)
        _storage_is_ready(context)

        with when("one attachment is readable and one is not"):
            _post(
                context,
                _payload(
                    address,
                    attachments=[
                        _attachment("quote.pdf", "application/pdf", b"%PDF-1.7 quote"),
                        _attachment("broken.docx", "application/msword", "not base64!"),
                    ],
                ),
            )

        with then("the readable file is delivered and the other is named so the reply can say so"):
            [artifact] = _artifacts(context)
            prompt = _claimed_prompt(context)
            assert_that(prompt, contains_string(f"- quote.pdf (application/pdf, 14 bytes): id {artifact.id}"))
            assert_that(
                prompt,
                contains_string(f"{REFUSED_FILES_HEADER}\n- broken.docx: the file could not be read from the email"),
            )


def test_an_email_never_provisions_storage_for_an_agent_that_has_none() -> None:
    with given(_ATTACHMENT_GIVEN) as context:
        address = _create_email_connection(context)

        with when("an attachment arrives for an agent whose storage nobody has provisioned"):
            response = _post(
                context, _payload(address, attachments=[_attachment("quote.pdf", "application/pdf", b"%PDF")])
            )

        with then("no storage is requested, and the message is delivered naming the file it could not keep"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                assert_that(session.exec(select(ArtifactBucket)).all(), empty())
            assert_that(_artifacts(context), empty())
            assert_that(_claimed_prompt(context), contains_string(f"- quote.pdf: {NOT_CONFIGURED}"))


def test_a_file_the_agent_already_holds_from_a_workflow_is_delivered_not_refused() -> None:
    with given(_ATTACHMENT_GIVEN) as context:
        address = _create_email_connection(context)
        _storage_is_ready(context)
        content = b"%PDF report"
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            held = Artifact(
                organization_id=context.agent.organization_id,
                agent_id=context.agent.id,
                filename="report.pdf",
                content_type="application/pdf",
                size=len(content),
                checksum=hashlib.sha256(content).hexdigest(),
                state="READY",
                bucket=bucket_name(context.agent.id),
                object_key="workflow/report.pdf",
                published_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(days=1),
                source="workflow",
                attempt_id=uuid4(),
            )
            session.add(held)
            session.commit()
            held_id = held.id

        with when("a sender emails the very file one of the agent's workflows published"):
            _post(context, _payload(address, attachments=[_attachment("report.pdf", "application/pdf", content)]))

        with then("the agent is handed the file it already holds, and nothing is written"):
            prompt = _claimed_prompt(context)
            assert_that(prompt, contains_string(f"- report.pdf (application/pdf, {len(content)} bytes): id {held_id}"))
            assert_that(prompt, not_(contains_string(REFUSED_FILES_HEADER)))
            assert_that(context.injector.get(ArtifactStorage).objects, empty())


def test_an_agent_address_keeps_no_more_emailed_bytes_in_a_day_than_its_budget() -> None:
    with given(_attachment_given(EMAIL_ATTACHMENT_DAILY_BYTES="10")) as context:
        address = _create_email_connection(context)
        _storage_is_ready(context)
        _post(context, _payload(address, attachments=[_attachment("first.pdf", "application/pdf", b"123456")]))

        with when("a second message would take the address past its daily budget"):
            response = _post(
                context,
                _payload(
                    address,
                    message_id="<second@acme.test>",
                    attachments=[
                        _attachment("second.pdf", "application/pdf", b"abcdef"),
                        _attachment("small.pdf", "application/pdf", b"abcd"),
                    ],
                ),
            )

        with then("the file that does not fit is refused by name and the message is still delivered"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(
                sorted(artifact.filename for artifact in _artifacts(context)), equal_to(["first.pdf", "small.pdf"])
            )
            assert_that(_deliveries(context), has_length(2))
            first_message, second_message = _claimed_prompt(context), _claimed_prompt(context)
            assert_that(first_message, not_(contains_string(REFUSED_FILES_HEADER)))
            assert_that(second_message, contains_string(f"{REFUSED_FILES_HEADER}\n- second.pdf: {OVER_BUDGET}"))


def test_the_workers_own_payload_delivers_its_file_and_names_what_the_worker_left_out() -> None:
    with given(_ATTACHMENT_GIVEN) as context:
        address = _create_email_connection(context)
        _storage_is_ready(context)
        contract = json.loads(CONTRACT_PAYLOAD.read_text(encoding="utf-8"))

        with when("the payload the Worker builds from the contract message arrives, plus a part it could not read"):
            contract["skipped_attachments"].append(
                {"filename": "scan.tiff", "content_type": "image/tiff", "reason": "unreadable"}
            )
            _post(context, {**contract, "to": address})

        with then("the attached email and the logo the body shows are both files, and the other is refused"):
            files = sorted((artifact.filename, artifact.content_type) for artifact in _artifacts(context))
            assert_that(files, equal_to([("Quote.eml", "message/rfc822"), ("logo.png", "image/png")]))
            prompt = _claimed_prompt(context)
            assert_that(prompt, contains_string("- logo.png (image/png, 8 bytes): id "))
            assert_that(
                prompt,
                contains_string(f"{REFUSED_FILES_HEADER}\n- scan.tiff: the file could not be read from the email"),
            )


def test_a_retried_message_is_answered_once_and_its_files_are_not_stored_again() -> None:
    with given(_ATTACHMENT_GIVEN) as context:
        address = _create_email_connection(context)
        _storage_is_ready(context)
        _post(context, _payload(address, attachments=[_attachment("quote.pdf", "application/pdf", b"%PDF first")]))

        with when("the sender's server delivers the same Message-ID again"):
            response = _post(
                context, _payload(address, attachments=[_attachment("quote.pdf", "application/pdf", b"%PDF again")])
            )

        with then("it is recognised as the same message before any file is stored"):
            assert_that(response.json()["accepted"][0]["duplicate"], is_(True))
            assert_that(_deliveries(context), has_length(1))
            assert_that([artifact.size for artifact in _artifacts(context)], equal_to([len(b"%PDF first")]))


def _accept_while_storage_hangs(context, first: dict[str, Any], second: dict[str, Any]) -> list[Any]:
    """Deliver `second` while `first` is still writing its file; returns what each was answered."""
    service = context.injector.get(CommunicationsGatewayService)
    storage = context.injector.get(ArtifactStorage)
    storage.answers = threading.Event()
    answers: list[Any] = [None, None]

    def deliver(slot: int, payload: dict[str, Any]) -> None:
        answers[slot] = service.accept_email_inbound(payload, f"Bearer {INBOUND_SECRET}")

    deliveries = [
        threading.Thread(target=deliver, args=(slot, payload)) for slot, payload in enumerate([first, second])
    ]
    try:
        deliveries[0].start()
        assert storage.reached.acquire(timeout=10)
        deliveries[1].start()
        # The second is answered while the first still writes, unless it is writing too.
        deliveries[1].join(timeout=3)
    finally:
        storage.answers.set()
        for delivery in deliveries:
            delivery.join(timeout=20)
    return answers


def test_two_messages_arriving_together_cannot_both_spend_the_same_budget() -> None:
    with given(_attachment_given(EMAIL_ATTACHMENT_DAILY_BYTES="10")) as context:
        address = _create_email_connection(context)
        _storage_is_ready(context)

        with when("a second message arrives while the first is still storing its file"):
            _accept_while_storage_hangs(
                context,
                _payload(address, attachments=[_attachment("first.pdf", "application/pdf", b"123456")]),
                _payload(
                    address,
                    message_id="<second@acme.test>",
                    attachments=[_attachment("second.pdf", "application/pdf", b"abcdef")],
                ),
            )

        with then("the first had already taken its bytes, so the second's file is refused, not stored too"):
            assert_that([artifact.filename for artifact in _artifacts(context)], equal_to(["first.pdf"]))
            prompts = [_claimed_prompt(context), _claimed_prompt(context)]
            assert_that(
                [REFUSED_FILES_HEADER in prompt for prompt in sorted(prompts, key=lambda p: "first.pdf" not in p)],
                equal_to([False, True]),
            )
            assert_that("\n".join(prompts), contains_string(f"- second.pdf: {OVER_BUDGET}"))


def test_a_retry_overlapping_the_first_attempt_stores_nothing_and_the_agent_gets_the_files() -> None:
    with given(_ATTACHMENT_GIVEN) as context:
        address = _create_email_connection(context)
        _storage_is_ready(context)
        message = _payload(address, attachments=[_attachment("quote.pdf", "application/pdf", b"%PDF")])

        with when("the same Message-ID is delivered again while the first attempt is still storing its file"):
            first, retry = _accept_while_storage_hangs(context, message, dict(message))

        with then("the retry is answered as a duplicate at once, and the one delivery carries the file"):
            assert_that((first[0].duplicate, retry[0].duplicate), equal_to((False, True)))
            assert_that(retry[0].delivery_id, equal_to(first[0].delivery_id))
            [artifact] = _artifacts(context)
            assert_that(_deliveries(context), has_length(1))
            prompt = _claimed_prompt(context)
            assert_that(prompt, contains_string(f"- quote.pdf (application/pdf, 4 bytes): id {artifact.id}"))
            assert_that(prompt, not_(contains_string(REFUSED_FILES_HEADER)))


def test_a_message_is_not_delivered_to_the_runtime_while_its_files_are_being_stored() -> None:
    with given(_ATTACHMENT_GIVEN) as context:
        address = _create_email_connection(context)
        _storage_is_ready(context)
        storage = context.injector.get(ArtifactStorage)
        storage.answers = threading.Event()
        runtime = _runtime_auth(context)
        claim = f"/communications/v1/agents/{context.agent.id}/deliveries/claim"
        posting = threading.Thread(
            target=_post,
            args=(context, _payload(address, attachments=[_attachment("quote.pdf", "application/pdf", b"%PDF")])),
        )

        with when("the runtime asks for work while the message's file is still being written"):
            posting.start()
            try:
                assert storage.reached.acquire(timeout=10)
                early = context.communications_client.post(claim, headers=runtime)
            finally:
                storage.answers.set()
                posting.join(timeout=20)

        with then("it gets nothing until the file is stored, and then the message with its file"):
            assert_that(early.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            [artifact] = _artifacts(context)
            assert_that(_claimed_prompt(context), contains_string(f"id {artifact.id}"))


def test_a_message_the_transcript_already_names_keeps_that_name_when_its_files_arrive() -> None:
    with given(_ATTACHMENT_GIVEN) as context:
        address = _create_email_connection(context)
        _storage_is_ready(context)
        context.injector.get(IngestService).record_communication_events(
            context.agent,
            IngestCommunicationEventBatch(
                messages=[
                    IngestNativeTranscriptMessage(
                        platform="email",
                        provider_message_id=MESSAGE_ID,
                        session_key="transcript",
                        channel_id=CUSTOMER,
                        direction=MessageDirection.INBOUND,
                        conversation_type=ConversationType.DM,
                        sender_id=CUSTOMER,
                        sender_name="First",
                        channel_name="First",
                        content="What does the team plan cost?",
                        occurred_at=datetime.now(UTC),
                    )
                ]
            ),
        )

        with when("the email itself arrives with a file, naming its sender differently"):
            _post(
                context,
                _payload(
                    address, from_name="Second", attachments=[_attachment("quote.pdf", "application/pdf", b"%PDF")]
                ),
            )

        with then("the file is delivered, and the delivery names the sender as the transcript message does"):
            [delivery] = _deliveries(context)
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                message = session.get_one(AgentChatMessage, delivery.message_id)
            assert_that(delivery.envelope["attachments"], has_length(1))
            assert_that(
                (
                    message.sender_name,
                    delivery.envelope["sender"]["display_name"],
                    delivery.envelope["location"]["display_name"],
                ),
                equal_to(("First", "First", message.channel_name)),
            )
