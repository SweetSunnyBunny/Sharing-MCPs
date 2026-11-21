"""A skill inside a hidden (dot) folder is not a live skill.

A folder such as skills/.trash can hold retired skills. If the catalog only skipped
_underscore folders, a SKILL.md in .trash/ could be cataloged and injected as if it
were live.
"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from services import skill_runtime


def _write_skill(root: Path, folder: str, name: str):
    path = root / folder / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nname: {name}\ndescription: test skill {name}\n---\nbody", encoding="utf-8")


class SkillCatalogDotFolderTests(unittest.TestCase):
    def test_dot_and_underscore_folders_are_skipped_live_ones_kept(self):
        with TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            _write_skill(root, "live-skill", "live-skill")
            _write_skill(root, ".trash/old-skill", "old-skill")
            _write_skill(root, "_archived/2025-01-15/retired", "retired")
            _write_skill(root, "live-skill/references/.cache/nested", "nested-hidden")

            registry = skill_runtime.SkillRegistry(root, source="claude")
            paths = [Path(p).relative_to(root).as_posix() for p, _, _ in registry._build_snapshot()]

        self.assertEqual(paths, ["live-skill/SKILL.md"])


if __name__ == "__main__":
    unittest.main()
