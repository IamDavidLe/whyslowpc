"""Seven days of one-minute history, in a SQLite file that may not exist.

Three decisions shape this module.

**One row per minute, never a raw sample.** The sampler produces a reading
every few seconds; keeping them all would be tens of megabytes a week for data
nobody reads at that resolution. A minute row therefore holds a *sum and a
count* per metric rather than an average. Sums merge: two `whyslowpc scan`
runs in the same minute, or a scan and a later watcher, fold into one row
without either overwriting the other, and the average is computed on read.

**A metric that was never measured stays NULL.** Each metric carries its own
count, so a minute in which the disk could not be read records no disk figure
at all instead of a zero. `notes/product-vision.md` is explicit that the tool
must never report a computer as healthy because it failed to look, and a
history that averages absent data as 0% would do exactly that, quietly, for a
week.

**Findings are stored as cause and severity only, never their evidence text.**
That text embeds process names and mount paths -- "the disk /System/Volumes/Data
is 96% full", "chrome has used about 180% of one CPU core". `notes/ui.md`
forbids raw paths, mount names, usernames and PIDs in any screen, report, log
or prompt, and a database on disk for seven days is a log. Cause and severity
answer "what was recorded" exactly, are queryable, and cannot leak: there is
no free-text column to leak through. The full wording stays in the live
diagnosis, which is where it is current anyway.

The store is optional in the strongest sense. Every public method is safe to
call when the database is missing, corrupt, read-only, or written by a newer
version of whyslowpc; the store disables itself, says so once, and the rest of
the program carries on with live diagnostics.
"""

from __future__ import annotations

import sqlite3
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

#: Bumped whenever the physical schema changes. Stored in SQLite's own
#: ``user_version`` pragma, which costs no table and no query.
SCHEMA_VERSION = 1

RETENTION_DAYS = 7
MINUTE = 60
_PRUNE_INTERVAL_S = 3600.0

#: The metrics kept per minute. Order is the column order; adding one is a
#: schema change and needs a SCHEMA_VERSION bump plus a migration step.
METRICS = ("cpu_pct", "ram_pct", "disk_busy_pct", "swap_used_gb", "temp_c")

UnavailableCode = Literal[
    "database_could_not_be_opened",
    "database_could_not_be_prepared",
    "database_could_not_be_read",
    "database_could_not_be_written",
    "database_schema_is_newer_than_this_build",
]

