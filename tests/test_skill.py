"""The head-jeeves skill: every /head-jeeves command loads SKILL.md into
Head Jeeves' context again, so the core stays short, and the reference it
points to lives in files beside it that he reads when needed."""

import re
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent / "skills" / "head-jeeves"
CORE = SKILL_DIR / "SKILL.md"
CORE_MAX_LINES = 180


def test_the_core_stays_short():
    assert len(CORE.read_text().splitlines()) <= CORE_MAX_LINES


def test_every_file_the_core_names_exists_beside_it():
    named = set(re.findall(r"`([a-z-]+\.md)`", CORE.read_text())) - {"SKILL.md", "CLAUDE.md", "MEMORY.md"}
    assert named, "the core names its reference files"
    for name in named:
        assert (SKILL_DIR / name).is_file(), name


def test_no_dated_incident_story_in_the_skill():
    # A lesson is a rule; the story of how it was learned (a project and a
    # date in parentheses) belongs in that project's CLAUDE.md, not here.
    for path in SKILL_DIR.glob("*.md"):
        assert not re.search(r"\([a-z0-9 -]+,? 20\d\d-\d\d-\d\d", path.read_text()), path.name
