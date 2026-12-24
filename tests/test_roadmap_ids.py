"""The roadmap's task IDs stay unique, are never reused, and the "Next free IDs" line stays ahead of every ID."""

import re
import unittest
from pathlib import Path

import _testkit  # noqa: F401

ROADMAP = (Path(__file__).resolve().parent.parent / "ROADMAP.md").read_text(encoding="utf-8")
LETTERS = "SCPUFARED" + "B"
ID = re.compile(rf"^[{LETTERS}][0-9]+$")


def open_ids(text: str) -> list[str]:
    return re.findall(rf"^### ([{LETTERS}][0-9]+)\. ", text, re.M)


def done_ids(text: str) -> list[str]:
    section = text.split("# Done register", 1)[1].split("\n# ", 1)[0]
    return re.findall(rf"^\| ([{LETTERS}][0-9]+) \|", section, re.M)


def next_free(text: str) -> dict[str, int]:
    line = re.search(r"\*\*Next free IDs:\*\* (.+)\.", text)
    assert line, "the 'Next free IDs' line is missing"
    return {m[0]: int(m[1:]) for m in (part.strip() for part in line.group(1).split(","))}


class RoadmapIdTests(unittest.TestCase):
    def test_ids_are_well_formed_and_unique_across_open_and_done(self):
        opened, done = open_ids(ROADMAP), done_ids(ROADMAP)
        self.assertGreater(len(opened), 20)
        self.assertGreater(len(done), 20)
        everything = opened + done
        for task_id in everything:
            self.assertRegex(task_id, ID)
        duplicates = sorted({i for i in everything if everything.count(i) > 1})
        self.assertEqual(duplicates, [], "an ID is used twice (IDs are never reused)")

    def test_next_free_ids_are_ahead_of_every_used_id(self):
        free = next_free(ROADMAP)
        used: dict[str, int] = {}
        for task_id in open_ids(ROADMAP) + done_ids(ROADMAP):
            used[task_id[0]] = max(used.get(task_id[0], 0), int(task_id[1:]))
        for letter, highest in used.items():
            self.assertIn(letter, free, f"'Next free IDs' has no entry for {letter}")
            self.assertGreater(free[letter], highest, f"next free {letter} must be above {letter}{highest}")

    def test_every_open_task_has_the_standard_fields(self):
        blocks = re.split(r"^### ", ROADMAP.split("# Done register", 1)[0], flags=re.M)[1:]
        for block in blocks:
            title = block.splitlines()[0]
            if not ID.match(title.split(".")[0]):
                continue
            with self.subTest(task=title):
                self.assertIn("- **Status:**", block)
                self.assertIn("**Priority:**", block)


if __name__ == "__main__":
    unittest.main()
