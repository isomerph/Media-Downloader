"""Seeded junk-input tests: parsers must return a value (or a clean failure) and never raise."""

import json
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

import core.utils as u  # noqa: E402
from core.base import validate_settings  # noqa: E402
from core.downloads.queue_manager import import_job_file  # noqa: E402

NASTY_NUMBERS = [
    None,
    True,
    0,
    -1,
    1,
    10**30,
    -(10**30),
    1e308,
    -1e308,
    float("nan"),
    float("inf"),
    -float("inf"),
    "",
    "nan",
    "inf",
    "abc",
    "1e999",
    "²",
    "٣",
    "9" * 400,
    "-0",
    " 12 ",
    "1,5",
    [],
    {},
    [1],
    {"a": 1},
]
NASTY_TEXT = [
    "",
    " ",
    "\x00",
    "‮",
    "a" * 100000,
    "http://",
    "http://[",
    "http://a b",
    "https://x/%",
    "ftp://h/" + "a" * 5000,
    "[1-99999999999999999999]",
    "http://x/[a-z][a-z][a-z][a-z][a-z]",
    "http://x/[0-9999999999]/[0-99999]",
    "http://x/[" + "0" * 400 + "-" + "9" * 400 + "]",
    "\ud800",
    "<b>x</b>",
    "1:2:3:4:5",
    "::",
    "-1:-1",
    "inf:inf",
    "nan",
]


def _no_raise(testcase, func, *args):
    try:
        return func(*args)
    except Exception as exc:  # noqa: BLE001
        testcase.fail(f"{func.__name__}{args!r:.80} raised {type(exc).__name__}: {exc}")


class NumberFormatterTests(unittest.TestCase):
    def test_formatters_never_raise_on_junk(self):
        for func in (u.format_duration, u.format_eta, u.format_count, u.format_count_localized, u.format_size):
            for value in NASTY_NUMBERS:
                result = _no_raise(self, func, value)
                self.assertIsInstance(result, str, f"{func.__name__}({value!r})")

    def test_random_floats(self):
        rng = random.Random(1234)
        for _ in range(500):
            value = rng.choice(
                [rng.uniform(-1e12, 1e12), rng.randint(-(10**18), 10**18), rng.random() * 10 ** rng.randint(0, 300)]
            )
            for func in (u.format_duration, u.format_eta, u.format_count, u.format_size):
                _no_raise(self, func, value)


class TextParserTests(unittest.TestCase):
    def test_text_parsers_never_raise(self):
        for func in (
            u.parse_speed,
            u.parse_clip_time,
            u.validate_url,
            u.normalize_url,
            u.extract_urls_from_text,
            u.sanitize_filename,
            u.parse_version,
            u.normalize_sha256,
        ):
            for text in NASTY_TEXT:
                _no_raise(self, func, text)

    def test_url_patterns_stay_bounded(self):
        for text in NASTY_TEXT:
            result = _no_raise(self, u.expand_url_pattern, text)
            self.assertLessEqual(len(result), 2000, text[:60])

    def test_parsed_numbers_are_finite(self):
        for text in NASTY_TEXT + ["5 MB/s", "1e999 MB/s", "99999999999999999999999 KB"]:
            speed = u.parse_speed(text)
            self.assertTrue(speed is None or (isinstance(speed, int) and speed >= 0), (text[:40], speed))
            clip = u.parse_clip_time(text)
            self.assertTrue(clip is None or math.isfinite(clip), (text[:40], clip))

    def test_content_category_tolerates_odd_metadata(self):
        for value in NASTY_NUMBERS + NASTY_TEXT:
            _no_raise(
                self,
                u.detect_content_category,
                {"title": value, "uploader": value, "channel": value, "description": value},
            )
        _no_raise(self, u.detect_content_category, None)
        _no_raise(self, u.detect_content_category, {})


class SettingsAndJobFileTests(unittest.TestCase):
    def test_validate_settings_survives_junk_values(self):
        base = validate_settings({})
        for key in list(base):
            for value in NASTY_NUMBERS[:12] + ["\x00", "x" * 1000]:
                result = _no_raise(self, validate_settings, {key: value})
                self.assertIsInstance(result, dict)

    def test_import_job_file_rejects_bad_files_cleanly(self):
        samples = {
            "binary.json": b"\xff\xfe\x00\x00garbage",
            "deep.json": b"[" * 100000 + b"]" * 100000,
            "empty.json": b"",
            "list.json": b"[1, 2, 3]",
            "null.json": b"null",
            "huge_number.json": b'{"schema": ' + b"9" * 5000 + b"}",
            "wrong_types.json": json.dumps({"schema": "x", "jobs": "nope", "url": 5, "options": []}).encode(),
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in samples.items():
                path = Path(tmp) / name
                path.write_bytes(data)
                result = _no_raise(self, import_job_file, str(path))
                self.assertEqual(len(result), 3, name)
                self.assertIsInstance(result[0], bool, name)
            missing = _no_raise(self, import_job_file, str(Path(tmp) / "missing.json"))
            self.assertFalse(missing[0])


if __name__ == "__main__":
    unittest.main()
