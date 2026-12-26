"""docs/openapi.json is made from the route table in docs/API.md and covers every route the service answers (A3)."""

import json
import sys
import unittest
from pathlib import Path

import _testkit  # noqa: F401
from test_api_docs import HANDLED

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import make_openapi  # noqa: E402


class OpenApiTests(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads(make_openapi.OUT.read_text(encoding="utf-8"))

    def test_the_file_is_up_to_date(self):
        self.assertEqual(
            make_openapi.OUT.read_text(encoding="utf-8"),
            make_openapi.render(),
            "run: python tools/make_openapi.py",
        )

    def test_every_route_the_service_answers_is_in_the_file(self):
        listed = {(m.upper(), p) for p, ops in self.doc["paths"].items() for m in ops}
        # DELETE /v1/pair (no id) is an internal alias the service also answers; the file lists the one with an id.
        self.assertEqual(sorted(HANDLED - listed - {("DELETE", "/v1/pair")}), [])
        self.assertEqual(sorted(listed - HANDLED), [])

    def test_path_parameters_are_declared_and_only_health_is_open(self):
        for path, ops in self.doc["paths"].items():
            declared = {"id", "action"} & set(__import__("re").findall(r"\{(\w+)\}", path))
            for method, op in ops.items():
                names = {p["name"] for p in op.get("parameters", []) if p["in"] == "path"}
                self.assertEqual(names, declared, f"{method} {path}")
                self.assertEqual(op.get("security") == [], path == "/v1/health", f"{method} {path}")

    def test_the_basics_are_in_place(self):
        self.assertEqual(self.doc["openapi"], "3.0.3")
        self.assertEqual(self.doc["servers"][0]["url"], "http://127.0.0.1:8765")
        self.assertEqual(self.doc["components"]["securitySchemes"]["bearerAuth"]["scheme"], "bearer")
        history = self.doc["paths"]["/v1/history"]["get"]["parameters"]
        self.assertEqual({p["name"] for p in history}, {"q", "limit"})

    def test_a_missing_row_would_be_noticed(self):
        text = make_openapi.API_MD.read_text(encoding="utf-8").replace("| `GET /v1/stats` |", "| `GET /v1/other` |")
        self.assertNotIn("/v1/stats", make_openapi.build(text)["paths"])


if __name__ == "__main__":
    unittest.main()
