import json
import re
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from typer.testing import CliRunner

from whyslowpc.cli import app
from whyslowpc.collector import Sampler, collect
from whyslowpc.collector.sampler import (
    _METRIC_UNITS,
    _NULLABLE_METRICS,
    _validated_measurements,
    legacy_snapshot,
)
from whyslowpc.config import Settings, _toml_scalar, load, save


def test_snapshot_contract() -> None:
    assert list(Sampler().snapshot()) == [
        "os", "cpu_model", "cpu_cores", "ram_gb", "uptime_days", "power_mode", "net_link_mbps",
        "system_mount",
        "samples", "startup_items", "errors",
    ]


def test_collect_entry_point(monkeypatch) -> None:
    import whyslowpc.collector.sampler as module

    calls = []

    class FakeSampler:
        def __init__(self, interval_s: float) -> None:
            calls.append(("init", interval_s))
            self._stop = NS(wait=lambda duration: calls.append(("wait", duration)))

        def start(self) -> None:
            calls.append(("start",))

        def stop(self) -> None:
            calls.append(("stop",))

        def snapshot(self) -> dict:
            return {"samples": []}

    monkeypatch.setattr(module, "Sampler", FakeSampler)
    assert collect(duration_s=2, interval_s=0.5) == {"samples": []}
    assert calls == [("init", 0.5), ("start",), ("wait", 2), ("stop",)]


def test_sample_fields_and_single_process_iter(monkeypatch) -> None:
    import whyslowpc.collector.sampler as module

    calls = []
    monkeypatch.setattr(module.platform, "system", lambda: "Linux")
    monkeypatch.setattr(module.psutil, "cpu_percent", lambda **kw: [10.0, 20.0] if kw.get("percpu") else 15.0)
    monkeypatch.setattr(module.psutil, "virtual_memory", lambda: NS(percent=50, used=2 ** 30, total=2 ** 31))
    monkeypatch.setattr(module.psutil, "swap_memory", lambda: NS(used=0))
    monkeypatch.setattr(module.psutil, "disk_partitions", lambda **kw: [NS(mountpoint="/")])
    monkeypatch.setattr(module.psutil, "disk_usage", lambda mount: NS(percent=25, free=2 ** 30))
    monkeypatch.setattr(module.psutil, "disk_io_counters", lambda: NS(busy_time=100))
    monkeypatch.setattr(module.psutil, "net_io_counters", lambda: NS(bytes_sent=10, bytes_recv=20))
    monkeypatch.setattr(module.psutil, "cpu_freq", lambda: NS(current=2000, max=3000),
                        raising=False)
    monkeypatch.setattr(module.psutil, "sensors_temperatures", dict, raising=False)
    monkeypatch.setattr(module.psutil, "net_if_stats", lambda: {"eth0": NS(isup=True, speed=1000)})

    def process_iter(**kwargs):
        calls.append(kwargs)
        return [NS(info={"pid": 12, "cpu_percent": 20,
                         "memory_info": NS(rss=2 ** 30)}, name=lambda: "example")]

    monkeypatch.setattr(module.psutil, "process_iter", process_iter)
    sampler = Sampler()
    sample = sampler.sample()
    assert len(calls) == 1
    assert len(sampler.samples) == 1
    assert sample["disk_free_pct"] == {"/": 75}
    assert sample["disk_free_gb"] == {"/": 1.0}
    assert sample["procs"][0]["ram_gb"] == 1.0
    assert sampler.snapshot()["net_link_mbps"] == 1000.0
    assert sampler.snapshot()["system_mount"] == "/"
    assert set(sample) == {
        "t", "cpu_pct", "per_core", "ram_pct", "ram_used_gb", "swap_used_gb",
        "disk_busy_pct", "disk_free_pct", "disk_free_gb", "net_sent_bps", "net_recv_bps", "temp_c",
        "cpu_mhz", "cpu_mhz_base", "procs",
    }
    monkeypatch.delattr(module.psutil, "cpu_freq")
    partial = sampler.sample()
    assert partial["cpu_mhz"] is None
    assert partial["procs"]
    assert any(error["probe"] == "cpu_frequency" for error in sampler.errors)


