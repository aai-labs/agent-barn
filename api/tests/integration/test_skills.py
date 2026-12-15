from uuid import UUID, uuid7

from fastapi import status
from hamcrest import assert_that, contains_string, equal_to, has_item, has_items, not_, starts_with
from starlette.testclient import TestClient

from api.domains.agents.aai_cli_skills import _COMMANDS
from api.domains.agents.models import SecretProvider
from api.domains.rbac.catalog import PermissionKey
from api.domains.skills.repository import SkillRepository
from api.domains.users.organization_users.models import OrganizationRole
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import (
    create_test_client,
    prepare_api_server,
    prepare_injector,
    set_env_variable,
)
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    skill_is_assigned_to_agent,
    there_is_a_skill,
    there_is_a_skill_for_another_org,
    there_is_agent_access,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import (
    there_is_an_organization_with_user_and_access_token,
)
from api.tests.steps.rbac import role_lacks_permission
from api.tests.steps.template import (
    there_is_a_template,
    there_is_a_template_skill,
    there_is_an_org_template_draft,
    there_is_an_org_template_draft_skill,
)
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_BASE = "/api/v1/organizations/{organization_id}/skills"
_PLATFORM_BASE = "/api/v1/platform/skills"
_AGENT_BASE = "/api/v1/organizations/{organization_id}/agents/{agent_id}/skills"

_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
]


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _there_is_a_role_actor(role: OrganizationRole):
    def step(context):
        user_id = uuid7()
        there_is_a_user(
            id=user_id,
            email=f"{role.value.lower()}-skills@example.com",
            role=role,
        )(context)
        there_is_an_access_token_for_user(user_id=user_id)(context)

    return step


def _there_is_a_member_actor():
    return _there_is_a_role_actor(OrganizationRole.MEMBER)


def _there_is_a_skill_draft():
    def step(context):
        from api.domains.skills.repository import SkillRepository

        repo: SkillRepository = context.injector.get(SkillRepository)
        repo.save_new_draft(context.skill.id, [("SKILL.md", "# Draft")])

    return step


def _set_skill_description(description: str | None):
    def step(context):
        from api.domains.skills.repository import SkillRepository

        context.skill.description = description
        repo: SkillRepository = context.injector.get(SkillRepository)
        repo.save(context.skill)

    return step


def _files(path: str = "SKILL.md", content: str = "# Skill") -> list[dict]:
    return [{"path": path, "content": content}]


