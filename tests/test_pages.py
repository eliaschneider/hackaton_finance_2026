"""The static GitHub Pages copy (app/pages.py): read-only, pinned runtime, every mounted file shipped."""

import json
import re

from app import pages


def test_site_is_read_only_and_complete(tmp_path):
    files = pages.build(tmp_path / "site", live_url="https://example.archil.app")
    html = (tmp_path / "site" / "index.html").read_text()
    cfg = json.loads(re.search(r"\.\.\.(\{.*\}), files", html).group(1))
    assert cfg["env"] == {"READ_ONLY": "1"} and cfg["entrypoint"] == pages.ENTRY
    assert f"@stlite/browser@{pages.STLITE}/" in html and "https://example.archil.app" in html
    mounted = json.loads(re.search(r"const files = Object\.fromEntries\((\[.*?\])\.map", html).group(1))
    assert mounted == files and pages.ENTRY in files and "policy.yaml" in files
    assert any(f.startswith("out/replay/") and f.endswith(".parquet") for f in files)
    assert all((tmp_path / "site" / f).is_file() for f in files)
    assert not any(f.startswith("tests/") or "/tests/" in f or f.endswith(".env") for f in files)
    assert (tmp_path / "site" / ".nojekyll").exists()


def test_names_with_spaces_are_kept():
    # docs/ holds files with spaces in their names; the first Pages deploy broke on one
    files = pages.tracked_files()
    assert all((pages.REPO / f).is_file() for f in files)
