from typing import Any
from uuid import UUID

from hamcrest import assert_that, calling, empty, equal_to, has_entries, has_key, is_not, none, raises

from api.domains.agents import restore_point_job
from api.domains.agents.builders.restore_point import (
    ARCHIVE_MOUNT_PATH,
    BACKUP_MOUNT_PATH,
    DEST_MOUNT_PATH,
    SOURCE_MOUNT_PATH,
    TARGET_MOUNT_PATH,
    GarageAccess,
    JobCredentials,
    build_capture_job,
    build_job_secret,
    build_restore_job,
    build_restore_point_pvc,
    build_transfer_job,
    capture_job_name,
    job_secret_name,
    restore_job_name,
    restore_point_id_from_name,
    restore_point_resource_name,
    transfer_job_name,
)
from api.domains.agents.restore_point_job import (
    ARCHIVE_NAME,
    ENV_ARCHIVE,
    ENV_ARCHIVE_CONTENT_BYTES,
    ENV_ARCHIVE_FORMAT,
    ENV_ARCHIVE_LIMITED_BY,
    ENV_ARCHIVE_OBJECT,
    ENV_ARCHIVE_SHA256,
    ENV_BACKUP_OBJECT,
    ENV_DEST,
    ENV_DEST_OBJECT,
    ENV_MAX_ARCHIVE_BYTES,
    ENV_MODE,
    ENV_S3_ACCESS_KEY_ID,
    ENV_S3_BUCKET,
    ENV_S3_ENDPOINT,
    ENV_S3_SECRET_ACCESS_KEY,
    LIMITED_BY_GARAGE,
    MODE_TRANSFER,
    capture,
    main,
)

_RESTORE_POINT_ID = UUID("11111111-1111-1111-1111-111111111111")
_AGENT_ID = UUID("22222222-2222-2222-2222-222222222222")
_ORG_ID = UUID("33333333-3333-3333-3333-333333333333")
_NS = "agent-farm"
_IMAGE = "registry.example.com/agentbarn-api:1.2.3"
_AGENT_PVC = "agent-22222222-2222-2222-2222-222222222222"
_JOB = "rp-cap-11111111-1111-1111-1111-111111111111"


def _env(job) -> dict[str, str]:
    container = job.spec.template.spec.containers[0]
    return {e.name: e.value for e in container.env}


def _mounts(job) -> dict[str, tuple[str, bool]]:
    container = job.spec.template.spec.containers[0]
    claims = {v.name: v.persistent_volume_claim.claim_name for v in job.spec.template.spec.volumes}
    return {m.mount_path: (claims[m.name], bool(m.read_only)) for m in container.volume_mounts}


def _capture_job(**overrides):
    kwargs: dict[str, Any] = {
        "job_name": _JOB,
        "restore_point_id": _RESTORE_POINT_ID,
        "agent_id": _AGENT_ID,
        "org_id": _ORG_ID,
        "namespace": _NS,
        "image": _IMAGE,
        "runtime": "hermes",
        "agent_pvc": _AGENT_PVC,
        "dest_pvc": restore_point_resource_name(_RESTORE_POINT_ID),
        "timeout_seconds": 900,
    }
    kwargs.update(overrides)
    return build_capture_job(**kwargs)


def _restore_job(**overrides):
    kwargs: dict[str, Any] = {
        "job_name": "rp-res-11111111-1111-1111-1111-111111111111-abc123",
        "restore_point_id": _RESTORE_POINT_ID,
        "agent_id": _AGENT_ID,
        "org_id": _ORG_ID,
        "namespace": _NS,
        "image": _IMAGE,
        "runtime": "openclaw",
        "agent_pvc": _AGENT_PVC,
        "backup_pvc": "restore-point-44444444-4444-4444-4444-444444444444",
        "archive_pvc": restore_point_resource_name(_RESTORE_POINT_ID),
        "timeout_seconds": 1800,
    }
    kwargs.update(overrides)
    return build_restore_job(**kwargs)


def test_restore_point_pvc_is_named_and_labelled_for_reclamation():
    pvc = build_restore_point_pvc(_RESTORE_POINT_ID, _AGENT_ID, _ORG_ID, _NS, "1Gi")

    assert_that(pvc.metadata.name, equal_to(f"restore-point-{_RESTORE_POINT_ID}"))
    assert_that(
        pvc.metadata.labels,
        has_entries(
            {
                "agentbarn.io/component": "restore-point",
                "agentbarn.io/agent-id": str(_AGENT_ID),
                "agentbarn.io/restore-point-id": str(_RESTORE_POINT_ID),
                "org-id": str(_ORG_ID),
            }
        ),
    )


