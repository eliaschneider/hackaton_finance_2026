"""Person B: Archil hosting helper. No network: the bundle and the password guard."""

import tarfile

import pytest

from archil_runner import host_dashboard as h


def test_bundle_has_what_the_dashboard_reads(tmp_path):
    names = set(tarfile.open(h.bundle(tmp_path / "site.tgz")).getnames())
    for need in ("app/dashboard.py", "app/data.py", "policy.yaml", "replay/run.py", "governor/checks.py",
                 "events/institutions.json", "events/seed_fern.json", "out/replay/decisions.parquet",
                 "docs/walkthrough.md", "docs/about.md"):
        assert need in names, need
    assert not any(n.startswith(".env") or "/.env" in n for n in names)


def test_deploy_refuses_without_a_password(monkeypatch):
    monkeypatch.delenv("APPROVE_PASSWORD", raising=False)
    monkeypatch.setattr(h, "_load_env", lambda: None)  # ignore a password in the local .env
    with pytest.raises(SystemExit, match="APPROVE_PASSWORD"):
        h.deploy(open_approvals=False)
