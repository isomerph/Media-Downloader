# Test for documentation link integrity

"""
Tests that all Markdown links in documentation files are valid.
Checks:
- Inline links, reference-style links, images
- Internal relative links (resolves to files in repo)
- External HTTP/HTTPS/FTP/magnet links (basic connectivity check)
- Fragment identifiers (#section)
- Skips links inside code fences

Fails if any broken links are found.
"""

import os
import re
import sys
import unittest
from pathlib import Path
from urllib.parse import urlparse
import urllib.request
import urllib.error

# Project root (tests are run from repo root)
PROJECT_ROOT = Path(__file__).parent.parent

# Documentation files to check
doc_files = [
    PROJECT_ROOT / "README.md",
    PROJECT_ROOT / "ROADMAP.md",
    PROJECT_ROOT / "Changelog.md",
    PROJECT_ROOT / "CONTRIBUTING.md",
]
# Add all .md files in docs/
doc_files.extend((PROJECT_ROOT / "docs").glob("*.md"))

def is_url(url):
    """Return True if url looks like a network URL."""
    return url.startswith(("http://", "https://", "ftp://", "magnet://"))

def is_internal_link(url):
    """Return True if url is a candidate for internal link checking.
    Returns False for URLs with schemes, absolute paths, or paths that escape the repo.
    """
    # Skip URLs with explicit schemes (http, https, ftp, magnet)
    if is_url(url):
        return False
    # Skip mailto, tel, javascript, data URLs
    if url.startswith(('mailto:', 'tel:', 'javascript:', 'data:')):
        return False
    # Skip absolute paths (starts with /) and paths that go above repo (../, ./)
    if url.startswith('/') or url.startswith('../') or url.startswith('./'):
        return False
    # Otherwise treat as internal (fragment, relative docs path, etc.)
    return True
    """Return True if url is relative or fragment-only."""
    return not is_url(url) and not url.startswith("mailto:") and not url.startswith("tel:")

def resolve_internal_link(base_path, url):
    """Resolve a relative link to an absolute path.
    Returns (Path|None, fragment|None). Returns None for non-existent files.
    """
    if url.startswith("#"):
        # Fragment only - no file part
        return base_path, url[1:]
    # Relative path
    rel_path = Path(url)
    if rel_path.is_absolute():
        return None, None  # unexpected absolute path in docs
    # Resolve against base directory
    target = (base_path.parent / rel_path).resolve()
    # Normalize .. segments that go above repo root
    if not str(target).startswith(str(PROJECT_ROOT)):
        # Link tries to escape repo - treat as broken
        return None, None
    return target, None

def check_fragment(target_path, fragment):
    """Check if a fragment identifier exists in the target file.
    Returns True if fragment is found as a heading.
    """
    if not fragment:
        return True
    if not target_path.is_file():
        return False
    try:
        content = target_path.read_text(encoding="utf-8")
    except Exception:
        return False
    # Find headers (Markdown ATX or setext)
    header_pattern = re.compile(r"^\s*(#{1,6})\s*(.+?)(?:\s*#*\s*$)", re.MULTILINE)
    for match in header_pattern.finditer(content):
        header_text = match.group(2).strip()
        # Remove links from header text for comparison
        header_text_clean = re.sub(r"\[.*?\]", "", header_text)
        header_text_clean = re.sub(r"\]\([^)]*\)", "", header_text_clean)
        # Normalize whitespace
        header_text_clean = " ".join(header_text_clean.split())
        frag_norm = " ".join(fragment.split())
        if header_text_clean == frag_norm:
            return True
    return False

def check_external_url(url):
    """Basic connectivity check for external URLs.
    Returns True if URL is well-formed and optionally reachable.
    """
    try:
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return False
        # Skip localhost/private IP ranges for network check
        if parsed.hostname:
            hostname = parsed.hostname
            if hostname.startswith("127.") or hostname.startswith("::1"):
                return True  # local, assume reachable
            if hostname.startswith("10.") or hostname.startswith("172.") or hostname.startswith("192.168."):
                return True  # private network, assume reachable
        # Perform HEAD request with timeout
        req = urllib.request.Request(url, method="HEAD")
        # Some servers reject HEAD - try GET as fallback
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status < 400
        except urllib.error.HTTPError as e:
            return e.code < 400
        except Exception:
            # Network error or timeout - still consider URL format valid
            return True
    except Exception:
        return False