def test_member_cannot_create_skill():
    with given([*_GIVEN, _there_is_a_member_actor()]) as context:
        response = context.client.post(
            _BASE,
            json={"name": "Member Skill", "files": _files()},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_admin_without_skill_manage_cannot_create_skill():
    with given(
        [
            *_GIVEN,
            _there_is_a_role_actor(OrganizationRole.ADMIN),
            role_lacks_permission(OrganizationRole.ADMIN, PermissionKey.SKILL_MANAGE),
        ]
    ) as context:
        response = context.client.post(
            _BASE,
            json={"name": "Blocked Admin Skill", "files": _files()},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_admin_with_assigned_skill_manage_cannot_create_skill():
    with given(
        [
            *_GIVEN,
            _there_is_a_role_actor(OrganizationRole.ADMIN),
            role_lacks_permission(
                OrganizationRole.ADMIN,
                PermissionKey.SKILL_MANAGE,
            ),
        ]
    ) as context:
        response = context.client.post(
            _BASE,
            json={"name": "Assigned Admin Skill", "files": _files()},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_admin_can_create_skill():
    with given([*_GIVEN, _there_is_a_role_actor(OrganizationRole.ADMIN)]) as context:
        response = context.client.post(
            _BASE,
            json={"name": "Admin Skill", "files": _files()},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))


def test_platform_admin_without_skill_manage_permission_cannot_create_skill():
    super_id = uuid7()
    with given(
        [
            *_GIVEN,
            there_is_a_user(
                id=super_id,
                email="super-skills@example.com",
                role=OrganizationRole.MEMBER,
                is_platform_admin=True,
            ),
            there_is_an_access_token_for_user(user_id=super_id),
        ]
    ) as context:
        response = context.client.post(
            _BASE,
            json={"name": "Platform administrator Skill", "files": _files()},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_create_skill_returns_201():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a skill"):
            response = client.post(
                _BASE,
                json={"name": "My Skill", "files": _files()},
                headers=_auth(context),
            )

        with then("it returns 201 with the skill data"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            body = response.json()
            assert_that(body["name"], equal_to("My Skill"))
            assert_that(body["source"], equal_to("custom"))
            assert_that(body["organization_id"], equal_to(str(context.organization.id)))


def test_create_skill_with_duplicate_name_returns_409():
    with given([*_GIVEN, there_is_a_skill(name="Existing Skill")]) as context:
        response = context.client.post(
            _BASE,
            json={"name": "Existing Skill", "files": _files()},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("already exists"))


def test_create_skill_requires_at_least_one_file():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a skill with no files"):
            response = client.post(
                _BASE,
                json={"name": "Empty Skill", "files": []},
                headers=_auth(context),
            )

        with then("it returns 422"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_create_skill_requires_a_skill_md_entry_point():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a skill whose files omit SKILL.md"):
            response = client.post(
                _BASE,
                json={"name": "No Entry", "files": _files(path="helpers/notes.md")},
                headers=_auth(context),
            )

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("entry-point"))


def test_create_skill_with_path_traversal_returns_400():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a skill with a file escaping the skill root"):
            response = client.post(
                _BASE,
                json={
                    "name": "Evil Skill",
                    "files": [
                        {"path": "SKILL.md", "content": "# Skill"},
                        {"path": "../../../etc/passwd", "content": "root:x:0:0:"},
                    ],
                },
                headers=_auth(context),
            )

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_create_skill_with_absolute_path_returns_400():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a skill with an absolute file path"):
            response = client.post(
                _BASE,
                json={
                    "name": "Absolute Skill",
                    "files": [
                        {"path": "SKILL.md", "content": "# Skill"},
                        {"path": "/etc/passwd", "content": "root:x:0:0:"},
                    ],
                },
                headers=_auth(context),
            )

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_create_skill_with_duplicate_paths_returns_400():
    """Two entries differing only in case would collide on the agent's Linux filesystem."""
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a skill with case-colliding paths"):
            response = client.post(
                _BASE,
                json={
                    "name": "Dup Skill",
                    "files": [
                        {"path": "SKILL.md", "content": "# Skill"},
                        {"path": "skill.MD", "content": "# Other"},
                    ],
                },
                headers=_auth(context),
            )

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("Duplicate"))


def test_create_skill_with_oversized_file_returns_400():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a skill with a file above the 1 MB limit"):
            response = client.post(
                _BASE,
                json={"name": "Big Skill", "files": _files(content="x" * (1024 * 1024 + 1))},
                headers=_auth(context),
            )

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_create_skill_without_auth_returns_401():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a skill without auth"):
            response = client.post(
                _BASE,
                json={"name": "Skill", "files": _files()},
            )

        with then("request is rejected with 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_member_without_skill_read_cannot_list_skills():
    with given(
        [
            *_GIVEN,
            _there_is_a_member_actor(),
            role_lacks_permission(OrganizationRole.MEMBER, PermissionKey.SKILL_READ),
        ]
    ) as context:
        response = context.client.get(_BASE, headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_member_can_list_shared_skills():
    with given([*_GIVEN, there_is_a_skill(name="Shared Skill"), _there_is_a_member_actor()]) as context:
        response = context.client.get(_BASE, headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["items"][0]["name"], equal_to("Shared Skill"))


def test_list_skills_returns_org_and_global_skills():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Org Skill"),
            there_is_a_skill(name="Global Skill", global_skill=True),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I list skills"):
            response = client.get(_BASE, headers=_auth(context))

        with then("both org-scoped and global skills are returned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            names = [s["name"] for s in response.json()["items"]]
            assert_that(names, has_items("Org Skill", "Global Skill"))


def test_list_skills_excludes_other_org_skills():
    with given([*_GIVEN, there_is_a_skill_for_another_org()]) as context:
        client: TestClient = context.client

        with when("I list skills"):
            response = client.get(_BASE, headers=_auth(context))

        with then("the other org's skill is not included"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            names = [s["name"] for s in response.json()["items"]]
            assert_that(names, not_(has_item("Other Org Skill")))


def test_list_skills_returns_pagination_metadata():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Skill A"),
            there_is_a_skill(name="Skill B"),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I list skills"):
            response = client.get(_BASE, headers=_auth(context))

        with then("the response includes pagination metadata"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(body["page"], equal_to(1))
            assert_that(body["total"], equal_to(2))


def test_list_skills_search_filter():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="GitHub Skill"),
            there_is_a_skill(name="Jira Skill"),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I search for 'github'"):
            response = client.get(_BASE, params={"search": "github"}, headers=_auth(context))

        with then("only matching skills are returned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            names = [s["name"] for s in body["items"]]
            assert_that(names, has_item("GitHub Skill"))
            assert_that(names, not_(has_item("Jira Skill")))
            assert_that(body["total"], equal_to(1))


def test_list_skills_source_filter():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Custom Skill"),
            there_is_a_skill(name="Platform Skill", global_skill=True),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I filter by source=custom"):
            response = client.get(_BASE, params={"source": "custom"}, headers=_auth(context))

        with then("only custom skills are returned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            names = [s["name"] for s in body["items"]]
            assert_that(names, has_item("Custom Skill"))
            assert_that(names, not_(has_item("Platform Skill")))


def test_list_skills_pagination():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Skill 1"),
            there_is_a_skill(name="Skill 2"),
            there_is_a_skill(name="Skill 3"),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I request page 1 with page_size=2"):
            response = client.get(_BASE, params={"page": 1, "page_size": 2}, headers=_auth(context))

        with then("only 2 items are returned and total reflects all skills"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(len(body["items"]), equal_to(2))
            assert_that(body["total"], equal_to(3))
            assert_that(body["page"], equal_to(1))


def test_list_skills_requires_auth():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I list skills without auth"):
            response = client.get(_BASE)

        with then("request is rejected with 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_aai_cli_seeder_publishes_the_bundled_skill_tree():
    with given(_GIVEN) as context:
        from api.domains.agents.aai_cli_skills import AAI_CLI_PROVIDER_SKILLS
        from api.domains.skills.repository import SkillRepository
        from api.domains.skills.skill_seeder import seed_aai_cli_skills

        repository: SkillRepository = context.injector.get(SkillRepository)
        seed_aai_cli_skills(repository)
        skills = repository.find_all_global()

        # Derived from the bundle rather than hardcoded: the seeder's job is to publish
        # every bundled skill, and a literal count goes stale whenever one is added or
        # withdrawn.
        assert_that(len(skills), equal_to(len(AAI_CLI_PROVIDER_SKILLS)))
        for skill in skills:
            assert_that(skill.slug, starts_with("aai-"))
            assert_that(skill.root_dir, equal_to(skill.slug))
            assert_that(skill.entry_path, equal_to("SKILL.md"))
            version = repository.get_latest_version(skill.id)
            assert version is not None
            paths = [file.path for file in repository.get_files(version.id)]
            required_paths = ["SKILL.md"]
            if skill.slug in _COMMANDS:
                required_paths.append("references/command-reference.md")
            assert_that(paths, has_items(*required_paths))


def _legacy_builtin(repository, slug: str, name: str, entry: str):
    """A built-in as migration b6c7d8e9f0a1 left a pre-Skill-Library archive."""
    from api.domains.skills.models import Skill, SkillSource

    skill = Skill(
        organization_id=None,
        agent_id=None,
        name=name,
        slug=slug,
        root_dir=slug,
        entry_path="SKILL.md",
        source=SkillSource.AAI_CLI,
        required_providers=[],
    )
    repository.save(skill)
    repository.publish_version(skill.id, [("SKILL.md", entry)])
    return skill


def _builtin(repository, slug: str):
    skill = repository.get_by_slug_global(slug)
    assert skill is not None, slug
    return skill


def test_aai_cli_seeder_republishes_a_builtin_whose_skill_md_has_no_description():
    with given(_GIVEN) as context:
        from api.domains.skills.files import entry_declares_description
        from api.domains.skills.skill_seeder import seed_aai_cli_skills

        repository: SkillRepository = context.injector.get(SkillRepository)
        legacy = _legacy_builtin(repository, "aai-jira", "Jira", "# aai-cli Jira Skill\n\nUse --profile jira-work.\n")

        with when("the API starts twice"):
            seed_aai_cli_skills(repository)
            seed_aai_cli_skills(repository)

        with then("the bundled tree is appended once, keeping the legacy version"):
            versions = repository.list_versions(legacy.id)
            assert_that([v.version for v in versions], equal_to([2, 1]))
            files = {f.path: f.content for f in repository.get_files(versions[0].id)}
            assert_that(entry_declares_description(files["SKILL.md"]), equal_to(True))
            assert_that(list(files), has_items("references/command-reference.md"))
            assert_that(versions[0].description or "", contains_string("Jira"))
            original = {f.path: f.content for f in repository.get_files(versions[1].id)}
            assert_that(original["SKILL.md"], starts_with("# aai-cli Jira Skill"))

        with then("the lineage takes the bundle's metadata, so implicit mounting finds it"):
            repaired = _builtin(repository, "aai-jira")
            assert_that(repaired.required_providers, equal_to([SecretProvider.JIRA]))
            assert_that(versions[0].required_providers, equal_to([SecretProvider.JIRA]))
            assert_that(repaired.description, equal_to(versions[0].description))


def _run_as_two_replicas(target, *, gate, at):
    """Run ``target`` on two threads, holding both at ``gate`` until each has reached it.

    ``gate`` is a ``(module, attribute)`` pair; the wrapper waits only when its first
    argument's slug (or the argument itself) is in ``at``, so the threads collide on
    exactly those Skills and then carry on independently.
    """
    import threading
    from unittest.mock import patch

    module, attribute = gate
    real = getattr(module, attribute)
    barrier = threading.Barrier(2)

    def gated(*args, **kwargs):
        result = real(*args, **kwargs)
        slugs = {arg if isinstance(arg, str) else getattr(arg, "slug", None) for arg in args}
        if slugs & at:
            barrier.wait(timeout=10)
        return result

    errors: list[BaseException] = []

    def run():
        try:
            target()
        except BaseException as error:  # surfaced by the assertion below
            errors.append(error)

    with patch.object(module, attribute, gated):
        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
    return errors


def test_aai_cli_seeder_repair_race_between_two_replicas_publishes_once():
    with given(_GIVEN) as context:
        from api.domains.skills import skill_seeder

        repository: SkillRepository = context.injector.get(SkillRepository)
        skill_seeder.seed_aai_cli_skills(repository)
        jira = _builtin(repository, "aai-jira")
        github = _builtin(repository, "aai-github")
        repository.publish_version(jira.id, [("SKILL.md", "# aai-cli Jira Skill\n")])
        repository.publish_version(github.id, [("SKILL.md", "# aai-cli GitHub Skill\n")])

        with when("two replicas both find the built-ins unloadable before either publishes"):
            errors = _run_as_two_replicas(
                lambda: skill_seeder.seed_aai_cli_skills(repository),
                gate=(skill_seeder, "_version_to_supersede"),
                at={"aai-jira", "aai-github"},
            )

        with then("each built-in is repaired exactly once and neither replica fails"):
            assert_that(errors, equal_to([]))
            assert_that([v.version for v in repository.list_versions(jira.id)], equal_to([3, 2, 1]))
            assert_that([v.version for v in repository.list_versions(github.id)], equal_to([3, 2, 1]))


def test_aai_cli_seeder_replica_that_read_before_another_repaired_appends_nothing():
    """Replica B saw the legacy latest version; replica A repaired and committed
    before B published. B must not append a second copy of the bundle."""
    with given(_GIVEN) as context:
        from unittest.mock import patch

        from api.domains.skills import skill_seeder

        repository: SkillRepository = context.injector.get(SkillRepository)
        skill_seeder.seed_aai_cli_skills(repository)
        jira = _builtin(repository, "aai-jira")
        repository.publish_version(jira.id, [("SKILL.md", "# aai-cli Jira Skill\n")])

        with when("B reads the legacy version, A repairs, then B carries on"):
            stale = {"aai-jira": skill_seeder._version_to_supersede(repository, jira)}
            skill_seeder.seed_aai_cli_skills(repository)
            real = skill_seeder._version_to_supersede
            with patch.object(
                skill_seeder,
                "_version_to_supersede",
                lambda repo, skill: stale.get(skill.slug, real(repo, skill)),
            ):
                skill_seeder.seed_aai_cli_skills(repository)

        with then("the lineage holds A's repair only"):
            assert_that([v.version for v in repository.list_versions(jira.id)], equal_to([3, 2, 1]))


def test_aai_cli_seeder_clean_install_race_between_two_replicas_seeds_once():
    with given(_GIVEN) as context:
        from api.domains.skills import skill_seeder

        repository: SkillRepository = context.injector.get(SkillRepository)

        with when("two replicas both find aai-jira missing before either inserts it"):
            errors = _run_as_two_replicas(
                lambda: skill_seeder.seed_aai_cli_skills(repository),
                gate=(repository, "get_by_slug_global"),
                at={"aai-jira"},
            )

        with then("every built-in exists at exactly v1 and neither replica fails"):
            assert_that(errors, equal_to([]))
            for skill in repository.get_aai_cli_skills():
                assert_that([v.version for v in repository.list_versions(skill.id)], equal_to([1]))


def test_aai_cli_seeder_leaves_a_loadable_curated_builtin_alone():
    with given(_GIVEN) as context:
        from api.domains.skills.skill_seeder import seed_aai_cli_skills

        repository: SkillRepository = context.injector.get(SkillRepository)
        curated = _legacy_builtin(
            repository,
            "aai-github",
            "GitHub",
            "---\nname: aai-github\ndescription: Curated by a Platform Administrator.\n---\n# GitHub\n",
        )

        seed_aai_cli_skills(repository)

        versions = repository.list_versions(curated.id)
        assert_that([v.version for v in versions], equal_to([1]))
        (entry,) = repository.get_files(versions[0].id)
        assert_that(entry.content, contains_string("Curated by a Platform Administrator."))


def test_platform_admin_can_list_global_skills():
    platform_admin_id = uuid7()
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Global Platform Skill", global_skill=True),
            there_is_a_user(
                id=platform_admin_id,
                email="platform-skill-reader@example.com",
                role=OrganizationRole.MEMBER,
                is_platform_admin=True,
            ),
            there_is_an_access_token_for_user(user_id=platform_admin_id),
        ]
    ) as context:
        response = context.client.get(_PLATFORM_BASE, headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that([skill["name"] for skill in response.json()], has_item("Global Platform Skill"))


def test_platform_admin_can_draft_and_publish_a_builtin_skill_that_requires_a_provider():
    """Stored required_providers read back as plain strings; starting a draft from them
    raised AttributeError (HTTP 500), which blocked re-syncing a bundled aai-cli Skill."""
    platform_admin_id = uuid7()
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Pipedrive", global_skill=True, required_providers=[SecretProvider.PIPEDRIVE]),
            there_is_a_user(
                id=platform_admin_id,
                email="platform-skill-curator@example.com",
                role=OrganizationRole.MEMBER,
                is_platform_admin=True,
            ),
            there_is_an_access_token_for_user(user_id=platform_admin_id),
        ]
    ) as context:
        client: TestClient = context.client
        skill_id = context.skill.id

        with when("I start a draft, replace its files, and publish"):
            started = client.post(f"{_PLATFORM_BASE}/{skill_id}/draft", headers=_auth(context))
            updated = client.patch(
                f"{_PLATFORM_BASE}/{skill_id}/draft",
                json={"files": _files(content="---\ndescription: Pipedrive v2.\n---\n# Pipedrive v2")},
                headers=_auth(context),
            )
            published = client.post(f"{_PLATFORM_BASE}/{skill_id}/draft/publish", headers=_auth(context))

        with then("the draft keeps the provider and publishes as v2"):
            assert_that(started.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(started.json()["required_providers"], equal_to(["pipedrive"]))
            assert_that(updated.status_code, equal_to(status.HTTP_200_OK))
            assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(published.json()["version"], equal_to(2))
            assert_that(published.json()["required_providers"], equal_to(["pipedrive"]))


def test_platform_admin_cannot_publish_a_builtin_draft_without_a_description():
    """Startup would republish the bundle over it, silently undoing the edit."""
    platform_admin_id = uuid7()
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Pipedrive", global_skill=True, required_providers=[SecretProvider.PIPEDRIVE]),
            there_is_a_user(
                id=platform_admin_id,
                email="platform-skill-editor@example.com",
                role=OrganizationRole.MEMBER,
                is_platform_admin=True,
            ),
            there_is_an_access_token_for_user(user_id=platform_admin_id),
        ]
    ) as context:
        client: TestClient = context.client
        skill_id = context.skill.id

        with when("I publish a draft whose SKILL.md has no description frontmatter"):
            client.post(f"{_PLATFORM_BASE}/{skill_id}/draft", headers=_auth(context))
            client.patch(
                f"{_PLATFORM_BASE}/{skill_id}/draft",
                json={"files": _files(content="---\nname: pipedrive\n---\n# Pipedrive v2")},
                headers=_auth(context),
            )
            published = client.post(f"{_PLATFORM_BASE}/{skill_id}/draft/publish", headers=_auth(context))

        with then("it is rejected and the draft stays unpublished"):
            assert_that(published.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(published.json()["detail"], contains_string("description"))
            versions = context.injector.get(SkillRepository).list_versions(skill_id)
            assert_that([v.version for v in versions], equal_to([1]))
            draft = client.get(f"{_PLATFORM_BASE}/{skill_id}/draft", headers=_auth(context))
            assert_that(draft.status_code, equal_to(status.HTTP_200_OK))


def test_fork_builtin_skill_that_requires_a_provider_keeps_it():
    with given(
        [*_GIVEN, there_is_a_skill(name="Pipedrive", global_skill=True, required_providers=[SecretProvider.PIPEDRIVE])]
    ) as context:
        with when("I fork the built-in skill"):
            response = context.client.post(f"{_BASE}/{context.skill.id}/fork", headers=_auth(context))

        with then("the fork's draft keeps the required provider"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["required_providers"], equal_to(["pipedrive"]))


def test_platform_admin_can_create_and_publish_platform_skill():
    platform_admin_id = uuid7()
    with given(
        [
            *_GIVEN,
            there_is_a_user(
                id=platform_admin_id,
                email="platform-skill-author@example.com",
                role=OrganizationRole.MEMBER,
                is_platform_admin=True,
            ),
            there_is_an_access_token_for_user(user_id=platform_admin_id),
        ]
    ) as context:
        client: TestClient = context.client
        response = client.post(
            _PLATFORM_BASE,
            json={"name": "Platform Authored Skill", "files": _files(content="# Platform v1")},
            headers=_auth(context),
        )
        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
        body = response.json()
        assert_that(body["scope"], equal_to("platform"))
        assert_that(body["version"], equal_to(None))
        assert_that(body["has_draft"], equal_to(True))
        skill_id = body["id"]

        publish = client.post(f"{_PLATFORM_BASE}/{skill_id}/draft/publish", headers=_auth(context))
        assert_that(publish.status_code, equal_to(status.HTTP_201_CREATED))
        assert_that(publish.json()["version"], equal_to(1))
        assert_that(publish.json()["has_draft"], equal_to(False))

        versions = client.get(f"{_PLATFORM_BASE}/{skill_id}/versions", headers=_auth(context))
        assert_that(versions.status_code, equal_to(status.HTTP_200_OK))
        assert_that(versions.json()[0]["is_pinned_by_agent"], equal_to(False))

        rename = client.patch(
            f"{_PLATFORM_BASE}/{skill_id}",
            json={"name": "Platform Authored Renamed"},
            headers=_auth(context),
        )
        assert_that(rename.status_code, equal_to(status.HTTP_200_OK))
        assert_that(rename.json()["name"], equal_to("Platform Authored Renamed"))


def test_platform_admin_can_delete_unused_custom_platform_skill_lineage():
    platform_admin_id = uuid7()
    with given(
        [
            *_GIVEN,
            there_is_a_user(
                id=platform_admin_id,
                email="platform-skill-deleter@example.com",
                role=OrganizationRole.MEMBER,
                is_platform_admin=True,
            ),
            there_is_an_access_token_for_user(user_id=platform_admin_id),
        ]
    ) as context:
        client: TestClient = context.client
        created = client.post(
            _PLATFORM_BASE,
            json={"name": "Unused Platform Skill", "files": _files(content="# Platform v1")},
            headers=_auth(context),
        )
        skill_id = created.json()["id"]
        published = client.post(f"{_PLATFORM_BASE}/{skill_id}/draft/publish", headers=_auth(context))
        client.post(f"{_PLATFORM_BASE}/{skill_id}/draft", headers=_auth(context))

        with when("the platform administrator deletes an unused custom Platform Skill"):
            response = client.delete(f"{_PLATFORM_BASE}/{skill_id}", headers=_auth(context))

        with then("the Platform Skill lineage, version, and draft are gone"):
            assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(
                client.get(f"{_PLATFORM_BASE}/{skill_id}/files", headers=_auth(context)).status_code,
                equal_to(status.HTTP_404_NOT_FOUND),
            )


def test_platform_admin_cannot_delete_builtin_skill_lineage():
    platform_admin_id = uuid7()
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Built-in Platform Skill", global_skill=True),
            there_is_a_user(
                id=platform_admin_id,
                email="platform-builtin-deleter@example.com",
                role=OrganizationRole.MEMBER,
                is_platform_admin=True,
            ),
            there_is_an_access_token_for_user(user_id=platform_admin_id),
        ]
    ) as context:
        response = context.client.delete(f"{_PLATFORM_BASE}/{context.skill.id}", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_platform_skill_lineage_delete_is_blocked_when_any_agent_uses_it():
    platform_admin_id = uuid7()
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_user(
                id=platform_admin_id,
                email="platform-assigned-skill-deleter@example.com",
                role=OrganizationRole.MEMBER,
                is_platform_admin=True,
            ),
            there_is_an_access_token_for_user(user_id=platform_admin_id),
        ]
    ) as context:
        client: TestClient = context.client
        created = client.post(
            _PLATFORM_BASE,
            json={"name": "Assigned Platform Skill", "files": _files(content="# Platform")},
            headers=_auth(context),
        )
        skill_id = created.json()["id"]
        published = client.post(f"{_PLATFORM_BASE}/{skill_id}/draft/publish", headers=_auth(context))

        from api.domains.agents.repository import AgentRepository

        context.injector.get(AgentRepository).add_skill(context.agent.id, UUID(skill_id), pinned_version=1)

        response = client.delete(f"{_PLATFORM_BASE}/{skill_id}", headers=_auth(context))

        assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))
        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("Agent"))


def test_non_platform_admin_cannot_list_global_skills():
    with given([*_GIVEN, there_is_a_skill(name="Global Platform Skill", global_skill=True)]) as context:
        response = context.client.get(_PLATFORM_BASE, headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_member_without_skill_read_cannot_get_skill():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Hidden Skill"),
            _there_is_a_member_actor(),
            role_lacks_permission(OrganizationRole.MEMBER, PermissionKey.SKILL_READ),
        ]
    ) as context:
        response = context.client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_get_skill_returns_200():
    with given([*_GIVEN, there_is_a_skill(name="Fetched Skill")]) as context:
        client: TestClient = context.client

        with when("I get the skill"):
            response = client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context))

        with then("it returns 200 with the skill data"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["name"], equal_to("Fetched Skill"))


