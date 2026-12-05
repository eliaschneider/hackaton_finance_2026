"""Shared test setup: tests never reach the real MongoDB Atlas cluster.

An empty MONGODB_URI (not unset) stops code that reads .env from refilling it, so the audit log,
the observation store and the index fall back to local files and fakes."""

import pytest


@pytest.fixture(autouse=True)
def no_real_mongodb(monkeypatch):
    monkeypatch.setenv("MONGODB_URI", "")


@pytest.fixture(autouse=True)
def own_approval_dir(tmp_path, monkeypatch):
    # Approval decisions and the audit log go to a per-test folder, never out/approvals/.
    monkeypatch.setenv("APPROVAL_DIR", str(tmp_path / "approvals"))


@pytest.fixture(autouse=True)
def mongodb_not_marked_down():
    # approval.audit remembers a failed MongoDB call for 60 s; never let that leak between tests.
    from approval import audit

    audit._down_until[0] = 0.0
    yield
    audit._down_until[0] = 0.0
