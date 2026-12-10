"""History store: aggregation, retention, migration and every failure path.

The failure tests matter more than the happy ones here. A diagnostic tool that
crashes because its optional history file is corrupt has failed at the one job
it exists to do, so each way the database can go wrong gets its own test.
"""

from __future__ import annotations

import os
import sqlite3
import stat
import sys
import time
from datetime import datetime, timezone

import pytest

from whyslowpc.core.evidence import Finding
from whyslowpc.store import (
    MINUTE,
    RETENTION_DAYS,
    SCHEMA_VERSION,
    HistoryStore,
    data_path,
)

DAY = 86400
BASE = 1_767_225_600  # 2026-01-01T00:00:00Z, a whole minute


def _stamp(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()


def _snapshot(epoch: float, **metrics: float | None) -> dict:
    sample = {"t": _stamp(epoch)}
    sample.update({k: v for k, v in metrics.items() if v is not None})
    return {"samples": [sample], "errors": []}


def _finding(cause: str = "memory_pressure", severity: str = "critical") -> Finding:
    return Finding(cause, severity, "evidence text", "a fix")


# --- aggregation -------------------------------------------------------------

def test_many_samples_in_one_minute_become_one_averaged_row(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        for offset in (0, 10, 20, 30, 40, 50):
            store.record(_snapshot(BASE + offset, cpu_pct=offset, ram_pct=50.0))
        store.flush(now=BASE)
        rows = store.minutes(days=RETENTION_DAYS, now=BASE)

    assert len(rows) == 1, "six samples in one minute must not become six rows"
    assert rows[0].samples == 6
    assert rows[0].cpu_pct == pytest.approx(25.0)   # mean of 0,10,20,30,40,50
    assert rows[0].ram_pct == pytest.approx(50.0)


def test_samples_land_in_their_own_minute_not_the_clock_now(tmp_path):
    """A 30-second scan can straddle a boundary; both minutes must be real."""
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        store.record(_snapshot(BASE + 50, cpu_pct=10.0))
        store.record(_snapshot(BASE + 70, cpu_pct=90.0))
        store.flush(now=BASE)
        rows = store.minutes(days=RETENTION_DAYS, now=BASE)

    assert [row.minute_utc for row in rows] == [BASE, BASE + MINUTE]
    assert rows[0].cpu_pct == pytest.approx(10.0)
    assert rows[1].cpu_pct == pytest.approx(90.0)


def test_a_metric_that_was_never_measured_stays_null_and_never_becomes_zero(tmp_path):
    """The whole product rests on this: absent data is not a healthy reading."""
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        store.record(_snapshot(BASE, cpu_pct=40.0))          # no disk figure at all
        store.flush(now=BASE)
        row = store.minutes(days=RETENTION_DAYS, now=BASE)[0]

    assert row.cpu_pct == pytest.approx(40.0)
    assert row.disk_busy_pct is None, "a missing metric must not average in as 0.0"
    assert row.temp_c is None


def test_a_metric_missing_from_only_some_samples_averages_the_ones_it_has(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        store.record(_snapshot(BASE + 0, cpu_pct=10.0, temp_c=60.0))
        store.record(_snapshot(BASE + 20, cpu_pct=20.0))              # no temperature
        store.flush(now=BASE)
        row = store.minutes(days=RETENTION_DAYS, now=BASE)[0]

    assert row.cpu_pct == pytest.approx(15.0)
    assert row.temp_c == pytest.approx(60.0), "one reading averages to itself, not to 30.0"


def test_a_genuine_zero_is_kept(tmp_path):
    """0% CPU is a measurement. Only absence is absence."""
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        store.record(_snapshot(BASE, cpu_pct=0.0))
        store.flush(now=BASE)
        row = store.minutes(days=RETENTION_DAYS, now=BASE)[0]

    assert row.cpu_pct == 0.0
    assert row.cpu_pct is not None


def test_two_runs_in_the_same_minute_merge_instead_of_overwriting(tmp_path):
    path = tmp_path / "h.sqlite3"
    with HistoryStore(path, clock=lambda: BASE) as first:
        first.record(_snapshot(BASE, cpu_pct=20.0))
    with HistoryStore(path, clock=lambda: BASE) as second:
        second.record(_snapshot(BASE + 5, cpu_pct=40.0))
        second.flush(now=BASE)
        rows = second.minutes(days=RETENTION_DAYS, now=BASE)

    assert len(rows) == 1
    assert rows[0].samples == 2, "the second run must not replace the first"
    assert rows[0].cpu_pct == pytest.approx(30.0)


def test_findings_are_stored_as_cause_and_severity_with_no_evidence_text(tmp_path):
    """notes/ui.md forbids paths and process names in any log; the database is
    a log that lives for seven days. There is no column to leak through."""
    path = tmp_path / "h.sqlite3"
    leak = Finding("low_disk_space", "critical",
                   "/Users/alice/Volumes/Data is 96% full", "free some space")
    with HistoryStore(path, clock=lambda: BASE) as store:
        store.record(_snapshot(BASE, cpu_pct=10.0), [leak])
        store.flush(now=BASE)
        recorded = store.findings(days=RETENTION_DAYS, now=BASE)

    assert recorded[BASE][0].cause == "low_disk_space"
    assert recorded[BASE][0].severity == "critical"

    raw = path.read_bytes()
    for secret in (b"alice", b"/Users", b"Volumes", b"96%", b"free some space"):
        assert secret not in raw, f"{secret!r} reached the history database"


def test_recording_nothing_is_harmless(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        store.record({"samples": []})
        store.record({})
        store.record({"samples": [{"t": "not a timestamp"}]})
        store.flush(now=BASE)
        assert store.minutes(days=RETENTION_DAYS, now=BASE) == []


# --- episodes ----------------------------------------------------------------

def test_consecutive_minutes_of_one_cause_become_a_single_episode(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        for index in range(5):
            store.record(_snapshot(BASE + index * MINUTE, cpu_pct=95.0, ram_pct=90.0),
                         [_finding()])
        store.flush(now=BASE)
        episodes = store.episodes(days=RETENTION_DAYS, now=BASE)

    assert len(episodes) == 1, "five bad minutes are one slowdown, not five"
    assert episodes[0].cause == "memory_pressure"
    assert episodes[0].minutes == 5
    assert episodes[0].start_utc == BASE
    assert episodes[0].end_utc == BASE + 4 * MINUTE
    assert episodes[0].peak_ram_pct == pytest.approx(90.0)


def test_a_long_gap_starts_a_new_episode(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        store.record(_snapshot(BASE, cpu_pct=95.0), [_finding()])
        store.record(_snapshot(BASE + 60 * MINUTE, cpu_pct=95.0), [_finding()])
        store.flush(now=BASE)
        episodes = store.episodes(days=RETENTION_DAYS, now=BASE)

    assert len(episodes) == 2, "an hour apart is two slowdowns"


def test_a_one_minute_gap_does_not_split_an_episode(tmp_path):
    """A rule that misses one minute has not ended the slowdown, and splitting
    there would misreport when it started."""
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        store.record(_snapshot(BASE, cpu_pct=95.0), [_finding()])
        store.record(_snapshot(BASE + 2 * MINUTE, cpu_pct=95.0), [_finding()])
        store.flush(now=BASE)
        episodes = store.episodes(days=RETENTION_DAYS, now=BASE)

    assert len(episodes) == 1
    assert episodes[0].start_utc == BASE


def test_different_causes_are_different_episodes(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        store.record(_snapshot(BASE, cpu_pct=95.0),
                     [_finding("memory_pressure", "critical"),
                      _finding("disk_bottleneck", "warning")])
        store.flush(now=BASE)
        episodes = store.episodes(days=RETENTION_DAYS, now=BASE)

    assert {episode.cause for episode in episodes} == {"memory_pressure", "disk_bottleneck"}


# --- retention and size ------------------------------------------------------

def test_a_simulated_week_stays_far_inside_the_storage_budget(tmp_path):
    """The issue's acceptance test: a week of minute rows under 10 MB.

    Every minute carries a finding too, which is far worse than reality -- a
    computer with a detected problem every single minute for seven days.
    """
    path = tmp_path / "h.sqlite3"
    minutes = 7 * 24 * 60
    start = BASE
    now = BASE + 7 * DAY
    with HistoryStore(path, retention_days=RETENTION_DAYS, clock=lambda: start) as store:
        for index in range(minutes):
            moment = start + index * MINUTE
            # Six sampler readings per minute, the realistic rate.
            for tick in range(6):
                store.record(_snapshot(moment + tick * 10, cpu_pct=50.0, ram_pct=60.0,
                                       disk_busy_pct=20.0, swap_used_gb=1.0, temp_c=55.0))
            store.record(_snapshot(moment, cpu_pct=50.0), [_finding()])
            if index % 500 == 0:
                store.flush(now=moment)
        store.flush(now=now - 1)
        written = len(store.minutes(days=RETENTION_DAYS, now=now - 1))

    assert written == minutes, "a week of minutes must all be there before pruning"

    size = sum(p.stat().st_size for p in path.parent.glob(f"{path.name}*"))
    assert size < 10 * 1024 * 1024, f"a simulated week used {size / 1024 / 1024:.1f} MB"


def test_rows_past_the_retention_window_are_deleted(tmp_path):
    now = BASE + 30 * DAY
    with HistoryStore(tmp_path / "h.sqlite3", retention_days=RETENTION_DAYS, clock=lambda: BASE) as store:
        store.record(_snapshot(now - 20 * DAY, cpu_pct=10.0))   # far too old
        store.record(_snapshot(now - 2 * DAY, cpu_pct=20.0))    # inside the window
        store.flush(now=BASE)                                   # no prune yet
        assert len(store.minutes(days=99, now=now)) == 2

        store.prune(now=now, force=True)
        remaining = store.minutes(days=99, now=now)

    assert [round(row.cpu_pct) for row in remaining] == [20]


def test_pruning_removes_the_findings_of_deleted_minutes(tmp_path):
    now = BASE + 30 * DAY
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        store.record(_snapshot(now - 20 * DAY, cpu_pct=10.0), [_finding()])
        store.flush(now=BASE)
        store.prune(now=now, force=True)
        assert store.findings(days=99, now=now) == {}, "orphaned findings would grow forever"


def test_pruning_is_rate_limited_to_about_once_an_hour(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE) as store:
        store.record(_snapshot(BASE - 30 * DAY, cpu_pct=10.0))
        store.flush(now=BASE)
        # The open at BASE already pruned, so a prune a minute later is skipped.
        assert store.prune(now=BASE + 60) == 0
        assert len(store.minutes(days=99, now=BASE)) == 1
        assert store.prune(now=BASE + 2 * 3600) == 1


# --- schema versioning -------------------------------------------------------

def test_a_fresh_database_is_stamped_with_the_current_schema_version(tmp_path):
    path = tmp_path / "h.sqlite3"
    with HistoryStore(path, clock=lambda: BASE):
        pass
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_reopening_an_existing_database_keeps_its_data(tmp_path):
    path = tmp_path / "h.sqlite3"
    with HistoryStore(path, clock=lambda: BASE) as store:
        store.record(_snapshot(BASE, cpu_pct=33.0))
    with HistoryStore(path, clock=lambda: BASE) as store:
        rows = store.minutes(days=RETENTION_DAYS, now=BASE)
    assert [round(row.cpu_pct) for row in rows] == [33], "migration must not wipe a valid file"


def test_a_database_from_a_newer_whyslowpc_is_left_completely_alone(tmp_path, capsys):
    """Downgrading must not destroy data the newer release still needs."""
    path = tmp_path / "h.sqlite3"
    with HistoryStore(path, clock=lambda: BASE) as store:
        store.record(_snapshot(BASE, cpu_pct=33.0))
    with sqlite3.connect(path) as connection:
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 5}")
    before = path.read_bytes()

    store = HistoryStore(path, clock=lambda: BASE)
    try:
        assert not store.available
        assert "newer" in (store.unavailable_reason or "")
        assert "history is off" in capsys.readouterr().err
    finally:
        store.close()

    assert path.read_bytes() == before, "the newer database was modified"


# --- failure paths -----------------------------------------------------------

def test_a_corrupt_database_disables_history_without_raising(tmp_path, capsys):
    path = tmp_path / "h.sqlite3"
    path.write_bytes(b"this is not a database, it is a picture of a cat" * 100)

    store = HistoryStore(path, clock=lambda: BASE)
    try:
        assert not store.available
        # Every method must still be callable and must still return its type.
        store.record(_snapshot(BASE, cpu_pct=50.0), [_finding()])
        store.flush(now=BASE)
        assert store.minutes(days=RETENTION_DAYS, now=BASE) == []
        assert store.findings(days=RETENTION_DAYS, now=BASE) == {}
        assert store.episodes(days=RETENTION_DAYS, now=BASE) == []
        assert store.prune(now=BASE, force=True) == 0
    finally:
        store.close()

    assert "history is off for this run" in capsys.readouterr().err


def test_the_failure_line_is_printed_once_not_on_every_call(tmp_path, capsys):
    path = tmp_path / "h.sqlite3"
    path.write_bytes(b"corrupt" * 1000)
    store = HistoryStore(path, clock=lambda: BASE)
    try:
        capsys.readouterr()
        for _ in range(10):
            store.minutes(days=RETENTION_DAYS, now=BASE)
            store.flush(now=BASE)
    finally:
        store.close()
    assert capsys.readouterr().err == "", "a repeated warning is noise, not information"


@pytest.mark.skipif(sys.platform == "win32",
                    reason="POSIX permission bits do not deny the owner on Windows")
@pytest.mark.skipif(os.geteuid() == 0 if hasattr(os, "geteuid") else False,
                    reason="root ignores permission bits")
def test_an_unwritable_directory_disables_history_without_raising(tmp_path, capsys):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)      # read and traverse, no write
    try:
        store = HistoryStore(locked / "h.sqlite3", clock=lambda: BASE)
        try:
            assert not store.available
            store.record(_snapshot(BASE, cpu_pct=50.0))
            store.flush(now=BASE)
            assert store.minutes(days=RETENTION_DAYS, now=BASE) == []
        finally:
            store.close()
    finally:
        locked.chmod(stat.S_IRWXU)
    assert "history is off for this run" in capsys.readouterr().err


def test_a_database_that_breaks_after_opening_does_not_raise(tmp_path, capsys):
    """The table is dropped underneath a live connection: the next write fails
    where the open succeeded, which is the ordering a disk error produces."""
    path = tmp_path / "h.sqlite3"
    store = HistoryStore(path, clock=lambda: BASE)
    try:
        assert store.available
        with sqlite3.connect(path) as connection:
            connection.execute("DROP TABLE minute")
        store.record(_snapshot(BASE, cpu_pct=50.0))
        store.flush(now=BASE)                       # must not raise
        assert not store.available
        assert store.minutes(days=RETENTION_DAYS, now=BASE) == []
    finally:
        store.close()
    assert "could not be written" in capsys.readouterr().err


def test_closing_twice_is_harmless(tmp_path):
    store = HistoryStore(tmp_path / "h.sqlite3", clock=lambda: BASE)
    store.close()
    store.close()
    assert not store.available


def test_the_database_lives_in_the_platform_data_folder():
    path = data_path()
    assert path.name == "history.sqlite3"
    assert "whyslowpc" in str(path).lower()


# --- the history command -----------------------------------------------------

@pytest.fixture
def history_db(tmp_path, monkeypatch):
    """Point the CLI's default database at a temporary file."""
    path = tmp_path / "history.sqlite3"
    monkeypatch.setattr("whyslowpc.store.data_path", lambda: path)
    return path


def _invoke(*args: str):
    from typer.testing import CliRunner

    from whyslowpc import cli

    return CliRunner().invoke(cli.app, ["history", *args])


def test_history_on_an_empty_database_refuses_to_imply_a_clean_bill_of_health(history_db):
    result = _invoke()
    assert result.exit_code == 0
    assert "Nothing has been recorded" in result.stdout
    assert "not a clean bill of health" in result.stdout


def test_history_prints_a_timeline_of_what_was_recorded(history_db):
    now = time.time()
    start = int(now - 3 * 3600) // MINUTE * MINUTE
    with HistoryStore(history_db) as store:
        for index in range(4):
            store.record(_snapshot(start + index * MINUTE, cpu_pct=97.0, ram_pct=93.0),
                         [_finding("memory_pressure", "critical")])
        store.flush()

    result = _invoke()
    assert result.exit_code == 0
    assert "SLOWDOWN HISTORY" in result.stdout
    assert "memory_pressure" in result.stdout
    assert "CRITICAL" in result.stdout
    assert "4 min" in result.stdout, "the run must be summarised, not listed minute by minute"
    assert "peak RAM 93%" in result.stdout


def test_history_separates_no_problem_found_from_nothing_recorded(history_db):
    now = time.time()
    start = int(now - 3600) // MINUTE * MINUTE
    with HistoryStore(history_db) as store:
        store.record(_snapshot(start, cpu_pct=5.0))      # recorded, and fine
        store.flush()

    result = _invoke()
    assert "No problem was detected in the minutes that were recorded" in result.stdout
    assert "no records at all" in result.stdout
    assert "not that the computer was fine" in result.stdout


def test_history_says_so_plainly_when_the_database_is_unusable(history_db):
    history_db.write_bytes(b"corrupt" * 1000)
    result = _invoke()
    assert result.exit_code == 0, "an optional feature failing must not fail the command"
    assert "History is not available" in result.stdout
    assert "whyslowpc scan" in result.stdout


def test_a_scan_records_into_history_and_a_broken_store_does_not_break_the_scan(
    history_db, monkeypatch, capsys,
):
    from typer.testing import CliRunner

    from whyslowpc import cli

    now = time.time()
    snapshot = _snapshot(now, cpu_pct=12.0, ram_pct=30.0)
    monkeypatch.setattr(cli, "_collect_scan_snapshot", lambda: snapshot)

    assert CliRunner().invoke(cli.app, ["scan"]).exit_code == 0
    with HistoryStore(history_db) as store:
        assert len(store.minutes()) == 1, "a scan must leave a trace in history"

    history_db.write_bytes(b"corrupt" * 1000)
    result = CliRunner().invoke(cli.app, ["scan"])
    assert result.exit_code == 0, "a corrupt history database must not fail a scan"


def test_the_suite_never_touches_the_real_history_database(tmp_path):
    """Guards tests/conftest.py itself.

    Without the autouse fixture there, any test that runs a scan writes
    fabricated findings into the user's real application data folder, where
    `whyslowpc history` then reports a slowdown that never happened. That
    actually occurred; this fails if the guard is ever removed.
    """
    from whyslowpc import store

    assert store.data_path() == tmp_path / "history.sqlite3"
    assert "Application Support" not in str(store.data_path())