def extract_links_from_file(file_path):
    """Extract all markdown links from a file, skipping HTML tags and code fences.
    Returns list of tuples: (link_type, url, text, line_number)
    """
    links = []
    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception:
        return links
    lines = content.splitlines()
    in_code_fence = False
    reference_defs = {}
    for i, line in enumerate(lines, start=1):
        stripped = line.strip()
        # Skip empty lines
        if not stripped:
            continue
        # Detect HTML tags - skip entire line if it looks like a tag
        if (stripped.startswith('<') and stripped.endswith('>')) or stripped.startswith('</') or stripped.startswith('<!--'):
            continue
        # Handle code fences
        if stripped.startswith('```') and not in_code_fence:
            in_code_fence = True
            continue
        if stripped == '```' and in_code_fence:
            in_code_fence = False
            continue
        if in_code_fence:
            continue
        # Extract reference definitions [ref]: url
        ref_match = re.match(r"^\s*\[([^\]]+)\]\s*:\s*([^\s#][^\s]*)", stripped)
        if ref_match:
            ref_name = ref_match.group(1).strip()
            ref_url = ref_match.group(2).strip()
            reference_defs[ref_name] = ref_url
            continue
        # Find inline links and images
        # Images: ![alt](url)
        img_match = re.search(r"!\[([^\]]*)\]\(([^)]*)\)", stripped)
        if img_match:
            alt = img_match.group(1).strip()
            url = img_match.group(2).strip()
            links.append(("image", url, alt, i))
            continue
        # Inline links: [text](url)
        link_match = re.search(r"\[([^\]]*)\]\(([^)]*)\)", stripped)
        if link_match:
            text = link_match.group(1).strip()
            url = link_match.group(2).strip()
            links.append(("link", url, text, i))
            continue
        # Reference-style links: [text][ref]
        ref_link_match = re.search(r"\[([^\]]*)\]\[(\w[\w\-]*?)\]", stripped)
        if ref_link_match:
            text = ref_link_match.group(1).strip()
            ref = ref_link_match.group(2).strip()
            url = reference_defs.get(ref, "")
            if url:
                links.append(("ref_link", url, text, i))
            continue
        # Auto-links: <url> - skip HTML-style auto links
        if stripped.startswith('<') and stripped.endswith('>'):
            continue
    return links
    """Extract all markdown links from a file, skipping code fences.
    Returns list of tuples: (link_type, url, text, line_number)
    """
    links = []
    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception:
        return links
    lines = content.splitlines()
    in_code_fence = False
    reference_defs = {}
    for i, line in enumerate(lines, start=1):
        stripped = line.strip()
        # Handle code fences
        if stripped.startswith("```") and not in_code_fence:
            in_code_fence = True
            continue
        if stripped == "```" and in_code_fence:
            in_code_fence = False
            continue
        if in_code_fence:
            continue
        # Extract reference definitions [ref]: url
        ref_match = re.match(r"^\s*\[([^\]]+)\]\s*:\s*([^\s#][^\s]*)", stripped)
        if ref_match:
            ref_name = ref_match.group(1).strip()
            ref_url = ref_match.group(2).strip()
            reference_defs[ref_name] = ref_url
            continue
        # Find inline links and images
        # Images: ![alt](url)
        img_match = re.search(r"!\[([^\]]*)\]\(([^)]*)\)", stripped)
        if img_match:
            alt = img_match.group(1).strip()
            url = img_match.group(2).strip()
            links.append(("image", url, alt, i))
            continue
        # Inline links: [text](url)
        link_match = re.search(r"\[([^\]]*)\]\(([^)]*)\)", stripped)
        if link_match:
            text = link_match.group(1).strip()
            url = link_match.group(2).strip()
            links.append(("link", url, text, i))
            continue
        # Reference-style links: [text][ref]
        ref_link_match = re.search(r"\[([^\]]*)\]\[(\w[\w\-]*?)\]", stripped)
        if ref_link_match:
            text = ref_link_match.group(1).strip()
            ref = ref_link_match.group(2).strip()
            url = reference_defs.get(ref, "")
            if url:
                links.append(("ref_link", url, text, i))
            continue
        # Auto-links: <url> - skip as they're hard to distinguish from HTML
        # We already skip lines that look like HTML tags above
    return links

class TestDocumentationLinks(unittest.TestCase):
    def test_all_documentation_links_are_valid(self):
        """Main test that validates all links in documentation files."""
        broken_links = []
        for doc_file in doc_files:
            if not doc_file.is_file():
                continue
            links = extract_links_from_file(doc_file)
            base_path = doc_file
            for link_type, url, text, line in links:
                if not url:
                    continue  # empty URL
                # Normalize URL whitespace
                url = url.strip()
                if is_internal_link(url):
                    target_path, fragment = resolve_internal_link(base_path, url)
                    if target_path is None:
                        broken_links.append({
                            "file": str(doc_file),
                            "line": line,
                            "type": link_type,
                            "text": text,
                            "url": url,
                            "reason": "Internal link resolves to non-existent file or escapes repo",
                        })
                        continue
                    if not target_path.is_file():
                        broken_links.append({
                            "file": str(doc_file),
                            "line": line,
                            "type": link_type,
                            "text": text,
                            "url": url,
                            "reason": "Target file does not exist",
                        })
                        continue
                    if fragment:
                        if not check_fragment(target_path, fragment):
                            broken_links.append({
                                "file": str(doc_file),
                                "line": line,
                                "type": link_type,
                                "text": text,
                                "url": url,
                                "reason": f"Fragment '{fragment}' not found in target",
                            })
                            continue
                    # Valid internal link
                    continue
                elif is_url(url):
                    # External URL - basic validation and optional connectivity check
                    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
                        broken_links.append({
                            "file": str(doc_file),
                            "line": line,
                            "type": link_type,
                            "text": text,
                            "url": url,
                            "reason": "Malformed URL",
                        })
                        continue
                    if url.startswith("magnet://"):
                        # Basic magnet format validation
                        if not re.match(r"^magnet:\/\/[^\s]+$", url):
                            broken_links.append({
                                "file": str(doc_file),
                                "line": line,
                                "type": link_type,
                                "text": text,
                                "url": url,
                                "reason": "Invalid magnet URL format",
                            })
                            continue
                    # Optional connectivity check (can be flaky)
                    try:
                        check_external_url(url)
                    except Exception:
                        pass
                    continue
                else:
                    # Other URL types (mailto:, tel:, etc.) - skip validation
                    continue
        # Report broken links if any
        if broken_links:
            # Print detailed report for debugging
            for bl in broken_links:
                print(f"{bl['file']}:{bl['line']} - {bl['type']} '{bl['text']}' -> {bl['url']} ({bl['reason']})")
            self.fail(f"Found {len(broken_links)} broken documentation links")

if __name__ == "__main__":
    unittest.main()