def test_get_skill_not_found_returns_404():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        from uuid import uuid4

        with when("I get a non-existent skill"):
            response = client.get(f"{_BASE}/{uuid4()}", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_get_skill_from_another_org_returns_404():
    with given([*_GIVEN, there_is_a_skill_for_another_org()]) as context:
        client: TestClient = context.client

        with when("I get a skill that belongs to another org"):
            response = client.get(f"{_BASE}/{context.other_org_skill.id}", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_draft_endpoints_for_another_org_skill_return_404():
    with given([*_GIVEN, there_is_a_skill_for_another_org()]) as context:
        client: TestClient = context.client
        skill_id = context.other_org_skill.id

        with when("I start a draft for another org's skill"):
            post_response = client.post(f"{_BASE}/{skill_id}/draft", headers=_auth(context))

        with then("it returns 404, not 403"):
            assert_that(post_response.status_code, equal_to(status.HTTP_404_NOT_FOUND))

        with when("I fetch a draft for another org's skill"):
            get_response = client.get(f"{_BASE}/{skill_id}/draft", headers=_auth(context))

        with then("it returns 404"):
            assert_that(get_response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_get_skill_requires_auth():
    with given([*_GIVEN, there_is_a_skill()]) as context:
        client: TestClient = context.client

        with when("I get a skill without auth"):
            response = client.get(f"{_BASE}/{context.skill.id}")

        with then("request is rejected with 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_member_cannot_update_skill():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Member Cannot Update"),
            _there_is_a_member_actor(),
        ]
    ) as context:
        response = context.client.patch(
            f"{_BASE}/{context.skill.id}",
            json={"name": "Changed"},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_update_skill_returns_200():
    with given([*_GIVEN, there_is_a_skill(name="Old Name")]) as context:
        client: TestClient = context.client

        with when("I update the skill name"):
            response = client.patch(
                f"{_BASE}/{context.skill.id}",
                json={"name": "New Name"},
                headers=_auth(context),
            )

        with then("it returns 200 with the updated name"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["name"], equal_to("New Name"))


def test_update_skill_rejects_draft_metadata_fields():
    with given([*_GIVEN, there_is_a_skill(name="Draft Metadata")]) as context:
        response = context.client.patch(
            f"{_BASE}/{context.skill.id}",
            json={"description": "Must be staged", "required_providers": ["github"]},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_update_aai_cli_skill_returns_403():
    with given([*_GIVEN, there_is_a_skill(global_skill=True)]) as context:
        client: TestClient = context.client

        with when("I try to update a built-in aai-cli skill"):
            response = client.patch(
                f"{_BASE}/{context.skill.id}",
                json={"name": "Hacked Name"},
                headers=_auth(context),
            )

        with then("it returns 403"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_update_skill_metadata_only_does_not_publish_a_version():
    """PATCH /{skill_id} is metadata-only; content changes go through the draft
    flow, so it must never inflate version history or make running agents look
    out of date."""
    with given([*_GIVEN, there_is_a_skill(name="Stable Skill")]) as context:
        client: TestClient = context.client

        with when("I update only the skill name"):
            response = client.patch(
                f"{_BASE}/{context.skill.id}",
                json={"name": "Renamed Skill"},
                headers=_auth(context),
            )

        with then("the version is unchanged"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["version"], equal_to(1))


def test_renaming_a_skill_does_not_move_its_mount_directory():
    """root_dir is baked into pointers and into cross-references inside the skill's own
    markdown, so a rename must not relocate the files."""
    with given([*_GIVEN, there_is_a_skill(name="Original Name")]) as context:
        client: TestClient = context.client
        original_root = context.skill.root_dir

        with when("I rename the skill"):
            response = client.patch(
                f"{_BASE}/{context.skill.id}",
                json={"name": "Completely Different"},
                headers=_auth(context),
            )

        with then("the slug and mount directory are unchanged"):
            body = response.json()
            assert_that(body["name"], equal_to("Completely Different"))
            assert_that(body["root_dir"], equal_to(original_root))
            assert_that(body["slug"], equal_to(context.skill.slug))


def test_update_skill_not_found_returns_404():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        from uuid import uuid4

        with when("I update a non-existent skill"):
            response = client.patch(
                f"{_BASE}/{uuid4()}",
                json={"name": "Ghost"},
                headers=_auth(context),
            )

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_update_skill_requires_auth():
    with given([*_GIVEN, there_is_a_skill()]) as context:
        client: TestClient = context.client

        with when("I update a skill without auth"):
            response = client.patch(f"{_BASE}/{context.skill.id}", json={"name": "New Name"})

        with then("request is rejected with 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def _publish_new_version(client: TestClient, context, content: str) -> None:
    """Draft -> update -> publish, the only path to a new skill version."""
    client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))
    client.patch(
        f"{_BASE}/{context.skill.id}/draft",
        json={"files": _files(content=content)},
        headers=_auth(context),
    )
    client.post(f"{_BASE}/{context.skill.id}/draft/publish", headers=_auth(context))


def test_list_skill_versions_returns_newest_first():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client
        _publish_new_version(client, context, "# v2")

        with when("I list the skill's versions"):
            response = client.get(f"{_BASE}/{context.skill.id}/versions", headers=_auth(context))

        with then("both versions are returned, newest first"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            versions = [v["version"] for v in response.json()]
            assert_that(versions, equal_to([2, 1]))


def test_list_skill_versions_requires_read_permission():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Locked Down"),
            role_lacks_permission(OrganizationRole.MEMBER, PermissionKey.SKILL_READ),
            _there_is_a_member_actor(),
        ]
    ) as context:
        response = context.client.get(f"{_BASE}/{context.skill.id}/versions", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_get_skill_version_returns_its_files():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client

        with when("I fetch version 1"):
            response = client.get(f"{_BASE}/{context.skill.id}/versions/1", headers=_auth(context))

        with then("it returns that version's content"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(body["version"], equal_to(1))
            assert_that(body["files"], equal_to([{"path": "SKILL.md", "content": "# Versioned Skill"}]))


def test_get_skill_version_not_found_returns_404():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client

        with when("I fetch a version that was never published"):
            response = client.get(f"{_BASE}/{context.skill.id}/versions/99", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_start_skill_draft_seeds_from_latest_version():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client

        with when("I start a draft with no source version"):
            response = client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with then("it is seeded from the latest published version"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            body = response.json()
            assert_that(body["files"], equal_to([{"path": "SKILL.md", "content": "# Versioned Skill"}]))


def test_start_skill_draft_is_get_or_create():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client
        client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))
        client.patch(
            f"{_BASE}/{context.skill.id}/draft",
            json={"files": _files(content="# In progress")},
            headers=_auth(context),
        )

        with when("I start a draft again"):
            response = client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with then("the existing in-progress draft is returned unchanged"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["files"], equal_to([{"path": "SKILL.md", "content": "# In progress"}]))


def test_skill_reads_expose_has_draft():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client

        with when("no draft exists yet"):
            get_response = client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context))
            list_response = client.get(_BASE, headers=_auth(context))

        with then("has_draft is false everywhere"):
            assert_that(get_response.json()["has_draft"], equal_to(False))
            listed = next(s for s in list_response.json()["items"] if s["id"] == str(context.skill.id))
            assert_that(listed["has_draft"], equal_to(False))

        client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with when("a draft is in progress"):
            get_response = client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context))
            list_response = client.get(_BASE, headers=_auth(context))

        with then("has_draft is true everywhere"):
            assert_that(get_response.json()["has_draft"], equal_to(True))
            listed = next(s for s in list_response.json()["items"] if s["id"] == str(context.skill.id))
            assert_that(listed["has_draft"], equal_to(True))

        client.post(f"{_BASE}/{context.skill.id}/draft/publish", headers=_auth(context))

        with when("the draft is published"):
            get_response = client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context))

        with then("has_draft goes back to false"):
            assert_that(get_response.json()["has_draft"], equal_to(False))


