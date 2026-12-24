"""The roadmap lists only open tasks; their IDs are unique and the "Next free IDs" line stays ahead of every ID."""

import re
import unittest
from pathlib import Path

import _testkit  # noqa: F401

ROADMAP = (Path(__file__).resolve().parent.parent / "ROADMAP.md").read_text(encoding="utf-8")
LETTERS = "SCPUFARED" + "B"
ID = re.compile(rf"^[{LETTERS}][0-9]+$")


def open_ids(text: str) -> list[str]:
    return re.findall(rf"^### ([{LETTERS}][0-9]+)\. ", text, re.M)


def next_free(text: str) -> dict[str, int]:
    line = re.search(r"\*\*Next free IDs:\*\* (.+)\.", text)
    assert line, "the 'Next free IDs' line is missing"
    return {m[0]: int(m[1:]) for m in (part.strip() for part in line.group(1).split(","))}


class RoadmapIdTests(unittest.TestCase):
    def test_ids_are_well_formed_and_unique(self):
        opened = open_ids(ROADMAP)
        self.assertGreater(len(opened), 20)
        for task_id in opened:
            self.assertRegex(task_id, ID)
        self.assertEqual(sorted({i for i in opened if opened.count(i) > 1}), [], "an ID is used twice")

    def test_finished_tasks_are_not_kept_here(self):
        self.assertNotIn("# Done register", ROADMAP)
        statuses = re.findall(r"^- \*\*Status:\*\* ([a-z ]+)", ROADMAP, re.M)
        self.assertNotIn("done", statuses)

    def test_next_free_ids_are_ahead_of_every_used_id(self):
        free = next_free(ROADMAP)
        used: dict[str, int] = {}
        for task_id in open_ids(ROADMAP):
            used[task_id[0]] = max(used.get(task_id[0], 0), int(task_id[1:]))
        for letter, highest in used.items():
            self.assertIn(letter, free, f"'Next free IDs' has no entry for {letter}")
            self.assertGreater(free[letter], highest, f"next free {letter} must be above {letter}{highest}")
        for letter in LETTERS:
            self.assertIn(letter, free)

    def test_every_task_has_the_standard_fields(self):
        blocks = re.split(r"^### ", ROADMAP, flags=re.M)[1:]
        count = 0
        for block in blocks:
            title = block.splitlines()[0]
            if not ID.match(title.split(".")[0]):
                continue
            count += 1
            with self.subTest(task=title):
                self.assertIn("- **Status:**", block)
                self.assertIn("**Priority:**", block)
        self.assertGreater(count, 20)


if __name__ == "__main__":
    unittest.main()
