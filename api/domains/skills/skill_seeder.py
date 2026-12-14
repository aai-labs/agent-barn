import logging

from sqlalchemy.exc import IntegrityError

from api.domains.agents.aai_cli_skills import (
    AAI_CLI_PROVIDER_SKILLS,
    root_relative_files,
)
from api.domains.skills.files import entry_declares_description
from api.domains.skills.models import Skill, SkillSource
from api.domains.skills.repository import SkillRepository
from api.domains.templates.slug import slugify

logger = logging.getLogger(__name__)


def _bootstrap_pointer(skill_def: dict, slug: str) -> str | None:
    pointer = skill_def.get("tools_pointer")
    if pointer is None:
        return None
    entry_path = skill_def.get("entry_path", "SKILL.md")
    return pointer.replace(f"./skills/aai-cli/{entry_path}", f"./skills/{slug}/SKILL.md")


def _version_to_supersede(repository: SkillRepository, skill: Skill) -> int | None:
    """The latest version number if no runtime can load it (0 when there is none), else None."""
    latest = repository.get_latest_version(skill.id)
    if latest is None:
        return 0
    entry = next(
        (file for file in repository.get_files(latest.id) if file.path == (skill.entry_path or "SKILL.md")),
        None,
    )
    if entry is not None and entry_declares_description(entry.content):
        return None
    return latest.version


def _bundled_files(skill_def: dict, slug: str) -> list[tuple[str, str]]:
    return root_relative_files(
        skill_def["files"],
        entry_path=skill_def.get("entry_path"),
        root_dir=slug,
    )


def _repair_unloadable_skill(repository: SkillRepository, skill: Skill, skill_def: dict) -> None:
    """Publish the bundled tree over a built-in whose latest version no runtime can load.

    Lineages migrated from the pre-Skill-Library archives kept their legacy
    ``<provider>_skill.md`` body, which has no frontmatter, as ``SKILL.md``. A new
    version is appended, so history and existing pins are untouched: Agents that
    mount the built-in implicitly pick it up on their next start, and pinned
    Agents and Templates move only when someone repins them.
    """
    if skill.source != SkillSource.AAI_CLI:
        return
    superseded = _version_to_supersede(repository, skill)
    if superseded is None:
        return
    # The repair version is the bundle, so the lineage's denormalized metadata follows
    # it, as publishing a draft does. Implicit mounting filters on the lineage's
    # required_providers, so a migrated row with none would never be mounted.
    description = skill_def.get("description") or skill.description
    providers = skill_def["required_providers"]
    if skill.description != description or skill.required_providers != providers:
        skill.description = description
        skill.required_providers = providers
        repository.save(skill)
    try:
        version = repository.publish_version(
            skill.id,
            _bundled_files(skill_def, skill.slug),
            description=description,
            required_providers=providers,
            after_version=superseded,
        )
    except IntegrityError:
        # Another API replica starting at the same time published the repair first.
        logger.info("Platform Skill %s was repaired concurrently by another replica", skill.name)
        return
    logger.warning(
        "Republished Platform Skill %s as v%s: its latest SKILL.md had no description frontmatter",
        skill.name,
        version.version,
    )


def seed_aai_cli_skills(repository: SkillRepository) -> None:
    """Insert missing Platform Skills and repair built-ins no runtime can load.

    These bundled Markdown files are bootstrap data only. Once a Platform Skill exists,
    its drafts and published versions are owned by the Platform Skill authoring
    flow; API startup never overwrites database-managed content or metadata. The one
    exception is a built-in whose latest ``SKILL.md`` lacks the ``description``
    frontmatter OpenClaw requires: startup appends the bundled tree as its next
    version, and syncs the lineage's description and providers to it, instead of
    leaving the Skill silently unmountable. Publishing such a built-in draft is
    rejected, so this never undoes a Platform Administrator's edit.
    """
    for skill_def in AAI_CLI_PROVIDER_SKILLS:
        name = skill_def["name"]
        slug = skill_def.get("slug") or slugify(name) or "skill"
        existing = repository.get_by_slug_global(slug)
        if existing is not None:
            _repair_unloadable_skill(repository, existing, skill_def)
            continue

        files = _bundled_files(skill_def, slug)
        providers = skill_def["required_providers"]
        skill = Skill(
            organization_id=None,
            agent_id=None,
            name=name,
            slug=slug,
            description=skill_def.get("description"),
            root_dir=slug,
            entry_path="SKILL.md",
            source=SkillSource.AAI_CLI,
            required_providers=providers,
            tools_pointer=_bootstrap_pointer(skill_def, slug),
        )
        try:
            repository.save(skill)
            repository.publish_version(
                skill.id,
                files,
                description=skill.description,
                required_providers=providers,
                after_version=0,
            )
        except IntegrityError:
            # Another API replica inserted this Skill, or published its v1 through the
            # repair path after seeing the row before its first version, first.
            logger.info("Platform Skill %s was seeded concurrently by another replica", name)
            continue
        logger.warning("Seeded Platform Skill: %s (v1)", name)