def test_start_skill_draft_for_aai_cli_skill_returns_403():
    with given([*_GIVEN, there_is_a_skill(global_skill=True)]) as context:
        client: TestClient = context.client

        with when("I try to draft a built-in aai-cli skill"):
            response = client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with then("it returns 403"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_fork_builtin_skill_creates_org_custom_skill_seeded_from_the_builtin():
    with given([*_GIVEN, there_is_a_skill(name="Built-in Tool", global_skill=True)]) as context:
        client: TestClient = context.client
        builtin_id = str(context.skill.id)

        with when("I fork the built-in skill"):
            response = client.post(f"{_BASE}/{builtin_id}/fork", headers=_auth(context))

        with then("it creates an org-scoped custom skill seeded from the built-in"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            body = response.json()
            assert_that(body["source"], equal_to("custom"))
            assert_that(body["organization_id"], equal_to(str(context.organization.id)))
            assert_that(body["name"], equal_to("Built-in Tool"))
            assert_that(body["root_dir"], equal_to(body["slug"]))
            assert_that(body["root_dir"], not_(equal_to("aai-cli")))
            assert_that(body["files"], equal_to([{"path": "SKILL.md", "content": "# Built-in Tool"}]))
            assert_that(body["version"], equal_to(None))
            assert_that(body["has_draft"], equal_to(True))

        with then("the fork is its own lineage and the built-in stays untouched"):
            fork = next(s for s in client.get(_BASE, headers=_auth(context)).json()["items"] if s["id"] == body["id"])
            assert_that(fork["source"], equal_to("custom"))
            builtin = client.get(f"{_BASE}/{builtin_id}", headers=_auth(context)).json()
            assert_that(builtin["source"], equal_to("aai_cli"))
            assert_that(builtin["version"], equal_to(1))
            assert_that(builtin["has_draft"], equal_to(False))


def test_forked_skill_can_apply_a_source_update_without_repinning_existing_agents():
    with given([*_GIVEN, there_is_a_skill(name="Built-in Tool", global_skill=True)]) as context:
        client: TestClient = context.client
        source_id = context.skill.id
        fork = client.post(f"{_BASE}/{source_id}/fork", headers=_auth(context)).json()
        fork_id = fork["id"]
        client.post(f"{_BASE}/{fork_id}/draft/publish", headers=_auth(context))

        from api.domains.skills.repository import SkillRepository

        repository: SkillRepository = context.injector.get(SkillRepository)
        repository.publish_version(source_id, [("SKILL.md", "# Source v2")])

        before = client.get(f"{_BASE}/{fork_id}", headers=_auth(context)).json()
        assert_that(before["update_available"], equal_to(True))

        response = client.post(f"{_BASE}/{fork_id}/source-update", headers=_auth(context))
        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["version"], equal_to(2))
        assert_that(response.json()["source_skill_version"], equal_to(2))
        assert_that(response.json()["update_available"], equal_to(False))
        assert_that(response.json()["files"], equal_to([{"path": "SKILL.md", "content": "# Source v2"}]))

        repository.publish_version(source_id, [("SKILL.md", "# Source v3")])
        client.post(f"{_BASE}/{fork_id}/draft", headers=_auth(context))
        client.patch(
            f"{_BASE}/{fork_id}/draft",
            json={"files": _files(content="# Local draft")},
            headers=_auth(context),
        )
        draft_update = client.post(f"{_BASE}/{fork_id}/source-update", headers=_auth(context))
        assert_that(draft_update.status_code, equal_to(status.HTTP_200_OK))
        assert_that(draft_update.json()["version"], equal_to(2))
        assert_that(draft_update.json()["has_draft"], equal_to(True))
        assert_that(draft_update.json()["update_available"], equal_to(False))
        assert_that(draft_update.json()["files"], equal_to([{"path": "SKILL.md", "content": "# Source v3"}]))


def test_fork_builtin_skill_opens_a_draft_seeded_from_the_fork():
    with given([*_GIVEN, there_is_a_skill(name="Built-in Tool", global_skill=True)]) as context:
        client: TestClient = context.client
        forked = client.post(f"{_BASE}/{context.skill.id}/fork", headers=_auth(context)).json()

        with when("I fetch the fork's in-flight draft"):
            draft = client.get(f"{_BASE}/{forked['id']}/draft", headers=_auth(context))

        with then("it carries the built-in's content, ready to edit"):
            assert_that(draft.status_code, equal_to(status.HTTP_200_OK))
            assert_that(draft.json()["files"], equal_to([{"path": "SKILL.md", "content": "# Built-in Tool"}]))


def test_unpublished_fork_can_apply_a_newer_source_update_to_its_draft():
    with given([*_GIVEN, there_is_a_skill(name="Built-in Tool", global_skill=True)]) as context:
        client: TestClient = context.client
        source_id = context.skill.id
        fork = client.post(f"{_BASE}/{source_id}/fork", headers=_auth(context)).json()

        from api.domains.skills.repository import SkillRepository

        context.injector.get(SkillRepository).publish_version(source_id, [("SKILL.md", "# Built-in Tool v2")])

        with when("the upstream publishes before the fork's initial draft is published"):
            updated = client.post(f"{_BASE}/{fork['id']}/source-update", headers=_auth(context))

        with then("Apply Update replaces the fork draft instead of reporting no update"):
            assert_that(updated.status_code, equal_to(status.HTTP_200_OK))
            assert_that(updated.json()["version"], equal_to(None))
            assert_that(updated.json()["has_draft"], equal_to(True))
            assert_that(updated.json()["files"], equal_to(_files(content="# Built-in Tool v2")))


def test_fork_builtin_skill_disambiguates_name_when_org_already_has_one():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Built-in Tool"),
            there_is_a_skill(name="Built-in Tool", global_skill=True),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I fork the built-in into an org that already has a same-named skill"):
            response = client.post(f"{_BASE}/{context.skill.id}/fork", headers=_auth(context))

        with then("the fork's name is disambiguated"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["name"], equal_to("Built-in Tool (fork)"))
            assert_that(response.json()["root_dir"], equal_to(response.json()["slug"]))


def test_fork_custom_skill_creates_an_independent_draft():
    with given([*_GIVEN, there_is_a_skill(name="Custom Tool")]) as context:
        with when("I fork a custom skill"):
            response = context.client.post(f"{_BASE}/{context.skill.id}/fork", headers=_auth(context))

        with then("it creates an independent draft"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["source"], equal_to("custom"))
            assert_that(response.json()["version"], equal_to(None))
            assert_that(response.json()["has_draft"], equal_to(True))


def test_agent_owner_can_create_private_skill_and_org_list_cannot_see_it():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        agent_base = _AGENT_BASE.format(organization_id=context.organization.id, agent_id=context.agent.id)
        response = context.client.post(
            agent_base,
            json={"name": "Private Skill", "files": [{"path": "SKILL.md", "content": "# Private"}]},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
        body = response.json()
        assert_that(body["scope"], equal_to("agent"))
        assert_that(body["agent_id"], equal_to(str(context.agent.id)))
        assert_that(body["version"], equal_to(None))
        assert_that(body["has_draft"], equal_to(True))

        org_response = context.client.get(_BASE, headers=_auth(context))
        assert_that([skill["id"] for skill in org_response.json()["items"]], not_(has_item(body["id"])))


def test_agent_owner_can_delete_unused_private_skill_lineage():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        agent_base = _AGENT_BASE.format(organization_id=context.organization.id, agent_id=context.agent.id)
        created = client.post(
            agent_base,
            json={"name": "Unused Private Skill", "files": _files(content="# Private")},
            headers=_auth(context),
        )
        skill_id = created.json()["id"]

        with when("the owner deletes an unused private Skill with its initial draft"):
            response = client.delete(f"{agent_base}/{skill_id}", headers=_auth(context))

        with then("the private Skill lineage and its draft are gone"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(
                client.get(f"{agent_base}/{skill_id}/files", headers=_auth(context)).status_code,
                equal_to(status.HTTP_404_NOT_FOUND),
            )


def test_agent_private_skill_lineage_delete_is_blocked_when_any_version_is_assigned():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        agent_base = _AGENT_BASE.format(organization_id=context.organization.id, agent_id=context.agent.id)
        created = client.post(
            agent_base,
            json={"name": "Assigned Private Skill", "files": _files(content="# Private v1")},
            headers=_auth(context),
        )
        skill_id = created.json()["id"]
        published_v1 = client.post(f"{agent_base}/{skill_id}/draft/publish", headers=_auth(context))
        assert_that(published_v1.status_code, equal_to(status.HTTP_201_CREATED))

        from api.domains.skills.repository import SkillRepository

        skill_repository: SkillRepository = context.injector.get(SkillRepository)
        context.skill = skill_repository.get_by_id(UUID(skill_id))
        assert context.skill is not None
        skill_is_assigned_to_agent()(context)

        client.post(f"{agent_base}/{skill_id}/draft", headers=_auth(context))
        client.patch(
            f"{agent_base}/{skill_id}/draft",
            json={"files": _files(content="# Private v2")},
            headers=_auth(context),
        )
        published_v2 = client.post(f"{agent_base}/{skill_id}/draft/publish", headers=_auth(context))

        with when("the owner deletes a private Skill whose historical version is assigned"):
            response = client.delete(f"{agent_base}/{skill_id}", headers=_auth(context))

        with then("the lineage remains because an Agent still pins one of its versions"):
            assert_that(published_v2.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("Agent"))


def test_agent_owner_can_list_private_skill_with_visible_shared_skills():
    with given([*_GIVEN, there_is_an_agent(), there_is_a_skill(name="Shared Skill")]) as context:
        agent_base = _AGENT_BASE.format(organization_id=context.organization.id, agent_id=context.agent.id)
        private = context.client.post(
            agent_base,
            json={"name": "Private Skill", "files": [{"path": "SKILL.md", "content": "# Private"}]},
            headers=_auth(context),
        ).json()

        response = context.client.get(agent_base, headers=_auth(context))
        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        ids = [skill["id"] for skill in response.json()["items"]]
        assert_that(ids, has_items(private["id"], str(context.skill.id)))


def test_agent_owner_can_draft_publish_read_and_prune_private_skill_versions():
    """Agent-private lifecycle endpoints must use the Agent visibility path,
    rather than accidentally falling back to Organization-owned lookup rules."""
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        agent_base = _AGENT_BASE.format(organization_id=context.organization.id, agent_id=context.agent.id)

        with when("the owner creates a private Skill and publishes its first draft"):
            created = client.post(
                agent_base,
                json={"name": "Private Lifecycle", "files": _files(content="# Private draft")},
                headers=_auth(context),
            )
            skill_id = created.json()["id"]
            draft = client.get(f"{agent_base}/{skill_id}/draft", headers=_auth(context))
            published_v1 = client.post(f"{agent_base}/{skill_id}/draft/publish", headers=_auth(context))

        with then("draft and published content remain accessible through Agent routes"):
            assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(draft.status_code, equal_to(status.HTTP_200_OK))
            assert_that(draft.json()["files"], equal_to(_files(content="# Private draft")))
            assert_that(published_v1.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(published_v1.json()["version"], equal_to(1))
            assert_that(
                client.get(f"{agent_base}/{skill_id}/versions/1", headers=_auth(context)).json()["files"],
                equal_to(_files(content="# Private draft")),
            )

        client.post(f"{agent_base}/{skill_id}/draft", headers=_auth(context))
        client.patch(
            f"{agent_base}/{skill_id}/draft",
            json={"files": _files(content="# Private v2")},
            headers=_auth(context),
        )
        published_v2 = client.post(f"{agent_base}/{skill_id}/draft/publish", headers=_auth(context))

        with when("the owner prunes an unpinned historical version"):
            deleted = client.delete(f"{agent_base}/{skill_id}/versions/1", headers=_auth(context))
            versions = client.get(f"{agent_base}/{skill_id}/versions", headers=_auth(context))

        with then("only the current immutable version remains"):
            assert_that(published_v2.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(deleted.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that([version["version"] for version in versions.json()], equal_to([2]))


def test_agent_owner_can_fork_and_apply_update_from_a_visible_shared_skill():
    with given([*_GIVEN, there_is_an_agent(), there_is_a_skill(name="Platform Source", global_skill=True)]) as context:
        client: TestClient = context.client
        agent_base = _AGENT_BASE.format(organization_id=context.organization.id, agent_id=context.agent.id)
        source_id = context.skill.id

        with when("the owner forks a Platform Skill into the Agent scope"):
            fork = client.post(f"{agent_base}/{source_id}/fork", headers=_auth(context))
            fork_id = fork.json()["id"]
            published = client.post(f"{agent_base}/{fork_id}/draft/publish", headers=_auth(context))

        with then("the fork is Agent-private and tracks its source version"):
            assert_that(fork.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(fork.json()["scope"], equal_to("agent"))
            assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(published.json()["source_skill_id"], equal_to(str(source_id)))
            assert_that(published.json()["source_skill_version"], equal_to(1))

        from api.domains.skills.repository import SkillRepository

        repository: SkillRepository = context.injector.get(SkillRepository)
        repository.publish_version(source_id, [("SKILL.md", "# Platform source v2")])

        with when("the owner applies the newer direct-source version"):
            updated = client.post(f"{agent_base}/{fork_id}/source-update", headers=_auth(context))

        with then("the Agent fork publishes the selected source snapshot"):
            assert_that(updated.status_code, equal_to(status.HTTP_200_OK))
            assert_that(updated.json()["version"], equal_to(2))
            assert_that(updated.json()["source_skill_version"], equal_to(2))
            assert_that(updated.json()["files"], equal_to(_files(content="# Platform source v2")))


def test_member_without_agent_access_cannot_create_private_skill():
    with given([*_GIVEN, there_is_an_agent(), _there_is_a_member_actor()]) as context:
        agent_base = _AGENT_BASE.format(organization_id=context.organization.id, agent_id=context.agent.id)
        response = context.client.post(
            agent_base,
            json={"name": "Private Skill", "files": [{"path": "SKILL.md", "content": "# Private"}]},
            headers=_auth(context),
        )
        # Agent visibility is intentionally fail-closed to avoid leaking an
        # inaccessible Agent's existence.
        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_agent_private_skill_routes_hide_another_agents_skills_from_a_same_org_member():
    with given([*_GIVEN, there_is_an_agent(name="Private Skill Owner")]) as context:
        client: TestClient = context.client
        private_agent = context.agent
        private_base = _AGENT_BASE.format(organization_id=context.organization.id, agent_id=private_agent.id)

        created = client.post(
            private_base,
            json={"name": "Private Skill", "files": _files(content="# Private")},
            headers=_auth(context),
        )
        skill_id = created.json()["id"]
        client.post(f"{private_base}/{skill_id}/draft/publish", headers=_auth(context))
        client.post(f"{private_base}/{skill_id}/draft", headers=_auth(context))

        there_is_an_agent(name="Accessible Agent")(context)
        accessible_agent = context.agent
        accessible_base = _AGENT_BASE.format(organization_id=context.organization.id, agent_id=accessible_agent.id)
        _there_is_a_member_actor()(context)
        there_is_agent_access(agent_id=accessible_agent.id)(context)

        with when("a member with access to a different Agent requests the private Skill routes"):
            accessible_list = client.get(accessible_base, headers=_auth(context))
            responses = [
                client.get(private_base, headers=_auth(context)),
                client.get(f"{private_base}/{skill_id}/files", headers=_auth(context)),
                client.get(f"{private_base}/{skill_id}/versions", headers=_auth(context)),
                client.get(f"{private_base}/{skill_id}/versions/1", headers=_auth(context)),
                client.get(f"{private_base}/{skill_id}/draft", headers=_auth(context)),
                client.patch(
                    f"{private_base}/{skill_id}/draft",
                    json={"files": _files(content="# Unauthorized")},
                    headers=_auth(context),
                ),
                client.delete(f"{private_base}/{skill_id}", headers=_auth(context)),
                client.delete(f"{private_base}/{skill_id}/versions/1", headers=_auth(context)),
            ]

        with then("their access to the other Agent does not reveal or mutate the private Skill"):
            assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(accessible_list.status_code, equal_to(status.HTTP_200_OK))
            assert_that([response.status_code for response in responses], equal_to([status.HTTP_404_NOT_FOUND] * 8))


def test_member_cannot_fork_builtin_skill():
    with given(
        [*_GIVEN, there_is_a_skill(name="Built-in Tool", global_skill=True), _there_is_a_member_actor()]
    ) as context:
        with when("a Member tries to fork a built-in skill"):
            response = context.client.post(f"{_BASE}/{context.skill.id}/fork", headers=_auth(context))

        with then("it returns 403"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_member_cannot_start_skill_draft():
    with given([*_GIVEN, there_is_a_skill(name="Member Cannot Draft"), _there_is_a_member_actor()]) as context:
        response = context.client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_member_cannot_read_skill_draft():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Member Cannot Read Draft"),
            _there_is_a_skill_draft(),
            _there_is_a_member_actor(),
        ]
    ) as context:
        client: TestClient = context.client

        with when("a member fetches the draft"):
            response = client.get(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with then("it returns 403"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_get_skill_draft_not_found_returns_404():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client

        with when("I fetch a draft that doesn't exist"):
            response = client.get(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_update_skill_draft_replaces_its_files():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client
        client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with when("I update the draft's content"):
            response = client.patch(
                f"{_BASE}/{context.skill.id}/draft",
                json={"files": _files(content="# Edited")},
                headers=_auth(context),
            )

        with then("the draft carries the new content, and nothing is published yet"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["files"], equal_to([{"path": "SKILL.md", "content": "# Edited"}]))

            skill_response = client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context))
            assert_that(skill_response.json()["version"], equal_to(1))


def test_update_skill_draft_preserves_omitted_metadata_and_publishes_it():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Metadata Skill", required_providers=[SecretProvider.GITHUB]),
            _set_skill_description("Keep this description"),
        ]
    ) as context:
        client: TestClient = context.client
        client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        response = client.patch(
            f"{_BASE}/{context.skill.id}/draft",
            json={"files": _files(content="# Metadata")},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["description"], equal_to("Keep this description"))
        assert_that(response.json()["required_providers"], equal_to(["github"]))

        published = client.post(f"{_BASE}/{context.skill.id}/draft/publish", headers=_auth(context))
        assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))
        skill = client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context)).json()
        assert_that(skill["description"], equal_to("Keep this description"))
        assert_that(skill["required_providers"], equal_to(["github"]))


def test_update_skill_draft_explicit_null_clears_metadata_before_publish():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Clearable Metadata", required_providers=[SecretProvider.GITHUB]),
            _set_skill_description("Clear this description"),
        ]
    ) as context:
        client: TestClient = context.client
        client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        response = client.patch(
            f"{_BASE}/{context.skill.id}/draft",
            json={"files": _files(content="# Cleared"), "description": None, "required_providers": None},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["description"], equal_to(None))
        assert_that(response.json()["required_providers"], equal_to([]))

        published = client.post(f"{_BASE}/{context.skill.id}/draft/publish", headers=_auth(context))
        assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))
        skill = client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context)).json()
        assert_that(skill["description"], equal_to(None))
        assert_that(skill["required_providers"], equal_to([]))


