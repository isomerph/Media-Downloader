# Test for API documentation consistency

"""
Tests that the API documentation table in docs/API.md matches the actual
routes exposed by the integration module.
"""

import os
import re
import sys
import unittest
from pathlib import Path

# Project root
PROJECT_ROOT = Path(__file__).parent.parent

# Load API documentation
API_DOC_PATH = PROJECT_ROOT / "docs" / "API.md"

def parse_api_table():
    """Parse the API table from docs/API.md.
    Returns dict of route -> {method, description, auth_required}
    """
    if not API_DOC_PATH.is_file():
        return {}
    try:
        content = API_DOC_PATH.read_text(encoding="utf-8")
    except Exception:
        return {}
    # Find the API table section
    table_start = None
    for i, line in enumerate(content.splitlines()):
        if "| Route |" in line and "| Method |" in line:
            table_start = i + 2  # line after header
            break
    if table_start is None:
        return {}
    # Parse until a line that doesn't look like a table row
    routes = {}
    for line in content.splitlines()[table_start:]:
        if not line.strip().startswith("|"):
            break
        # Split markdown table row
        parts = [p.strip() for p in line.strip().strip("|").split("|") if p.strip()]
        if len(parts) < 3:
            continue
        route = parts[0]
        method = parts[1]
        desc = parts[2]
        # Parse auth requirement from description if present
        auth_required = "yes" in desc.lower() or "token" in desc.lower() or "bearer" in desc.lower()
        routes[route] = {
            "method": method,
            "description": desc,
            "auth_required": auth_required,
        }
    return routes

def discover_api_routes():
    """Discover actual API routes from core/system/integration.py.
    Returns dict of route -> {method, auth_required, file, line}
    """
    integration_path = PROJECT_ROOT / "src" / "core" / "system" / "integration.py"
    if not integration_path.is_file():
        return {}
    try:
        content = integration_path.read_text(encoding="utf-8")
    except Exception:
        return {}
    routes = {}
    # Look for Flask/FastAPI route decorators or method definitions
    # Simple regex to find @app.route() patterns
    route_pattern = re.compile(r"@app\.(get|post|put|patch|delete)\s*\(\s*['\"]([^'\"]+)['\"]\s*\)")
    for match in route_pattern.finditer(content):
        method = match.group(1).upper()
        route = match.group(2)
        # Find the next non-empty line for description
        lines = content.splitlines()
        line_no = match.end()
        while line_no < len(lines) and (not lines[line_no].strip() or lines[line_no].strip().startswith("#")):
            line_no += 1
        description = """
        if line_no < len(lines):
            desc_line = lines[line_no].strip()
            # Extract comment if line is a comment
            if desc_line.startswith("#"):
                description = desc_line[1:].strip()
        routes[route] = {
            "method": method,
            "file": str(integration_path),
            "line": line_no + 1,
            "description": description,
        }
    return routes

class TestAPIDocsConsistency(unittest.TestCase):
    def test_api_documentation_matches_implementation(self):
        """Verify that docs/API.md accurately reflects the actual API routes."""
        doc_routes = parse_api_table()
        impl_routes = discover_api_routes()
        errors = []
        # Check for routes in docs that don't exist in code
        for route, info in doc_routes.items():
            if route not in impl_routes:
                errors.append({
                    "type": "missing_route",
                    "route": route,
                    "doc_method": info["method"],
                    "doc_desc": info["description"],
                    "message": f"Route '{route}' documented but not implemented"
                })
        # Check for routes in code that aren't documented
        for route, info in impl_routes.items():
            if route not in doc_routes:
                errors.append({
                    "type": "undocumented_route",
                    "route": route,
                    "impl_method": info["method"],
                    "impl_file": info["file"],
                    "impl_line": info["line"],
                    "message": f"Route '{route}' implemented but not documented"
                })
        # Check method consistency where both exist
        for route in set(doc_routes.keys()) & set(impl_routes.keys()):
            doc_info = doc_routes[route]
            impl_info = impl_routes[route]
            if doc_info["method"].upper() != impl_info["method"].upper():
                errors.append({
                    "type": "method_mismatch",
                    "route": route,
                    "doc_method": doc_info["method"],
                    "impl_method": impl_info["method"],
                    "message": f"Method mismatch for '{route}'"
                })
        if errors:
            # Print detailed report
            for err in errors:
                print(f"{err['type']}: {err['route']} - {err['message']}")
                if "impl_file" in err:
                    print(f"  Found: {err['impl_file']}:{err['impl_line']} ({err['impl_method']})")
                if "doc_method" in err:
                    print(f"  Doc: {err['doc_method']} ({err['doc_desc']})")
            self.fail(f"API documentation inconsistencies found: {len(errors)} issues")

if __name__ == "__main__":
    unittest.main()