def test_system_mount_matches_partition_key(monkeypatch) -> None:
    import whyslowpc.collector.sampler as module

    monkeypatch.setattr(module.platform, "system", lambda: "Windows")
    monkeypatch.setenv("SystemDrive", "C:")
    assert module._system_mount({"C:\\": 25.0, "D:\\": 50.0}) == "C:\\"
    assert module._system_mount({"D:\\": 50.0}) is None


def test_failed_probes_are_recorded(monkeypatch) -> None:
    import whyslowpc.collector.sampler as module

    def denied(*args, **kwargs):
        raise PermissionError("denied")

    for name in ("cpu_percent", "virtual_memory", "swap_memory", "disk_partitions",
                 "disk_io_counters", "net_io_counters", "cpu_freq", "sensors_temperatures",
                 "process_iter", "boot_time", "sensors_battery", "cpu_count", "net_if_stats"):
        monkeypatch.setattr(module.psutil, name, denied, raising=False)
    sampler = Sampler()
    sampler.sample()
    snapshot = sampler.snapshot()
    assert snapshot["samples"]
    assert snapshot["errors"]
    assert all(set(error) == {"probe", "reason"} for error in snapshot["errors"])


def test_measurement_accessors_preserve_unavailable_status(monkeypatch) -> None:
    import whyslowpc.collector.sampler as module

    monkeypatch.setattr(module.psutil, "cpu_percent",
                        lambda **kwargs: (_ for _ in ()).throw(PermissionError("denied")))
    sampler = Sampler(window=2)
    legacy = sampler.sample()
    metric = sampler.latest_measurements["cpu_pct"]
    # Was 0.0 before #45. A CPU probe that raised PermissionError is not a
    # machine at 0% load, and publishing it as one is the exact failure mode
    # this tool exists to catch in other people's monitoring.
    assert legacy["cpu_pct"] is None
    assert metric.status == "unavailable"
    assert metric.value is None
    assert len(sampler.measurement_history) == len(sampler.samples) == 1
    with pytest.raises(TypeError):
        sampler.latest_measurements["cpu_pct"] = metric  # type: ignore[index]


def test_legacy_projection_never_turns_a_missing_metric_into_zero() -> None:
    """Every metric projects its absence as None. No exceptions, by construction.

    This used to pin the opposite: a list of metrics that still flattened
    missing to 0.0, kept so the lossy set could not grow unnoticed. #52
    emptied that set, so the assertion is inverted -- the guard now protects
    the honest set from shrinking rather than the lossy one from growing.

    The arithmetic is the point: a lossy metric is one the reader cannot
    distinguish from a real measurement of zero, and 0.0 is a perfectly
    ordinary reading for swap, network throughput or disk busy time.
    """
    names = sorted(_METRIC_UNITS)
    measurements = _validated_measurements(
        dict.fromkeys(names), "2026-12-09T00:00:00+00:00",
    )
    assert not any(measurement.is_available for measurement in measurements.values())
    projected = legacy_snapshot(measurements)

    fabricated = {name: value for name, value in projected.items() if value is not None}
    assert not fabricated, (
        f"these metrics invented a value for a failed probe: {fabricated}"
    )

    # The set-level guard, so a future metric cannot be added outside it and a
    # future change cannot quietly reintroduce a compatibility zero.
    assert set(_METRIC_UNITS) - _NULLABLE_METRICS == set(), (
        "every metric must be nullable; a metric outside _NULLABLE_METRICS "
        "would have its absence flattened to a fabricated reading"
    )