_COLUMNS = "".join(f", {name}_sum REAL NOT NULL DEFAULT 0, {name}_n INTEGER NOT NULL DEFAULT 0"
                   for name in METRICS)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS minute (
    minute_utc INTEGER PRIMARY KEY,
    samples    INTEGER NOT NULL DEFAULT 0{_COLUMNS}
);
CREATE TABLE IF NOT EXISTS finding (
    minute_utc INTEGER NOT NULL,
    cause      TEXT NOT NULL,
    severity   TEXT NOT NULL,
    count      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (minute_utc, cause, severity)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS finding_by_minute ON finding (minute_utc);
"""


def data_path() -> Path:
    """The history database, in the platform's normal application data folder."""
    from platformdirs import user_data_dir

    return Path(user_data_dir("whyslowpc")) / "history.sqlite3"


@dataclass(frozen=True)
class MinuteRecord:
    """One minute of averaged measurements. A None metric was never measured."""

    minute_utc: int
    samples: int
    cpu_pct: float | None = None
    ram_pct: float | None = None
    disk_busy_pct: float | None = None
    swap_used_gb: float | None = None
    temp_c: float | None = None

    @property
    def when(self) -> datetime:
        return datetime.fromtimestamp(self.minute_utc, tz=timezone.utc)


@dataclass(frozen=True)
class FindingCount:
    """A rule that fired in a minute, and how many times."""

    cause: str
    severity: str
    count: int


@dataclass(frozen=True)
class Episode:
    """A run of consecutive minutes in which the same cause kept firing.

    This is what makes a timeline readable: "memory_pressure, critical, 14:02
    to 14:19" rather than eighteen identical lines. It is also the shape the
    product promise needs -- being able to say a slowdown started on Tuesday
    requires knowing where a run began, not that a minute was bad.
    """

    cause: str
    severity: str
    start_utc: int
    end_utc: int
    minutes: int
    peak_cpu_pct: float | None = None
    peak_ram_pct: float | None = None


class HistoryStore:
    """Minute history. Every method is a no-op when the database is unusable."""

    def __init__(
        self,
        path: Path | None = None,
        *,
        retention_days: int = RETENTION_DAYS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path) if path is not None else data_path()
        self.retention_days = max(1, int(retention_days))
        # One clock for the whole store. An earlier version took the current
        # time only at construction, so close() -> flush() -> prune() fell back
        # to the wall clock and deleted rows a caller had just written with an
        # explicit timestamp. Anything that reads the time reads it from here.
        self._clock = clock
        self._connection: sqlite3.Connection | None = None
        self._reason: str | None = None
        self._unavailable_code: UnavailableCode | None = None
        self._pending: dict[int, dict[str, Any]] = {}
        self._last_prune = 0.0
        self._open()

    # -- availability ------------------------------------------------------

    @property
    def available(self) -> bool:
        """False when history is off. Never a reason to stop diagnosing."""
        return self._connection is not None

    @property
    def unavailable_reason(self) -> str | None:
        """One sentence for the user, or None when the store is working."""
        return self._reason

    @property
    def unavailable_code(self) -> UnavailableCode | None:
        """A safe, stable reason category for summaries and provider payloads."""
        return self._unavailable_code

    def _disable(self, reason: str, unavailable_code: UnavailableCode) -> None:
        """Turn history off for the rest of the run, and say so exactly once."""
        if self._connection is not None:
            with suppress(sqlite3.Error):
                self._connection.close()
            self._connection = None
        if self._reason is None:
            self._reason = reason
            self._unavailable_code = unavailable_code
            print(f"whyslowpc: history is off for this run ({reason}). "
                  "Live diagnostics are unaffected.", file=sys.stderr)

    # -- opening and migration --------------------------------------------

    def _open(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=10.0, isolation_level=None)
        except (OSError, sqlite3.Error) as exc:
            self._disable(f"{self.path} could not be opened: {_reason(exc)}",
                          "database_could_not_be_opened")
            return
        self._connection = connection
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                # Written by a newer whyslowpc. Touching it could destroy data
                # that release still needs, so leave it completely alone.
                self._disable(
                    f"the history database is schema v{version}, newer than the "
                    f"v{SCHEMA_VERSION} this build understands",
                    "database_schema_is_newer_than_this_build")
                return
            self._migrate(connection, version)
        except (OSError, sqlite3.Error) as exc:
            self._disable(f"the history database could not be prepared: {_reason(exc)}",
                          "database_could_not_be_prepared")
            return
        self.prune()

    def _migrate(self, connection: sqlite3.Connection, version: int) -> None:
        """Bring an existing database up to SCHEMA_VERSION, in order.

        Each step is separate and runs in its own transaction so a release
        that adds v2 does not have to re-test v1's creation path. A fresh file
        reports version 0 and so runs every step, which is why step 1 is the
        schema itself.
        """
        if version < 1:
            with connection:
                connection.executescript(_SCHEMA)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        # Future: if version < 2: ... then set user_version = 2.

    # -- writing -----------------------------------------------------------

    def record(self, snapshot: dict[str, Any], findings: Iterable[Any] = ()) -> None:
        """Fold a snapshot's samples into their minutes. Nothing is written yet.

        Samples are bucketed by their own timestamps rather than by the clock
        now, so a 30-second scan that straddles a minute boundary lands in both
        minutes instead of all in one.
        """
        if not self.available:
            return
        samples = [s for s in snapshot.get("samples", []) if isinstance(s, dict)]
        latest_minute: int | None = None
        for sample in samples:
            minute = _minute_of(sample.get("t"))
            if minute is None:
                continue
            latest_minute = minute if latest_minute is None else max(latest_minute, minute)
            bucket = self._pending.setdefault(minute, {"samples": 0, "findings": {}})
            bucket["samples"] += 1
            for metric in METRICS:
                value = sample.get(metric)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    total, count = bucket.get(metric, (0.0, 0))
                    bucket[metric] = (total + float(value), count + 1)
        if latest_minute is None:
            return
        # A finding is a conclusion about the window just observed, so it is
        # attributed to the most recent minute in it rather than to all of them.
        bucket = self._pending[latest_minute]
        for finding in findings:
            cause = getattr(finding, "cause", None)
            severity = getattr(finding, "severity", None)
            if isinstance(cause, str) and isinstance(severity, str):
                key = (cause, severity)
                bucket["findings"][key] = bucket["findings"].get(key, 0) + 1

    def flush(self, *, now: float | None = None) -> None:
        """Write every pending minute. Safe to call when there is nothing to write."""
        if not self.available or not self._pending:
            self._pending.clear()
            return
        pending, self._pending = self._pending, {}
        connection = self._connection
        assert connection is not None
        metric_columns = "".join(f", {m}_sum, {m}_n" for m in METRICS)
        placeholders = ", ".join("?" for _ in range(2 + 2 * len(METRICS)))
        updates = ", ".join(
            f"{m}_sum = {m}_sum + excluded.{m}_sum, {m}_n = {m}_n + excluded.{m}_n"
            for m in METRICS)
        try:
            with connection:
                for minute, bucket in sorted(pending.items()):
                    values: list[Any] = [minute, bucket["samples"]]
                    for metric in METRICS:
                        total, count = bucket.get(metric, (0.0, 0))
                        values.extend((total, count))
                    connection.execute(
                        f"INSERT INTO minute (minute_utc, samples{metric_columns}) "
                        f"VALUES ({placeholders}) "
                        f"ON CONFLICT(minute_utc) DO UPDATE SET "
                        f"samples = samples + excluded.samples, {updates}",
                        values)
                    for (cause, severity), count in bucket["findings"].items():
                        connection.execute(
                            "INSERT INTO finding (minute_utc, cause, severity, count) "
                            "VALUES (?, ?, ?, ?) "
                            "ON CONFLICT(minute_utc, cause, severity) DO UPDATE SET "
                            "count = count + excluded.count",
                            (minute, cause, severity, count))
        except (OSError, sqlite3.Error) as exc:
            self._disable(f"the history database could not be written: {_reason(exc)}",
                          "database_could_not_be_written")
            return
        self.prune(now=now)

    # -- pruning -----------------------------------------------------------

    def prune(self, *, now: float | None = None, force: bool = False) -> int:
        """Delete anything past the retention window. Rate-limited to hourly."""
        if not self.available:
            return 0
        moment = self._clock() if now is None else now
        if not force and moment - self._last_prune < _PRUNE_INTERVAL_S and self._last_prune:
            return 0
        self._last_prune = moment
        cutoff = int(moment) - self.retention_days * 86400
        connection = self._connection
        assert connection is not None
        try:
            with connection:
                deleted = connection.execute(
                    "DELETE FROM minute WHERE minute_utc < ?", (cutoff,)).rowcount
                connection.execute("DELETE FROM finding WHERE minute_utc < ?", (cutoff,))
        except (OSError, sqlite3.Error) as exc:
            self._disable(f"the history database could not be pruned: {_reason(exc)}",
                          "database_could_not_be_written")
            return 0
        return max(0, deleted)

    # -- reading -----------------------------------------------------------

    def minutes(self, *, days: int | None = None, now: float | None = None) -> list[MinuteRecord]:
        """Minute records, oldest first. Empty when history is off."""
        if not self.available:
            return []
        connection = self._connection
        assert connection is not None
        averages = ", ".join(
            f"CASE WHEN {m}_n > 0 THEN {m}_sum / {m}_n END" for m in METRICS)
        window = self.retention_days if days is None else max(0, int(days))
        cutoff = int(self._clock() if now is None else now) - window * 86400
        try:
            rows = connection.execute(
                f"SELECT minute_utc, samples, {averages} FROM minute "
                "WHERE minute_utc >= ? ORDER BY minute_utc", (cutoff,)).fetchall()
        except (OSError, sqlite3.Error) as exc:
            self._disable(f"the history database could not be read: {_reason(exc)}",
                          "database_could_not_be_read")
            return []
        return [MinuteRecord(*row) for row in rows]

    def findings(self, *, days: int | None = None,
                 now: float | None = None) -> dict[int, list[FindingCount]]:
        """Findings per minute, within the same window as :meth:`minutes`."""
        if not self.available:
            return {}
        connection = self._connection
        assert connection is not None
        window = self.retention_days if days is None else max(0, int(days))
        cutoff = int(self._clock() if now is None else now) - window * 86400
        try:
            rows = connection.execute(
                "SELECT minute_utc, cause, severity, count FROM finding "
                "WHERE minute_utc >= ? ORDER BY minute_utc", (cutoff,)).fetchall()
        except (OSError, sqlite3.Error) as exc:
            self._disable(f"the history database could not be read: {_reason(exc)}",
                          "database_could_not_be_read")
            return {}
        grouped: dict[int, list[FindingCount]] = {}
        for minute, cause, severity, count in rows:
            grouped.setdefault(minute, []).append(FindingCount(cause, severity, count))
        return grouped

    def episodes(self, *, days: int | None = None, now: float | None = None,
                 gap_minutes: int = 2) -> list[Episode]:
        """Consecutive minutes of the same cause, merged into runs.

        ``gap_minutes`` tolerates a short break: a rule that fails to fire for
        one minute in the middle of a twenty-minute slowdown has not ended the
        slowdown, and splitting there would misreport when it started.
        """
        per_minute = self.findings(days=days, now=now)
        if not per_minute:
            return []
        peaks = {record.minute_utc: record for record in self.minutes(days=days, now=now)}
        runs: dict[tuple[str, str], Episode] = {}
        done: list[Episode] = []
        for minute in sorted(per_minute):
            for entry in per_minute[minute]:
                key = (entry.cause, entry.severity)
                open_run = runs.get(key)
                if open_run is not None and minute - open_run.end_utc <= gap_minutes * MINUTE:
                    runs[key] = _extend(open_run, minute, peaks.get(minute))
                    continue
                if open_run is not None:
                    done.append(open_run)
                runs[key] = _extend(
                    Episode(entry.cause, entry.severity, minute, minute, 0), minute,
                    peaks.get(minute))
        done.extend(runs.values())
        return sorted(done, key=lambda episode: (episode.start_utc, episode.cause))

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        self.flush()
        if self._connection is not None:
            with suppress(sqlite3.Error):
                self._connection.close()
            self._connection = None

    # typing.Self would be exact but arrived in 3.11, and this project
    # supports 3.10.
    def __enter__(self) -> HistoryStore:  # noqa: PYI034
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _extend(episode: Episode, minute: int, record: MinuteRecord | None) -> Episode:
    cpu = _max_or_none(episode.peak_cpu_pct, record.cpu_pct if record else None)
    ram = _max_or_none(episode.peak_ram_pct, record.ram_pct if record else None)
    return Episode(
        cause=episode.cause,
        severity=episode.severity,
        start_utc=episode.start_utc,
        end_utc=max(episode.end_utc, minute),
        minutes=episode.minutes + 1,
        peak_cpu_pct=cpu,
        peak_ram_pct=ram,
    )


def _max_or_none(left: float | None, right: float | None) -> float | None:
    """max() that treats absent as absent rather than as zero."""
    if left is None:
        return right
    if right is None:
        return left
    return max(left, right)


def _minute_of(stamp: object) -> int | None:
    """Floor an ISO-8601 sample timestamp to its UTC minute, or None."""
    if not isinstance(stamp, str):
        return None
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp()) // MINUTE * MINUTE