def test_restore_point_pvc_requests_the_configured_size_as_read_write_once():
    pvc = build_restore_point_pvc(_RESTORE_POINT_ID, _AGENT_ID, _ORG_ID, _NS, "5Gi")

    assert_that(pvc.spec.access_modes, equal_to(["ReadWriteOnce"]))
    assert_that(pvc.spec.resources.requests["storage"], equal_to("5Gi"))


def test_restore_point_pvc_omits_storage_class_when_not_configured():
    assert_that(
        build_restore_point_pvc(_RESTORE_POINT_ID, _AGENT_ID, _ORG_ID, _NS, "1Gi").spec.storage_class_name, none()
    )
    assert_that(
        build_restore_point_pvc(_RESTORE_POINT_ID, _AGENT_ID, _ORG_ID, _NS, "1Gi", "").spec.storage_class_name, none()
    )
    assert_that(
        build_restore_point_pvc(
            _RESTORE_POINT_ID, _AGENT_ID, _ORG_ID, _NS, "1Gi", "local-path"
        ).spec.storage_class_name,
        equal_to("local-path"),
    )


def test_capture_job_runs_the_api_image_entrypoint_as_root():
    job = _capture_job()
    container = job.spec.template.spec.containers[0]

    assert_that(job.metadata.name, equal_to(_JOB))
    assert_that(container.image, equal_to(_IMAGE))
    assert_that(container.security_context.run_as_user, equal_to(0))
    assert_that(
        container.command,
        equal_to(["python", "-c", "from api.domains.agents.restore_point_job import main; main()"]),
    )


def test_capture_job_retries_once_because_capturing_is_idempotent():
    job = _capture_job()

    assert_that(job.spec.template.spec.restart_policy, equal_to("Never"))
    assert_that(job.spec.backoff_limit, equal_to(1))
    assert_that(job.spec.active_deadline_seconds, equal_to(900))
    assert_that(job.spec.ttl_seconds_after_finished, is_not(none()))


def test_restore_job_is_never_retried_so_a_second_attempt_cannot_overwrite_the_backup():
    job = _restore_job()

    assert_that(job.spec.template.spec.restart_policy, equal_to("Never"))
    assert_that(job.spec.backoff_limit, equal_to(0))
    assert_that(job.spec.active_deadline_seconds, equal_to(1800))


def test_capture_job_mounts_the_agent_volume_read_only():
    mounts = _mounts(_capture_job())

    assert_that(mounts[SOURCE_MOUNT_PATH], equal_to((_AGENT_PVC, True)))
    assert_that(mounts[DEST_MOUNT_PATH], equal_to((f"restore-point-{_RESTORE_POINT_ID}", False)))


def test_capture_job_passes_the_runtime_and_paths_to_the_entrypoint():
    env = _env(_capture_job())

    assert_that(
        env,
        has_entries(
            {
                "RESTORE_POINT_MODE": "capture",
                "RESTORE_POINT_RUNTIME": "hermes",
                "RESTORE_POINT_SOURCE": SOURCE_MOUNT_PATH,
                "RESTORE_POINT_DEST": DEST_MOUNT_PATH,
            }
        ),
    )


def test_restore_job_mounts_the_target_writable_and_the_archive_read_only():
    mounts = _mounts(_restore_job())

    assert_that(mounts[TARGET_MOUNT_PATH], equal_to((_AGENT_PVC, False)))
    assert_that(mounts[BACKUP_MOUNT_PATH][1], equal_to(False))
    assert_that(mounts[ARCHIVE_MOUNT_PATH], equal_to((f"restore-point-{_RESTORE_POINT_ID}", True)))


def test_restore_job_passes_all_three_paths_to_the_entrypoint():
    env = _env(_restore_job())

    assert_that(
        env,
        has_entries(
            {
                "RESTORE_POINT_MODE": "restore",
                "RESTORE_POINT_RUNTIME": "openclaw",
                "RESTORE_POINT_TARGET": TARGET_MOUNT_PATH,
                "RESTORE_POINT_BACKUP": BACKUP_MOUNT_PATH,
                "RESTORE_POINT_ARCHIVE": ARCHIVE_MOUNT_PATH,
            }
        ),
    )