def test_a_failed_memory_probe_reports_not_checked_rather_than_healthy() -> None:
    """The defect #52 existed to fix, asserted end to end.

    memory_pressure requires ram_pct and swap_used_gb. While their absence
    projected to 0.0, a machine whose memory probes had all failed arrived at
    the rule looking like 0% RAM and no swap: the requirement appeared
    satisfied, the rule ran, found nothing alarming in the fabricated numbers
    and returned not_detected -- "no memory pressure", which a reader
    reasonably takes as healthy.

    Answering a failed probe with reassurance is the single worst thing this
    tool can do, so this asserts the outcome rather than the projection.
    """
    from whyslowpc.analyzer.rules import analyze

    names = ("ram_pct", "ram_used_gb", "swap_used_gb", "net_sent_bps", "net_recv_bps")
    projected = legacy_snapshot(
        _validated_measurements(dict.fromkeys(names), "2026-12-10T12:00:00+00:00")
    )
    snapshot = {
        "samples": [dict(projected, t="2026-12-10T12:00:00+00:00", procs=[]),
                    dict(projected, t="2026-12-10T12:00:02+00:00", procs=[])],
        "ram_gb": 16.0, "errors": [],
    }
    outcomes = {result.rule: result.outcome for result in analyze(snapshot)}
    assert outcomes["memory_pressure"] == "not_checked", (
        "a rule that lost its required evidence must say so, never report "
        "not_detected, which reads as an all-clear"
    )


def test_elapsed_interval_accepts_a_zero_monotonic_origin(monkeypatch) -> None:
    import whyslowpc.collector.sampler as module

    sampler = Sampler()
    sampler._previous_time = 0.0
    sampler._previous_net = NS(bytes_sent=10, bytes_recv=20)
    monkeypatch.setattr(module.time, "monotonic", lambda: 1.0)
    monkeypatch.setattr(module.psutil, "net_io_counters", lambda: NS(bytes_sent=110, bytes_recv=220))
    sample = sampler.sample()
    assert sample["net_sent_bps"] == 100.0
    assert sample["net_recv_bps"] == 200.0


def test_static_process_io_error_is_recorded_once(monkeypatch) -> None:
    import whyslowpc.collector.sampler as module

    monkeypatch.delattr(module.psutil.Process, "io_counters", raising=False)
    sampler = Sampler()
    sampler.sample()
    sampler.sample()
    errors = [error for error in sampler.errors if error["probe"] == "process_io"]
    assert errors == [{"probe": "process_io", "reason": "unavailable on this platform"}]