def _reason(exc: BaseException) -> str:
    """One readable line from an exception, never a traceback."""
    text = str(exc).splitlines()
    return f"{type(exc).__name__}: {text[0]}" if text else type(exc).__name__


def iter_days(records: Iterable[MinuteRecord]) -> Iterator[tuple[str, list[MinuteRecord]]]:
    """Group minute records by local calendar day, oldest first."""
    grouped: dict[str, list[MinuteRecord]] = {}
    for record in records:
        day = datetime.fromtimestamp(record.minute_utc).strftime("%Y-%m-%d")
        grouped.setdefault(day, []).append(record)
    yield from sorted(grouped.items())


def recent_findings(days: int = RETENTION_DAYS, *, path: Path | None = None) -> list[dict[str, Any]]:
    """The reader `mcp_server.history_payload` already expects.

    Shape, fixed by that caller: ``[{"minute": str, "finding": {...}}]``, where
    the finding dict is what ``ai.redact.compact_summary`` scrubs.

    ``evidence`` says that the original wording is not retained rather than
    being blank. The database stores cause and severity only -- see this
    module's docstring for why -- and a silently empty field would read as
    missing data instead of as a deliberate omission. Anything consuming this
    is an AI, so the distinction has to be in the text.
    """
    with HistoryStore(path) as store:
        if not store.available:
            return []
        per_minute = store.findings(days=days)
        entries: list[dict[str, Any]] = []
        for minute in sorted(per_minute):
            when = datetime.fromtimestamp(minute, tz=timezone.utc).isoformat()
            for entry in per_minute[minute]:
                occurrences = "once" if entry.count == 1 else f"{entry.count} times"
                entries.append({
                    "minute": when,
                    "finding": {
                        "cause": entry.cause,
                        "severity": entry.severity,
                        "evidence": f"Recorded {occurrences} in this minute. "
                                    "The original wording is not kept in history.",
                        "suggested_fix": "",
                    },
                })
        return entries
