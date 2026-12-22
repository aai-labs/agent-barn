from datetime import UTC, datetime

import pytest
from hamcrest import assert_that, equal_to, has_entry, is_not, none

from api.domains.restore_points.models import selection_from_manifest

_MANIFEST = {
    "version": 2,
    "agent_type": "hermes",
    "template_key": "recorded-template",
    "template_version": 1,
    "template_selection_type": "organization",
    "override_version": None,
    "model": "",
    "effective_model": "",
    "approval_mode": "auto",
    "verbose_mode": False,
    "skills": [],
}


def _replayed(manifest: dict) -> dict:
    selection = selection_from_manifest(manifest, datetime.now(UTC))
    assert selection is not None
    return selection.model_dump(exclude_unset=True)


def test_a_manifest_recorded_before_turn_limits_leaves_the_limit_alone() -> None:
    assert_that(_replayed(_MANIFEST), is_not(has_entry("max_turns", none())))


def test_a_recorded_turn_limit_is_replayed() -> None:
    assert_that(_replayed({**_MANIFEST, "max_turns": 150})["max_turns"], equal_to(150))


def test_a_recorded_platform_default_is_replayed_as_a_cleared_limit() -> None:
    assert_that(_replayed({**_MANIFEST, "max_turns": None}), has_entry("max_turns", none()))


@pytest.mark.parametrize(
    ("version", "agent_type", "recorded", "replayed"),
    [
        (2, "openclaw", "auto", "off"),
        (2, "hermes", "auto", "auto"),
        (2, "hermes", "manual", "manual"),
        (3, "openclaw", "auto", "auto"),
        (3, "openclaw", "manual", "manual"),
    ],
)
def test_an_openclaw_mode_recorded_before_it_had_an_effect_is_replayed_as_off(
    version: int, agent_type: str, recorded: str, replayed: str
) -> None:
    manifest = {**_MANIFEST, "version": version, "agent_type": agent_type, "approval_mode": recorded}

    assert_that(_replayed(manifest)["approval_mode"], equal_to(replayed))


def test_a_manifest_without_pins_cannot_be_replayed() -> None:
    assert_that(selection_from_manifest({**_MANIFEST, "version": 1}, datetime.now(UTC)), none())
