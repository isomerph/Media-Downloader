"""Links in the Markdown docs must not break silently (Q01/R18).

Checks relative links, ``#fragment`` anchors (GitHub's rule) and file paths named in backticks. Web links are not
fetched: a test must not need the network."""

import re
import tempfile
import unittest
from pathlib import Path

import _testkit  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
FENCE = re.compile(r"^\s*(```|~~~)")
INLINE_CODE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
REF_USE = re.compile(r"!?\[[^\]]*\]\[([^\]]*)\]")
REF_DEF = re.compile(r"^\s*\[([^\]]+)\]:\s*<?(\S+?)>?(?:\s+.*)?$")
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
PATH_IN_CODE = re.compile(r"`((?:docs|src|tests|tools|benchmarks|\.github|packaging)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+)`")
WEB = ("http://", "https://", "mailto:", "computer://", "tel:")


def github_slug(text: str) -> str:
    """GitHub's heading anchor: lower-case, drop everything except letters, digits, spaces, hyphens and underscores,
    then spaces become hyphens (an emoji disappears but the space after it stays, giving a leading hyphen)."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [text](url) -> text
    text = text.replace("`", "").lower()
    text = "".join(c for c in text if c.isalnum() or c in " -_")
    return text.replace(" ", "-")


def anchors(markdown: str) -> set[str]:
    seen: dict[str, int] = {}
    out: set[str] = set()
    in_fence = False
    for line in markdown.splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = HEADING.match(line)
        if not m:
            continue
        slug = github_slug(m.group(2))
        n = seen.get(slug, 0)
        seen[slug] = n + 1
        out.add(slug if n == 0 else f"{slug}-{n}")
    return out


def prose_lines(markdown: str):
    """(line number, text with inline code blanked) for lines outside code fences."""
    in_fence = False
    for number, line in enumerate(markdown.splitlines(), 1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            yield number, INLINE_CODE.sub("``", line)


def doc_files(root: Path) -> list[Path]:
    files = [root / name for name in ("README.md", "ROADMAP.md", "Changelog.md", "CONTRIBUTING.md")]
    files += sorted((root / "docs").glob("*.md"))
    return [f for f in files if f.is_file()]


def find_broken_links(root: Path) -> list[str]:
    problems: list[str] = []
    cache: dict[Path, set[str]] = {}

    def anchors_of(path: Path) -> set[str]:
        if path not in cache:
            cache[path] = anchors(path.read_text("utf-8")) if path.suffix == ".md" else set()
        return cache[path]

    for doc in doc_files(root):
        text = doc.read_text("utf-8")
        defs = {m.group(1).lower(): m.group(2) for line in text.splitlines() if (m := REF_DEF.match(line))}
        for number, line in prose_lines(text):
            targets = [m.group(1) for m in LINK.finditer(line)]
            for m in REF_USE.finditer(line):
                key = (m.group(1) or "").lower()
                if key in defs:
                    targets.append(defs[key])
            for target in targets:
                if target.startswith(WEB) or target.startswith("../../"):
                    continue  # web links; "../../issues" style links are GitHub site paths, not files
                where = f"{doc.relative_to(root)}:{number}"
                path_part, _, fragment = target.partition("#")
                resolved = doc if not path_part else (doc.parent / path_part).resolve()
                if not resolved.exists():
                    problems.append(f"{where}: no such file: {target}")
                elif fragment and resolved.is_file() and resolved.suffix == ".md":
                    if fragment.lower() not in anchors_of(resolved):
                        problems.append(f"{where}: no heading for #{fragment} in {resolved.name}")
    return problems


def find_missing_named_paths(root: Path) -> list[str]:
    """Backticked repo paths that do not exist. ``Changelog.md`` is history (it names files that were renamed or
    removed since) and a line that says "not created yet" is allowed to name a planned file."""
    problems = []
    for doc in doc_files(root):
        if doc.name == "Changelog.md":
            continue
        for number, line in enumerate(doc.read_text("utf-8").splitlines(), 1):
            if "not created yet" in line:
                continue
            for m in PATH_IN_CODE.finditer(line):
                name = m.group(1)
                if any(ch in name for ch in "*<{") or name.endswith("/"):
                    continue
                if not (root / name).exists():
                    problems.append(f"{doc.relative_to(root)}:{number}: `{name}` does not exist")
    return problems


class RepoTests(unittest.TestCase):
    def test_no_broken_links_in_the_docs(self):
        self.assertEqual(find_broken_links(ROOT), [])

    def test_files_named_in_backticks_exist(self):
        self.assertEqual(find_missing_named_paths(ROOT), [])


class CheckerTests(unittest.TestCase):
    """The checker itself must be able to fail."""

    def make(self, files: dict[str, str]) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, "utf-8")
        return root

    def test_broken_and_good_relative_links(self):
        root = self.make({"README.md": "[ok](docs/A.md) [bad](docs/Z.md)\n", "docs/A.md": "# A\n"})
        problems = find_broken_links(root)
        self.assertEqual(len(problems), 1)
        self.assertIn("docs/Z.md", problems[0])

    def test_fragments(self):
        root = self.make(
            {
                "README.md": "[ok](docs/A.md#second-part) [bad](docs/A.md#nope) [self](#top) [selfbad](#zzz)\n# Top\n",
                "docs/A.md": "# A\n## Second part\n",
            }
        )
        problems = find_broken_links(root)
        self.assertEqual(len(problems), 2)
        self.assertTrue(any("#nope" in p for p in problems))
        self.assertTrue(any("#zzz" in p for p in problems))

    def test_emoji_heading_gives_a_leading_hyphen_like_github(self):
        self.assertEqual(github_slug("🚀 Install"), "-install")
        root = self.make({"README.md": "[a](#-install) [b](#install)\n## 🚀 Install\n"})
        problems = find_broken_links(root)
        self.assertEqual(len(problems), 1)
        self.assertIn("#install", problems[0])

    def test_duplicate_headings_get_numbers_and_punctuation_is_dropped(self):
        self.assertEqual(anchors("# A\n# A\n# A\n"), {"a", "a-1", "a-2"})
        self.assertEqual(github_slug("What's new? (v0.1)"), "whats-new-v01")
        self.assertEqual(github_slug("The `serve` [command](x.md)"), "the-serve-command")

    def test_code_fences_and_inline_code_are_skipped(self):
        root = self.make({"README.md": "```\n[x](nope.md)\n```\ntext `[y](nope2.md)` end\n"})
        self.assertEqual(find_broken_links(root), [])

    def test_reference_style_links(self):
        root = self.make({"README.md": "[a][one] [b][two]\n\n[one]: docs/A.md\n[two]: docs/Z.md\n", "docs/A.md": "x\n"})
        problems = find_broken_links(root)
        self.assertEqual(len(problems), 1)
        self.assertIn("docs/Z.md", problems[0])

    def test_web_links_are_not_fetched(self):
        root = self.make({"README.md": "[w](https://example.invalid/x) [m](mailto:a@b.c)\n"})
        self.assertEqual(find_broken_links(root), [])

    def test_named_paths_skip_history_and_planned_files(self):
        root = self.make(
            {
                "Changelog.md": "old `tests/test_gone.py`\n",
                "ROADMAP.md": "plan `docs/LATER.md` (not created yet)\n",
            }
        )
        self.assertEqual(find_missing_named_paths(root), [])

    def test_named_paths(self):
        root = self.make({"ROADMAP.md": "see `docs/A.md` and `docs/GONE.md` and `docs/*.md`\n", "docs/A.md": "x\n"})
        problems = find_missing_named_paths(root)
        self.assertEqual(len(problems), 1)
        self.assertIn("docs/GONE.md", problems[0])


if __name__ == "__main__":
    unittest.main()
