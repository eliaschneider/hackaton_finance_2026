"""scripts/demo_check.py against the committed replay data, plus the failure cases."""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("demo_check", ROOT / "scripts" / "demo_check.py")
dc = importlib.util.module_from_spec(_spec)
sys.modules["demo_check"] = dc
_spec.loader.exec_module(dc)


def test_files_pass_on_committed_data():
    ok, msg = dc.check_files()
    assert ok, msg


def test_files_fail_on_empty_replay_dir(tmp_path):
    ok, msg = dc.check_files(replay_dir=tmp_path)
    assert not ok
    assert "forecasts.parquet" in msg and "settlements.parquet" in msg


def test_missing_index_is_a_warning_with_the_command(tmp_path):
    status, msg = dc.check_index(tmp_path)
    assert status == "WARN"
    assert "python -m events.index --local --start 2026-01-22 --end 2026-01-30" in msg


def test_numbers_pass_on_committed_docs():
    ok, msg = dc.check_numbers()
    assert ok, msg


def test_numbers_fail_when_about_has_a_different_total(tmp_path):
    about = tmp_path / "about.md"
    about.write_text(dc.DOCS["about"].read_text().replace("$4,262", "$9,999"))
    ok, msg = dc.check_numbers(about=about)
    assert not ok
    assert "about.md" in msg and "$4,262" in msg
    assert "README.md" not in msg and "walkthrough.md" not in msg


def test_numbers_fail_when_filled_count_is_not_beside_the_total(tmp_path):
    about = tmp_path / "about.md"
    about.write_text(dc.DOCS["about"].read_text().replace("twelve", "eleven"))
    ok, msg = dc.check_numbers(about=about)
    assert not ok and "twelve" in msg


def test_tiers_pass_and_fail():
    assert dc.check_tiers()[0]
    ok, msg = dc.check_tiers(story={"2026-01-20": 3})
    assert not ok and "2026-01-20" in msg


def test_no_network_guard_blocks_outside_and_allows_loopback():
    import socket
    attempts: list[str] = []
    with dc.network_blocked(attempts):
        s = socket.socket()
        with pytest.raises(dc.BlockedConnection):
            s.connect(("93.184.216.34", 80))
        s.close()
    assert attempts == ["('93.184.216.34', 80)"]
    assert dc._is_loopback(("127.0.0.1", 8501)) and not dc._is_loopback(("8.8.8.8", 53))


def test_offline_render_passes_on_committed_data():
    ok, msg = dc.check_offline()
    assert ok, msg


def test_offline_render_fails_on_empty_replay_dir(tmp_path):
    ok, _ = dc.check_offline(replay_dir=tmp_path, days=(dc.DEMO_DAYS[0],))
    assert not ok
