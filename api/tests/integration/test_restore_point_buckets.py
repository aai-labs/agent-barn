"""Restore-point buckets and Job keys against a real Garage."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid7

import pytest
from botocore.exceptions import ClientError
from hamcrest import assert_that, equal_to, has_length, is_in, none, not_none
from sqlmodel import Session, select

from api.core.config import Config
from api.domains.agents.models import Agent
from api.domains.restore_points.buckets import RestorePointBucketRepository, RestorePointStorageUnavailable, bucket_name
from api.domains.restore_points.garage import JOB_KEY_PREFIX, RestorePointBuckets
from api.domains.restore_points.models import RestorePointBucket
from api.infrastructure.s3.connection import garage_s3_client
from api.infrastructure.s3.multipart import MIN_PART_SIZE, ByteBudgetExceeded, MultipartWriter
from api.tests.core.givenpy import given
from api.tests.core.modules import set_env_variable
from api.tests.helpers.artifacts import garage_storage
from api.tests.integration.test_workflows import _GIVEN
from api.tests.steps.agent import there_is_an_agent

PART = MIN_PART_SIZE


@pytest.fixture(scope="module")
def storage():
    with garage_storage() as fixture:
        yield fixture


def restore_point_buckets(context, provider) -> RestorePointBuckets:
    return RestorePointBuckets(
        context.injector.get(RestorePointBucketRepository), context.injector.get(Config), provider
    )


def delete_agent_now(context):
    """Soft-delete the Agent and make its bucket due for the next pass straight away."""
    with Session(context.postgres_delegate.engine) as session:
        agent = session.get_one(Agent, context.agent.id)
        agent.deleted_at = datetime.now(UTC)
        session.add(agent)
        for row in session.exec(select(RestorePointBucket)).all():
            row.retry_at = datetime.now(UTC) - timedelta(seconds=1)
            session.add(row)
        session.commit()


def job_client(env, key):
    return garage_s3_client(env["ARTIFACT_S3_ENDPOINT_URL"], key.access_key, key.secret_key)


def upload(client, bucket, key, data, **options):
    with MultipartWriter(client, bucket, key, part_size=PART, **options) as writer:
        writer.write(data)
    return writer.result


def assert_denied(call):
    with pytest.raises(ClientError) as denied:
        call()
    assert_that(denied.value.response["ResponseMetadata"]["HTTPStatusCode"], is_in((403, 404)))


def test_the_first_restore_point_creates_an_isolated_bucket_with_quota_and_upload_cleanup(storage):
    env, provider = storage
    with given([set_env_variable(env), *_GIVEN]) as context:
        buckets = restore_point_buckets(context, provider)

        row = buckets.ready(context.agent.id, context.agent.organization_id)

        assert_that(row.state, equal_to("READY"))
        assert_that(row.name, equal_to(bucket_name(context.agent.id)))
        info = provider.bucket(row.provider_id)
        config = context.injector.get(Config)
        assert_that(info["quotas"]["maxSize"], equal_to(config.restore_point_max_bytes_per_agent))
        assert_that(info["lifecycleRules"][0]["AbortIncompleteMultipartUpload"], equal_to({"DaysAfterInitiation": 1}))
        key = provider.key(row.access_key)
        assert_that(key["permissions"], equal_to({"createBucket": False}))
        assert_that(key["buckets"], has_length(1))
        # Asking again reuses the same bucket.
        again = buckets.ready(context.agent.id, context.agent.organization_id)
        assert_that((again.id, again.provider_id), equal_to((row.id, row.provider_id)))


@pytest.mark.parametrize("limit_gib", [2, 8])
def test_a_changed_storage_limit_reaches_an_existing_bucket(storage, limit_gib):
    env, provider = storage
    with given([set_env_variable(env), *_GIVEN]) as context:
        buckets = restore_point_buckets(context, provider)
        buckets.config = buckets.config.model_copy(update={"restore_point_max_bytes_per_agent": 4 * 1024**3})
        row = buckets.ready(context.agent.id, context.agent.organization_id)
        assert_that(provider.bucket(row.provider_id)["quotas"]["maxSize"], equal_to(4 * 1024**3))

        buckets.config = buckets.config.model_copy(update={"restore_point_max_bytes_per_agent": limit_gib * 1024**3})
        buckets.ready(context.agent.id, context.agent.organization_id)

        assert_that(provider.bucket(row.provider_id)["quotas"]["maxSize"], equal_to(limit_gib * 1024**3))


def test_a_bucket_that_failed_is_tried_again_at_once_for_a_capture_but_not_by_the_pass(storage, monkeypatch):
    env, provider = storage
    with given([set_env_variable(env), *_GIVEN]) as context:
        buckets = restore_point_buckets(context, provider)
        with monkeypatch.context() as garage_down:
            garage_down.setattr(provider, "import_key", Mock(side_effect=OSError("Garage is down")))
            with pytest.raises(RestorePointStorageUnavailable):
                buckets.ready(context.agent.id, context.agent.organization_id)
        with Session(context.postgres_delegate.engine) as session:
            row = session.exec(select(RestorePointBucket)).one()
            row.retry_at = datetime.now(UTC) + timedelta(hours=1)
            session.add(row)
            session.commit()
            bucket_id = row.id

        assert_that(buckets.process(bucket_id), equal_to(False))
        assert_that(buckets.ready(context.agent.id, context.agent.organization_id).state, equal_to("READY"))


def test_a_job_key_reaches_its_own_agents_bucket_and_nothing_else(storage):
    env, provider = storage
    with given([set_env_variable(env), *_GIVEN]) as context:
        buckets = restore_point_buckets(context, provider)
        mine = buckets.ready(context.agent.id, context.agent.organization_id)
        there_is_an_agent()(context)
        other = buckets.ready(context.agent.id, context.agent.organization_id)
        restore_point_id = uuid7()

        key = buckets.issue_job_key(mine, f"rp-cap-{restore_point_id}", timedelta(minutes=30))
        client = job_client(env, key)
        data = b"archive " * (PART // 4)
        uploaded = upload(client, key.bucket, f"{restore_point_id}/archive.tar.zst", data)

        stored = buckets.objects(buckets.buckets.credentials(mine)).head(f"{restore_point_id}/archive.tar.zst")
        assert stored is not None
        assert_that((stored.size, stored.etag), equal_to((len(data), uploaded.etag)))
        assert_that(provider.key(key.access_key)["name"], equal_to(f"{JOB_KEY_PREFIX}rp-cap-{restore_point_id}"))
        for target in (other.name, other.provider_id):
            assert_denied(lambda target=target: job_client(env, key).put_object(Bucket=target, Key="x", Body=b"x"))
            assert_denied(lambda target=target: client.list_objects_v2(Bucket=target))
        assert_denied(lambda: client.create_bucket(Bucket="job-cannot-create"))

        buckets.revoke_job_key(key.access_key)

        assert_that(provider.key(key.access_key), none())
        assert_denied(lambda: client.put_object(Bucket=key.bucket, Key="after-revoke", Body=b"x"))


def test_an_expired_job_key_is_refused(storage):
    env, provider = storage
    with given([set_env_variable(env), *_GIVEN]) as context:
        buckets = restore_point_buckets(context, provider)
        row = buckets.ready(context.agent.id, context.agent.organization_id)

        key = buckets.issue_job_key(row, f"rp-cap-{uuid7()}", timedelta(seconds=-1))

        assert_denied(lambda: job_client(env, key).put_object(Bucket=key.bucket, Key="late", Body=b"x"))


def test_garage_refuses_an_over_quota_archive_only_once_every_byte_is_sent(storage):
    env, provider = storage
    with given([set_env_variable(env), *_GIVEN]) as context:
        buckets = restore_point_buckets(context, provider)
        row = buckets.ready(context.agent.id, context.agent.organization_id)
        provider.set_bucket_quota(row.provider_id, 2 * PART)
        key = buckets.issue_job_key(row, f"rp-cap-{uuid7()}", timedelta(minutes=30))
        client = job_client(env, key)
        objects = buckets.objects(buckets.buckets.credentials(row))

        # Garage takes all three parts and refuses only at completion.
        with pytest.raises(ClientError, match="quota"):
            upload(client, key.bucket, "quota/archive", b"x" * (3 * PART))
        # The Job's own budget stops the same upload before its last part is sent.
        with pytest.raises(ByteBudgetExceeded):
            upload(client, key.bucket, "budget/archive", b"x" * (3 * PART), max_bytes=2 * PART)

        assert_that(objects.head("quota/archive"), none())
        assert_that(objects.head("budget/archive"), none())
        assert_that(list(objects.unfinished_uploads()), equal_to([]))


def test_a_deleted_agents_bucket_is_emptied_and_removed_with_every_key(storage):
    env, provider = storage
    with given([set_env_variable(env), *_GIVEN]) as context:
        buckets = restore_point_buckets(context, provider)
        row = buckets.ready(context.agent.id, context.agent.organization_id)
        key = buckets.issue_job_key(row, f"rp-cap-{uuid7()}", timedelta(minutes=30))
        client = job_client(env, key)
        upload(client, key.bucket, "kept/archive", b"x" * 100)
        client.create_multipart_upload(Bucket=key.bucket, Key="abandoned/archive")
        delete_agent_now(context)

        assert_that(buckets.buckets.due(100), equal_to([row.id]))
        buckets.process(row.id)

        with Session(context.postgres_delegate.engine) as session:
            reclaimed = session.exec(select(RestorePointBucket).where(RestorePointBucket.id == row.id)).one()
        assert_that((reclaimed.state, reclaimed.secret_key_encrypted), equal_to(("DELETED", "")))
        assert_that(provider.bucket(row.provider_id), none())
        assert_that(provider.key(row.access_key), none())
        assert_that(provider.key(key.access_key), none())


def test_a_bucket_another_key_can_reach_is_not_reclaimed(storage):
    env, provider = storage
    with given([set_env_variable(env), *_GIVEN]) as context:
        buckets = restore_point_buckets(context, provider)
        row = buckets.ready(context.agent.id, context.agent.organization_id)
        stranger = provider.create_key("not-a-restore-point-job", datetime.now(UTC) + timedelta(hours=1))
        provider.allow_bucket_key(row.provider_id, stranger["accessKeyId"])
        delete_agent_now(context)

        buckets.process(row.id)

        with Session(context.postgres_delegate.engine) as session:
            kept = session.exec(select(RestorePointBucket).where(RestorePointBucket.id == row.id)).one()
        assert_that((kept.state, kept.last_error), equal_to(("DELETING", "ValueError")))
        assert_that(provider.bucket(row.provider_id), not_none())
        assert_that(provider.key(stranger["accessKeyId"]), not_none())