def test_cli_version_and_json(monkeypatch) -> None:
    from whyslowpc import collector

    monkeypatch.setattr(collector, "collect", lambda **kwargs: {"samples": [{"cpu_pct": 3}]})
    runner = CliRunner()
    assert runner.invoke(app, ["--version"]).stdout.strip() == "0.1.0"
    result = runner.invoke(app, ["--json"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    # --json is the documented payload, not the raw snapshot.
    assert data["payload_version"] == 2
    assert data["snapshot"]["samples"][0]["cpu_pct"] == 3
    assert "findings" in data and "healthy" in data


def test_cli_surface() -> None:
    runner = CliRunner()
    help_text = runner.invoke(app, ["--help"]).stdout
    for command in ("scan", "top", "ask", "report", "history", "service", "config"):
        assert command in help_text
    # `service` still belongs to a later issue; everything else is wired.
    result = runner.invoke(app, ["service"])
    assert result.exit_code == 2
    assert "Not implemented yet." in result.stdout


def _readme_commands_section() -> str:
    readme = Path(__file__).resolve().parents[1] / "README.md"
    text = readme.read_text(encoding="utf-8")
    start = text.index("## Commands")
    return text[start:text.index("\n## ", start + 1)]


def _cli_command_names() -> set[str]:
    """Every command name, read from Typer rather than scraped from --help.

    Parsing --help looked simpler and was wrong: Rich wraps long descriptions,
    so a continuation line yielded the word "to" as a command name, and that
    then "matched" the README because "to" appears in ordinary prose. Asking
    Typer gives the real names and nothing else.
    """
    names = {
        command.name or (command.callback.__name__ if command.callback else "")
        for command in app.registered_commands
    }
    names |= {
        group.name or (group.typer_instance.info.name or "")
        for group in app.registered_groups
    }
    return {name for name in names if name}


def test_every_cli_command_is_documented_in_the_readme() -> None:
    """The README must mention every command the CLI actually exposes.

    This is the direction that drifts in practice. `status` and `history` both
    shipped while the README's table described neither, so the tool read as
    less capable than it was, and the table went on calling `history`
    unfinished after it was implemented. Checking the table against the CLI
    catches a command nobody documented; checking the other way round does not.

    It looks only at the Commands section, so a passing mention in the privacy
    notes does not count as documentation, and it matches on word boundaries,
    so `top` is not considered documented by the word "stop".
    """
    section = _readme_commands_section()
    undocumented = sorted(
        name for name in _cli_command_names()
        if not re.search(rf"\b{re.escape(name)}\b", section)
    )
    assert not undocumented, (
        "these commands exist in the CLI but are missing from the README's "
        f"Commands section: {undocumented}"
    )


def test_ask_command_is_wired_to_the_ai_handler(monkeypatch) -> None:
    import whyslowpc.ai.commands as ai_commands

    calls: list[bool] = []
    monkeypatch.setattr(ai_commands, "run_ask", lambda *, dry_run: calls.append(dry_run))
    assert CliRunner().invoke(app, ["ask"]).exit_code == 0
    assert CliRunner().invoke(app, ["ask", "--dry-run"]).exit_code == 0
    assert calls == [False, True]


def test_config_command_is_wired_and_reports_bad_input(monkeypatch) -> None:
    import whyslowpc.ai.commands as ai_commands

    seen: list[dict] = []
    monkeypatch.setattr(ai_commands, "run_config", lambda **kwargs: seen.append(kwargs))
    result = CliRunner().invoke(app, ["config", "--provider", "ollama", "--daily-cap", "5"])
    assert result.exit_code == 0
    assert seen == [{"provider": "ollama", "model": None, "daily_cap": 5, "set_key": False}]

    def reject(**kwargs: object) -> None:
        raise ValueError("Provider must be claude, openai, ollama, or none.")

    monkeypatch.setattr(ai_commands, "run_config", reject)
    bad = CliRunner().invoke(app, ["config", "--provider", "nope"])
    assert bad.exit_code == 2
    assert "Provider must be" in bad.stderr


def test_config_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    save(Settings(ai_provider="claude", model=r"C:\models\local", daily_ai_call_cap=4), path)
    settings = load(path)
    assert settings.daily_ai_call_cap == 4
    assert settings.model == r"C:\models\local"
    assert _toml_scalar(True) == "true"


def test_bad_config_is_ignored(tmp_path: Path, capsys) -> None:
    path = tmp_path / "settings.toml"
    path.write_text("daily_ai_call_cap =", encoding="utf-8")
    assert load(path) == Settings()
    assert "Ignoring config file" in capsys.readouterr().err
    path.write_bytes(b"\xff")
    assert load(path) == Settings()
    assert "Ignoring config file" in capsys.readouterr().err
    assert load(tmp_path) == Settings()
    assert "Ignoring config file" in capsys.readouterr().err


def test_invalid_setting_types_use_defaults(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    path.write_text('daily_ai_call_cap = "lots"\nwarning_level = true\ncritical_level = 120\n'
                    'model = 42\n', encoding="utf-8")
    assert load(path) == Settings()
    path.write_text('daily_ai_call_cap = "12"\n', encoding="utf-8")
    assert load(path).daily_ai_call_cap == 12


def test_startup_item_source_is_a_label_not_a_path() -> None:
    """report.payload() publishes the raw snapshot in --json, so a home path here
    would expose the account name. windows.py has always stored a label."""
    from whyslowpc.collector import collect

    for item in collect(duration_s=1.0, interval_s=1.0)["startup_items"]:
        source = str(item["source"])
        assert "/" not in source and "\\" not in source, source


def test_probe_labels_carry_no_pids_paths_or_volume_names() -> None:
    """Probe labels render in the HTML report and the JSON payload."""
    import re

    from whyslowpc.collector import collect

    for error in collect(duration_s=2.0, interval_s=1.0)["errors"]:
        probe = str(error["probe"])
        assert "/" not in probe and "\\" not in probe, probe
        assert not re.search(r":\d", probe), f"ordinals must be '#n', not a bare id: {probe}"


def test_the_first_cpu_reading_is_not_published_as_a_measurement() -> None:
    """psutil's priming value must never reach a sample. See #45.

    This runs in a subprocess deliberately. psutil primes per process, so once
    any earlier test in this file has called cpu_percent the bug is invisible
    in-process: the first reading of a *new* Sampler is already valid. An
    in-process test would pass against the broken code.

    Verified to fail on the code before the fix, where a fresh process
    reported `[33.3, 0.0]` on a machine at roughly 20%, and where
    `status --seconds 4` printed CPU 0% on a busy machine.
    """
    import subprocess
    import sys

    program = (
        "from whyslowpc.collector.sampler import collect;"
        "s = collect(duration_s=2.0, interval_s=1.0);"
        "print([x.get('cpu_pct') for x in s['samples']])"
    )
    result = subprocess.run(
        [sys.executable, "-c", program],
        capture_output=True, text=True, timeout=120, check=True,
    )
    values = eval(result.stdout.strip())
    assert values, "the collector produced no samples at all"
    assert values[0] is None, (
        "the first cpu_pct in a fresh process is psutil's priming value and "
        f"must be None, not a number; got {values[0]!r}"
    )
    assert any(isinstance(v, (int, float)) for v in values[1:]), (
        "every later sample was None, so this now hides real readings"
    )


# --- CPU busy arithmetic (#45) ----------------------------------------------
# Deterministic, with synthetic cpu_times: the real probe cannot be asked for
# a counter reset or a Linux field set on macOS.

def _times(**fields: float):
    """A stand-in for psutil's cpu_times namedtuple, with any field set."""
    from collections import namedtuple
    return namedtuple("scputimes", fields.keys())(**fields)


def test_cpu_busy_counts_iowait_as_idle_not_busy() -> None:
    """iowait is the CPU with nothing to run while waiting on I/O.

    Counting it as busy reports a disk bottleneck as a CPU one, which is
    exactly backwards for a tool whose job is naming the real cause.
    """
    from whyslowpc.collector.sampler import _cpu_busy_pct

    before = _times(user=0.0, nice=0.0, system=0.0, idle=0.0, iowait=0.0)
    after = _times(user=10.0, nice=0.0, system=0.0, idle=10.0, iowait=80.0)
    # 100 ticks passed; 10 busy, 10 idle, 80 waiting on I/O.
    assert _cpu_busy_pct(before, after) == 10.0


def test_cpu_busy_does_not_double_count_guest_time() -> None:
    """On Linux guest is already inside user, and guest_nice inside nice.

    A plain sum() over the fields charges that time twice, inflating the
    denominator and under-reporting load on any machine running VMs.
    """
    from whyslowpc.collector.sampler import _cpu_busy_pct

    before = _times(user=0.0, nice=0.0, system=0.0, idle=0.0, guest=0.0, guest_nice=0.0)
    after = _times(user=50.0, nice=0.0, system=0.0, idle=50.0, guest=40.0, guest_nice=0.0)
    # Real total is 100 ticks (guest's 40 are part of user's 50), half busy.
    assert _cpu_busy_pct(before, after) == 50.0
    naive = 100.0 * (1 - 50.0 / sum(after))
    assert round(naive, 2) != 50.0, "this fixture must actually expose the bug"


def test_cpu_busy_is_unavailable_when_the_counter_does_not_move_forward() -> None:
    """Suspend/resume, a counter reset, or a core going offline.

    None of these is a measurement, and each would otherwise produce a
    number: a negative delta clamps to 0%, which reads as an idle machine.
    """
    from whyslowpc.collector.sampler import _cpu_busy_pct

    before = _times(user=100.0, nice=0.0, system=0.0, idle=100.0)
    assert _cpu_busy_pct(before, _times(user=100.0, nice=0.0, system=0.0, idle=100.0)) is None
    assert _cpu_busy_pct(before, _times(user=1.0, nice=0.0, system=0.0, idle=1.0)) is None
    assert _cpu_busy_pct(before, _times(user=100.0, nice=0.0, system=0.0, idle=90.0)) is None


def test_cpu_busy_is_unavailable_without_a_comparable_pair() -> None:
    from whyslowpc.collector.sampler import _cpu_busy_pct

    macos = _times(user=1.0, nice=0.0, system=1.0, idle=8.0)
    assert _cpu_busy_pct(None, macos) is None, "the first sample has no previous reading"
    assert _cpu_busy_pct(macos, None) is None, "a failed probe is not a measurement"
    linux = _times(user=1.0, nice=0.0, system=1.0, idle=8.0, iowait=0.0)
    assert _cpu_busy_pct(macos, linux) is None, "field sets that differ cannot be differenced"


def test_cpu_busy_on_the_macos_field_set() -> None:
    """Only (user, nice, system, idle) exist here, so both Linux adjustments
    must be no-ops rather than KeyErrors."""
    from whyslowpc.collector.sampler import _cpu_busy_pct

    before = _times(user=0.0, nice=0.0, system=0.0, idle=0.0)
    after = _times(user=20.0, nice=5.0, system=5.0, idle=70.0)
    assert _cpu_busy_pct(before, after) == 30.0


# --- CPU model probes (#15) -------------------------------------------------

def test_macos_cpu_model_prefers_brand_string_with_explicit_args(monkeypatch) -> None:
    from whyslowpc.collector import macos

    seen: dict[str, object] = {}

    def fake_run(args, **kwargs):
        seen.update(args=args, **kwargs)
        return NS(stdout="Apple M2 Pro\n")

    monkeypatch.setattr(macos.subprocess, "run", fake_run)
    assert macos.cpu_model() == "Apple M2 Pro"
    assert seen["args"] == ["sysctl", "-n", "machdep.cpu.brand_string"]
    assert seen["timeout"] == 2
    assert seen["check"] is True
    assert "shell" not in seen


def test_macos_cpu_model_falls_back_to_hw_model(monkeypatch) -> None:
    import subprocess

    from whyslowpc.collector import macos

    calls: list[list[str]] = []

    def fail_brand(args, **kwargs):
        calls.append(args)
        if args[-1] == "machdep.cpu.brand_string":
            raise subprocess.CalledProcessError(1, args)
        return NS(stdout="MacBookPro18,1\n")

    monkeypatch.setattr(macos.subprocess, "run", fail_brand)
    assert macos.cpu_model() == "MacBookPro18,1"
    assert calls == [
        ["sysctl", "-n", "machdep.cpu.brand_string"],
        ["sysctl", "-n", "hw.model"],
    ]

    def empty_brand(args, **kwargs):
        stdout = "  \n" if args[-1] == "machdep.cpu.brand_string" else "Mac14,2\n"
        return NS(stdout=stdout)

    monkeypatch.setattr(macos.subprocess, "run", empty_brand)
    assert macos.cpu_model() == "Mac14,2"


def test_macos_cpu_model_propagates_failure_when_fallback_fails(monkeypatch) -> None:
    import subprocess

    from whyslowpc.collector import macos

    def always_fail(args, **kwargs):
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(macos.subprocess, "run", always_fail)
    with pytest.raises(subprocess.CalledProcessError):
        macos.cpu_model()


def test_windows_cpu_model_reads_processor_name_string(monkeypatch) -> None:
    import sys
    import types

    from whyslowpc.collector import windows

    opened: list[tuple[object, str]] = []
    queried: list[str] = []
    sentinel_hive = object()

    class FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def open_key(hive, key_path):
        opened.append((hive, key_path))
        return FakeKey()

    def query_value_ex(key, value_name):
        queried.append(value_name)
        return ("  11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz  \x00", 1)

    fake_winreg = types.SimpleNamespace(
        HKEY_LOCAL_MACHINE=sentinel_hive,
        OpenKey=open_key,
        QueryValueEx=query_value_ex,
    )
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    assert windows.cpu_model() == "11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz"
    assert opened == [(sentinel_hive, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")]
    assert queried == ["ProcessorNameString"]

    monkeypatch.setattr(fake_winreg, "QueryValueEx", lambda key, name: ("   ", 1))
    assert windows.cpu_model() is None

    def missing_key(hive, key_path):
        raise FileNotFoundError("missing")

    monkeypatch.setattr(fake_winreg, "OpenKey", missing_key)
    with pytest.raises(FileNotFoundError):
        windows.cpu_model()


def test_linux_cpu_model_reads_model_name_from_proc_cpuinfo(tmp_path: Path, monkeypatch) -> None:
    from whyslowpc.collector import linux

    cpuinfo = tmp_path / "cpuinfo"
    cpuinfo.write_text(
        "processor\t: 0\n"
        "vendor_id\t: GenuineIntel\n"
        "model\t\t: 140\n"
        "model name\t: 11th Gen Intel(R)   Core(TM) i5-1135G7 @ 2.40GHz\n",
        encoding="utf-8",
    )
    assert linux.cpu_model(cpuinfo) == "11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz"

    monkeypatch.setattr(linux, "_CPUINFO_PATH", cpuinfo)
    assert linux.cpu_model() == "11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz"

    arm_cpuinfo = tmp_path / "arm_cpuinfo"
    arm_cpuinfo.write_text("processor\t: 0\nBogoMIPS\t: 48.00\n", encoding="utf-8")
    assert linux.cpu_model(arm_cpuinfo) is None

    with pytest.raises(FileNotFoundError):
        linux.cpu_model(tmp_path / "missing")


def test_sampler_cpu_model_uses_platform_probe_and_degrades_to_processor(monkeypatch) -> None:
    import whyslowpc.collector.sampler as module
    from whyslowpc.collector import macos

    monkeypatch.setattr(module.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(macos, "cpu_model", lambda: "Apple M1")
    monkeypatch.setattr(
        module.platform,
        "processor",
        lambda: (_ for _ in ()).throw(AssertionError("last-resort fallback must not run")),
    )
    sampler = Sampler()
    snapshot = sampler.snapshot()
    assert snapshot["cpu_model"] == "Apple M1"
    assert not any(e["probe"] in {"cpu_model", "platform_cpu_model"} for e in snapshot["errors"])

    def failing_probe():
        raise OSError("sysctl unavailable")

    monkeypatch.setattr(macos, "cpu_model", failing_probe)
    monkeypatch.setattr(module.platform, "processor", lambda: "arm")
    degraded = Sampler()
    degraded_snapshot = degraded.snapshot()
    assert degraded_snapshot["cpu_model"] == "arm"
    assert any(
        e["probe"] == "platform_cpu_model" and "OSError: sysctl unavailable" in e["reason"]
        for e in degraded_snapshot["errors"]
    )

    monkeypatch.setattr(module.platform, "processor", lambda: "")
    assert Sampler().snapshot()["cpu_model"] == "unknown"

    monkeypatch.setattr(module.platform, "system", lambda: "FreeBSD")
    monkeypatch.setattr(module.platform, "processor", lambda: "amd64")
    assert Sampler().snapshot()["cpu_model"] == "amd64"


def test_macos_real_cpu_model_replaces_platform_processor() -> None:
    import platform

    if platform.system() != "Darwin":
        pytest.skip("macOS hardware probe")

    from whyslowpc.collector import macos

    model = macos.cpu_model()
    assert isinstance(model, str) and model and model not in {"unknown", "arm", "i386"}
    assert Sampler().snapshot()["cpu_model"] == model