def test_a_restore_job_gives_the_files_the_recorded_owner_only_when_asked():
    assert_that(_env(_restore_job()), is_not(has_key("RESTORE_POINT_OWNER")))
    assert_that(
        _env(_restore_job(backup_pvc=None, recorded_owner=True)), has_entries({"RESTORE_POINT_OWNER": "recorded"})
    )


def test_a_restore_job_skips_its_fit_check_only_when_asked():
    assert_that(_env(_restore_job()), is_not(has_key("RESTORE_POINT_FIT_CHECK")))
    assert_that(_env(_restore_job(backup_pvc=None, check_fit=False)), has_entries({"RESTORE_POINT_FIT_CHECK": "skip"}))


def test_the_entrypoint_passes_the_owner_choice_on(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(restore_point_job, "assert_archive_fits", lambda target, archive_dir: None)
    monkeypatch.setattr(restore_point_job, "apply_archive", lambda target, archive_dir, **kwargs: calls.append(kwargs))
    _apply_job_env(
        monkeypatch,
        _restore_job(backup_pvc=None, recorded_owner=True),
        {TARGET_MOUNT_PATH: tmp_path, ARCHIVE_MOUNT_PATH: tmp_path},
    )

    main()

    assert_that(calls, equal_to([{"recorded_owner": True}]))


def test_jobs_carry_the_reclamation_labels():
    for job in (_capture_job(), _restore_job()):
        assert_that(
            job.metadata.labels,
            has_entries(
                {
                    "agentbarn.io/component": "restore-point",
                    "agentbarn.io/agent-id": str(_AGENT_ID),
                    "agentbarn.io/restore-point-id": str(_RESTORE_POINT_ID),
                }
            ),
        )


def test_a_restore_job_is_labelled_with_the_restore_point_it_restores_from():
    job = _restore_job()

    assert_that(job.metadata.labels["agentbarn.io/restore-point-id"], equal_to(str(_RESTORE_POINT_ID)))
    assert_that(job.metadata.name, equal_to(f"rp-res-{_RESTORE_POINT_ID}-abc123"))


def test_image_pull_secret_is_applied_only_when_configured():
    assert_that(_capture_job().spec.template.spec.image_pull_secrets, none())
    with_secret = _capture_job(image_pull_secret="regcred")
    assert_that([s.name for s in with_secret.spec.template.spec.image_pull_secrets], equal_to(["regcred"]))


def test_jobs_declare_bounded_resources():
    container = _capture_job().spec.template.spec.containers[0]

    assert_that(container.resources.requests, is_not(empty()))
    assert_that(container.resources.limits, is_not(empty()))


def _apply_job_env(monkeypatch, job, path_overrides: dict[str, object]) -> None:
    for name, value in _env(job).items():
        monkeypatch.setenv(name, str(path_overrides.get(value, value)))


def test_capture_job_env_drives_the_entrypoint(tmp_path, monkeypatch):
    source, dest = tmp_path / "source", tmp_path / "dest"
    source.mkdir()
    dest.mkdir()
    (source / "memories").mkdir()
    (source / "memories" / "USER.md").write_text("profile")

    _apply_job_env(monkeypatch, _capture_job(), {SOURCE_MOUNT_PATH: source, DEST_MOUNT_PATH: dest})
    main()

    assert_that((dest / ARCHIVE_NAME).exists(), equal_to(True))


def test_restore_job_env_drives_the_entrypoint(tmp_path, monkeypatch):
    seed, archive_dir = tmp_path / "seed", tmp_path / "archive"
    seed.mkdir()
    archive_dir.mkdir()
    (seed / "memories").mkdir()
    (seed / "memories" / "USER.md").write_text("captured profile")
    capture(seed, archive_dir, "hermes")

    target, backup = tmp_path / "target", tmp_path / "backup"
    target.mkdir()
    backup.mkdir()
    (target / "stale.md").write_text("replaced")

    _apply_job_env(
        monkeypatch,
        _restore_job(),
        {TARGET_MOUNT_PATH: target, BACKUP_MOUNT_PATH: backup, ARCHIVE_MOUNT_PATH: archive_dir},
    )
    main()

    assert_that((target / "memories" / "USER.md").read_text(), equal_to("captured profile"))
    assert_that((target / "stale.md").exists(), equal_to(False))
    assert_that((backup / ARCHIVE_NAME).exists(), equal_to(True))


def test_every_generated_resource_name_round_trips_back_to_its_restore_point():
    names = [
        restore_point_resource_name(_RESTORE_POINT_ID),
        capture_job_name(_RESTORE_POINT_ID),
        restore_job_name(_RESTORE_POINT_ID),
        transfer_job_name(_RESTORE_POINT_ID),
    ]

    for name in names:
        assert_that(restore_point_id_from_name(name), equal_to(_RESTORE_POINT_ID))


def test_a_name_we_did_not_generate_yields_no_restore_point():
    for name in ("agent-22222222-2222-2222-2222-222222222222", "restore-point-nope", "rp-cap-", "litellm", ""):
        assert_that(restore_point_id_from_name(name), none())


def test_a_capture_beside_the_running_agent_is_placed_on_the_agent_pods_node():
    job = _capture_job(beside_running_agent=True)

    [term] = job.spec.template.spec.affinity.pod_affinity.required_during_scheduling_ignored_during_execution
    assert_that(term.label_selector.match_labels, equal_to({"app": _AGENT_PVC}))
    assert_that(term.topology_key, equal_to("kubernetes.io/hostname"))


def test_an_ordinary_capture_has_no_placement_rule():
    assert_that(_capture_job().spec.template.spec.affinity, none())


_GARAGE = GarageAccess(endpoint="http://garage:3900", bucket="agent-restore-points-x", secret_name=_JOB)


def test_a_capture_into_garage_mounts_only_the_agent_volume_and_reads_its_key_from_the_job_secret():
    job = _capture_job(
        dest_pvc=None, garage=_GARAGE, dest_object=f"{_RESTORE_POINT_ID}/archive.tar.zst", max_archive_bytes=5000
    )

    container = job.spec.template.spec.containers[0]
    assert_that(_mounts(job), equal_to({SOURCE_MOUNT_PATH: (_AGENT_PVC, True)}))
    assert_that(
        _env(job),
        has_entries(
            {
                ENV_DEST_OBJECT: f"{_RESTORE_POINT_ID}/archive.tar.zst",
                ENV_MAX_ARCHIVE_BYTES: "5000",
                ENV_S3_ENDPOINT: "http://garage:3900",
                ENV_S3_BUCKET: "agent-restore-points-x",
            }
        ),
    )
    assert_that(_env(job), is_not(has_key(ENV_DEST)))
    assert_that(_env(job), is_not(has_key(ENV_ARCHIVE_LIMITED_BY)))
    assert_that([source.secret_ref.name for source in container.env_from], equal_to([_JOB]))
    assert_that(container.resources.limits, equal_to({"memory": "768Mi", "cpu": "2"}))


def test_a_capture_held_back_by_garages_free_space_is_told_so():
    job = _capture_job(
        dest_pvc=None, garage=_GARAGE, dest_object="x/archive", max_archive_bytes=5000, limited_by_agent=False
    )

    assert_that(_env(job), has_entries({ENV_ARCHIVE_LIMITED_BY: LIMITED_BY_GARAGE}))


def test_a_capture_into_garage_without_a_byte_budget_is_refused():
    assert_that(
        calling(_capture_job).with_args(dest_pvc=None, garage=_GARAGE, dest_object="x/archive.tar.zst"),
        raises(ValueError),
    )


def test_a_restore_from_garage_with_a_safety_copy_into_garage_mounts_only_the_target():
    job = build_restore_job(
        job_name="rp-res-x",
        restore_point_id=_RESTORE_POINT_ID,
        agent_id=_AGENT_ID,
        org_id=_ORG_ID,
        namespace=_NS,
        image=_IMAGE,
        runtime="hermes",
        agent_pvc=_AGENT_PVC,
        timeout_seconds=600,
        garage=_GARAGE,
        backup_object="backup/archive.tar.zst",
        max_archive_bytes=7000,
        archive_object="old/archive.tar.zst",
        archive_format="TAR_ZST",
        archive_sha256="ab" * 32,
        archive_content_bytes=123456,
    )

    assert_that(_mounts(job), equal_to({TARGET_MOUNT_PATH: (_AGENT_PVC, False)}))
    assert_that(
        _env(job),
        has_entries(
            {
                ENV_BACKUP_OBJECT: "backup/archive.tar.zst",
                ENV_ARCHIVE_OBJECT: "old/archive.tar.zst",
                ENV_ARCHIVE_FORMAT: "TAR_ZST",
                ENV_ARCHIVE_SHA256: "ab" * 32,
                # The fit check reads what the capture measured instead of the whole object.
                ENV_ARCHIVE_CONTENT_BYTES: "123456",
            }
        ),
    )


def test_a_restore_can_read_a_volume_archive_while_its_safety_copy_goes_to_garage():
    job = build_restore_job(
        job_name="rp-res-x",
        restore_point_id=_RESTORE_POINT_ID,
        agent_id=_AGENT_ID,
        org_id=_ORG_ID,
        namespace=_NS,
        image=_IMAGE,
        runtime="hermes",
        agent_pvc=_AGENT_PVC,
        timeout_seconds=600,
        archive_pvc="restore-point-old",
        garage=_GARAGE,
        backup_object="backup/archive.tar.zst",
        max_archive_bytes=7000,
    )

    assert_that(
        _mounts(job),
        equal_to({TARGET_MOUNT_PATH: (_AGENT_PVC, False), ARCHIVE_MOUNT_PATH: ("restore-point-old", True)}),
    )
    assert_that(_env(job), has_entries({ENV_BACKUP_OBJECT: "backup/archive.tar.zst", ENV_ARCHIVE: ARCHIVE_MOUNT_PATH}))


def test_the_job_secret_is_owned_by_its_job_and_holds_only_the_key():
    job = _capture_job(dest_pvc=None, garage=_GARAGE, dest_object="x/archive.tar.zst", max_archive_bytes=1)
    job.metadata.uid = "job-uid"

    secret = build_job_secret(job, JobCredentials(access_key="GKjob", secret_key="shh"))

    owner = secret.metadata.owner_references[0]
    assert_that((owner.kind, owner.name, owner.uid), equal_to(("Job", _JOB, "job-uid")))
    assert_that(secret.metadata.name, equal_to(job_secret_name(_JOB)))
    assert_that(secret.metadata.labels, equal_to(job.metadata.labels))
    assert_that(secret.string_data, equal_to({ENV_S3_ACCESS_KEY_ID: "GKjob", ENV_S3_SECRET_ACCESS_KEY: "shh"}))


def test_a_secret_needs_a_job_that_exists():
    job = _capture_job(dest_pvc=None, garage=_GARAGE, dest_object="x/archive.tar.zst", max_archive_bytes=1)

    assert_that(calling(build_job_secret).with_args(job, JobCredentials("GKjob", "shh")), raises(ValueError))


def _transfer_job(**overrides):
    kwargs: dict[str, Any] = {
        "job_name": transfer_job_name(_RESTORE_POINT_ID),
        "restore_point_id": _RESTORE_POINT_ID,
        "agent_id": _AGENT_ID,
        "org_id": _ORG_ID,
        "namespace": _NS,
        "image": _IMAGE,
        "archive_pvc": restore_point_resource_name(_RESTORE_POINT_ID),
        "garage": _GARAGE,
        "dest_object": f"{_RESTORE_POINT_ID}/archive.tar.gz",
        "max_archive_bytes": 5000,
        "timeout_seconds": 1800,
    }
    kwargs.update(overrides)
    return build_transfer_job(**kwargs)


def test_a_transfer_mounts_only_the_old_volume_read_only_and_reaches_garage_with_its_own_key():
    job = _transfer_job()

    container = job.spec.template.spec.containers[0]
    assert_that(_mounts(job), equal_to({ARCHIVE_MOUNT_PATH: (restore_point_resource_name(_RESTORE_POINT_ID), True)}))
    assert_that(
        _env(job),
        has_entries(
            {
                ENV_MODE: MODE_TRANSFER,
                ENV_ARCHIVE: ARCHIVE_MOUNT_PATH,
                ENV_DEST_OBJECT: f"{_RESTORE_POINT_ID}/archive.tar.gz",
                ENV_MAX_ARCHIVE_BYTES: "5000",
                ENV_S3_BUCKET: "agent-restore-points-x",
            }
        ),
    )
    assert_that([source.secret_ref.name for source in container.env_from], equal_to([_JOB]))
    assert_that(job.metadata.labels, has_entries({"agentbarn.io/restore-point-id": str(_RESTORE_POINT_ID)}))


def test_a_transfer_is_never_retried_by_kubernetes_since_reconciliation_owns_its_backoff():
    assert_that(_transfer_job().spec.backoff_limit, equal_to(0))


def test_a_transfer_without_a_byte_budget_is_refused():
    assert_that(calling(_transfer_job).with_args(max_archive_bytes=0), raises(ValueError))