def test_update_skill_draft_with_path_traversal_returns_400():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client
        client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with when("I update the draft with a file escaping the skill root"):
            response = client.patch(
                f"{_BASE}/{context.skill.id}/draft",
                json={
                    "files": [
                        {"path": "SKILL.md", "content": "# Skill"},
                        {"path": "../../../etc/passwd", "content": "root:x:0:0:"},
                    ]
                },
                headers=_auth(context),
            )

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_update_skill_draft_with_oversized_file_returns_400():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client
        client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with when("I update the draft with a file above the 1 MB limit"):
            response = client.patch(
                f"{_BASE}/{context.skill.id}/draft",
                json={"files": _files(content="x" * (1024 * 1024 + 1))},
                headers=_auth(context),
            )

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_get_builtin_skill_draft_returns_403():
    with given([*_GIVEN, there_is_a_skill(name="Built-in Draft", global_skill=True)]) as context:
        response = context.client.get(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_update_skill_draft_not_found_returns_404():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client

        with when("I update a draft that doesn't exist"):
            response = client.patch(
                f"{_BASE}/{context.skill.id}/draft",
                json={"files": _files()},
                headers=_auth(context),
            )

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_discard_skill_draft_removes_it():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client
        client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with when("I discard the draft"):
            response = client.delete(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with then("it is gone"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            get_response = client.get(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))
            assert_that(get_response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_discard_skill_draft_not_found_returns_404():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client

        with when("I discard a draft that doesn't exist"):
            response = client.delete(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_publish_skill_draft_creates_the_next_version_and_clears_the_draft():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client
        client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))
        client.patch(
            f"{_BASE}/{context.skill.id}/draft",
            json={"files": _files(content="# Rewritten")},
            headers=_auth(context),
        )

        with when("I publish the draft"):
            response = client.post(f"{_BASE}/{context.skill.id}/draft/publish", headers=_auth(context))

        with then("the published version advances, serves the new content, and the draft is cleared"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["version"], equal_to(2))

            files_response = client.get(f"{_BASE}/{context.skill.id}/files", headers=_auth(context))
            body = files_response.json()
            assert_that(body["version"], equal_to(2))
            assert_that(body["files"], equal_to([{"path": "SKILL.md", "content": "# Rewritten"}]))

            draft_response = client.get(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))
            assert_that(draft_response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_publish_skill_draft_not_found_returns_404():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client

        with when("I publish a draft that doesn't exist"):
            response = client.post(f"{_BASE}/{context.skill.id}/draft/publish", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_member_cannot_publish_skill_draft():
    with given([*_GIVEN, there_is_a_skill(name="Member Cannot Publish"), _there_is_a_member_actor()]) as context:
        response = context.client.post(f"{_BASE}/{context.skill.id}/draft/publish", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_delete_unused_organization_skill_lineage_removes_all_versions_and_draft():
    with given([*_GIVEN, there_is_a_skill(name="Unused Organization Skill")]) as context:
        client: TestClient = context.client
        from api.domains.skills.repository import SkillRepository

        repository: SkillRepository = context.injector.get(SkillRepository)
        _publish_new_version(client, context, "# v2")
        draft = client.post(f"{_BASE}/{context.skill.id}/draft", headers=_auth(context))

        with when("the organization manager deletes an unused custom Skill lineage"):
            response = client.delete(f"{_BASE}/{context.skill.id}", headers=_auth(context))

        with then("the Skill, every version, and its draft are deleted"):
            assert_that(draft.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(
                client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context)).status_code,
                equal_to(status.HTTP_404_NOT_FOUND),
            )
            assert_that(
                client.get(f"{_BASE}/{context.skill.id}/versions", headers=_auth(context)).status_code,
                equal_to(status.HTTP_404_NOT_FOUND),
            )
            assert_that(repository.get_by_id(context.skill.id), equal_to(None))
            assert_that(repository.list_versions(context.skill.id), equal_to([]))
            assert_that(repository.get_draft(context.skill.id), equal_to(None))


def test_delete_organization_skill_requires_skill_manage_permission():
    with given([*_GIVEN, there_is_a_skill(name="Member Cannot Delete"), _there_is_a_member_actor()]) as context:
        response = context.client.delete(f"{_BASE}/{context.skill.id}", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_delete_organization_skill_requires_authentication():
    with given([*_GIVEN, there_is_a_skill(name="Unauthenticated Delete")]) as context:
        response = context.client.delete(f"{_BASE}/{context.skill.id}")

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_delete_organization_skill_not_found_returns_404():
    with given(_GIVEN) as context:
        response = context.client.delete(f"{_BASE}/{uuid7()}", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_delete_organization_builtin_skill_returns_403():
    with given([*_GIVEN, there_is_a_skill(name="Built-in Skill", global_skill=True)]) as context:
        response = context.client.delete(f"{_BASE}/{context.skill.id}", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_delete_organization_skill_is_blocked_when_any_version_is_pinned_by_an_agent():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Pinned Historical Skill"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        _publish_new_version(client, context, "# v2")

        with when("the organization manager deletes a Skill whose historical version is pinned"):
            response = client.delete(f"{_BASE}/{context.skill.id}", headers=_auth(context))

        with then("the whole lineage remains and the response identifies the Agent usage"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("Agent"))
            assert_that(
                client.get(f"{_BASE}/{context.skill.id}/versions", headers=_auth(context)).status_code,
                equal_to(status.HTTP_200_OK),
            )


def test_delete_organization_skill_is_blocked_when_required_by_a_template():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Template Required Skill"),
            there_is_a_template(),
            there_is_a_template_skill(),
        ]
    ) as context:
        response = context.client.delete(f"{_BASE}/{context.skill.id}", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("Template"))


def test_delete_organization_skill_is_blocked_when_used_as_a_fork_source():
    with given([*_GIVEN, there_is_a_skill(name="Fork Source Skill")]) as context:
        client: TestClient = context.client
        source_id = context.skill.id
        fork = client.post(f"{_BASE}/{source_id}/fork", headers=_auth(context))

        response = client.delete(f"{_BASE}/{source_id}", headers=_auth(context))

        assert_that(fork.status_code, equal_to(status.HTTP_201_CREATED))
        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("fork"))


def test_member_cannot_delete_skill_version():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill"), _there_is_a_member_actor()]) as context:
        response = context.client.delete(f"{_BASE}/{context.skill.id}/versions/1", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_delete_skill_version_requires_auth():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        response = context.client.delete(f"{_BASE}/{context.skill.id}/versions/1")

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_delete_skill_version_not_found_returns_404():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client

        with when("I delete a version that was never published"):
            response = client.delete(f"{_BASE}/{context.skill.id}/versions/99", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_delete_skill_version_for_aai_cli_skill_returns_403():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill", global_skill=True)]) as context:
        client: TestClient = context.client

        with when("I try to delete a built-in skill's version"):
            response = client.delete(f"{_BASE}/{context.skill.id}/versions/1", headers=_auth(context))

        with then("it returns 403"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_delete_historical_skill_version_returns_204():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client
        _publish_new_version(client, context, "# v2")

        with when("I delete the historical version 1"):
            response = client.delete(f"{_BASE}/{context.skill.id}/versions/1", headers=_auth(context))

        with then("version 1 is gone and version 2 remains current"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            versions = client.get(f"{_BASE}/{context.skill.id}/versions", headers=_auth(context)).json()
            assert_that([v["version"] for v in versions], equal_to([2]))
            assert_that(
                client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context)).json()["version"], equal_to(2)
            )


def test_delete_latest_skill_version_when_unassigned_returns_204():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client
        _publish_new_version(client, context, "# v2")

        with when("I delete the latest version 2 while no agent uses the skill"):
            response = client.delete(f"{_BASE}/{context.skill.id}/versions/2", headers=_auth(context))

        with then("it is removed and version 1 becomes current"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            versions = client.get(f"{_BASE}/{context.skill.id}/versions", headers=_auth(context)).json()
            assert_that([v["version"] for v in versions], equal_to([1]))
            assert_that(
                client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context)).json()["version"], equal_to(1)
            )


def test_delete_skill_version_pinned_by_agent_returns_409():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Versioned Skill"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        _publish_new_version(client, context, "# v2")
        from api.domains.agents.repository import AgentRepository

        agent_repo: AgentRepository = context.injector.get(AgentRepository)
        agent_repo.re_pin_skill(context.agent.id, context.skill.id, 2)

        with when("I try to delete a version the agent is pinned to"):
            response = client.delete(f"{_BASE}/{context.skill.id}/versions/2", headers=_auth(context))

        with then("it returns 409 and the version stays"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("pinned by an agent"))
            versions = client.get(f"{_BASE}/{context.skill.id}/versions", headers=_auth(context)).json()
            assert_that([v["version"] for v in versions], equal_to([2, 1]))


def test_delete_skill_version_when_only_version_returns_409():
    with given([*_GIVEN, there_is_a_skill(name="Versioned Skill")]) as context:
        client: TestClient = context.client

        with when("I try to delete a skill's only version"):
            response = client.delete(f"{_BASE}/{context.skill.id}/versions/1", headers=_auth(context))

        with then("it returns 409 and the version stays"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("only version"))
            assert_that(
                client.get(f"{_BASE}/{context.skill.id}/versions", headers=_auth(context)).json(),
                has_items(has_item("version")),
            )


def test_composite_fk_blocks_db_level_delete_of_pinned_version():
    """The composite FK on agent_skill(skill_id, pinned_version) is the DB-level
    safety net for the concurrent delete/pin race — bypassing the service's
    application-level check, a raw DELETE on a pinned skill_version must fail."""
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Pinned Skill"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        from sqlalchemy.exc import IntegrityError
        from sqlmodel import Session, col, delete, select

        from api.domains.skills.models import SkillVersion
        from api.domains.skills.repository import SkillRepository

        repo: SkillRepository = context.injector.get(SkillRepository)

        with when("I try to delete the pinned version at the DB level"):
            with Session(repo.delegate.engine) as session:
                version_row = session.exec(
                    select(SkillVersion).where(col(SkillVersion.skill_id) == context.skill.id)
                ).first()
                assert version_row is not None

                with then("the composite FK raises IntegrityError"):
                    try:
                        session.exec(  # type: ignore[call-overload]
                            delete(SkillVersion).where(col(SkillVersion.id) == version_row.id)
                        )
                        session.commit()
                        raise AssertionError("Expected IntegrityError")
                    except IntegrityError:
                        session.rollback()


def test_delete_organization_skill_is_blocked_when_required_by_an_org_template_draft():
    """An unpublished Organization Draft Template Version holds a real reference:
    deleting its required Skill would silently invalidate the draft.

    The RESTRICT foreign key is the database-level net here, so this asserts the
    contract rather than which layer enforces it; the application-level check in
    `delete_skill_if_unused` keeps the blocker deterministic and consistent with
    the five sibling association tables."""
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Draft Required Skill"),
            there_is_an_org_template_draft(),
            there_is_an_org_template_draft_skill(),
        ]
    ) as context:
        with when("I try to delete a skill an org template draft requires"):
            response = context.client.delete(f"{_BASE}/{context.skill.id}", headers=_auth(context))

        with then("deletion is refused and the skill survives"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(
                context.client.get(f"{_BASE}/{context.skill.id}", headers=_auth(context)).status_code,
                equal_to(status.HTTP_200_OK),
            )


def test_org_template_draft_counts_as_a_skill_version_reference():
    """`is_skill_version_referenced_anywhere` is a pure query with no database
    fallback behind it, so this covers the org-draft clause directly rather than
    through an endpoint the RESTRICT foreign key would protect anyway."""
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Draft Referenced Skill"),
            there_is_an_org_template_draft(),
        ]
    ) as context:
        client: TestClient = context.client
        _publish_new_version(client, context, "# v2")
        there_is_an_org_template_draft_skill(skill_version=2)(context)
        repository: SkillRepository = context.injector.get(SkillRepository)

        with when("I ask whether each version is referenced"):
            pinned = repository.is_skill_version_referenced_anywhere(context.skill.id, 2)
            unpinned = repository.is_skill_version_referenced_anywhere(context.skill.id, 1)

        with then("only the version the draft pins counts as referenced"):
            assert_that(pinned, equal_to(True))
            assert_that(unpinned, equal_to(False))


def test_delete_skill_version_required_by_an_org_template_draft_returns_409():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Draft Versioned Skill"),
            there_is_an_org_template_draft(),
        ]
    ) as context:
        client: TestClient = context.client
        _publish_new_version(client, context, "# v2")
        there_is_an_org_template_draft_skill(skill_version=2)(context)

        with when("I try to delete the exact version the draft pins"):
            response = client.delete(f"{_BASE}/{context.skill.id}/versions/2", headers=_auth(context))

        with then("it returns 409 and the version stays"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            versions = client.get(f"{_BASE}/{context.skill.id}/versions", headers=_auth(context)).json()
            assert_that([v["version"] for v in versions], equal_to([2, 1]))
