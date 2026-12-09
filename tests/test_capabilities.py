from types import SimpleNamespace as NS

import pytest

from whyslowpc.collector import capabilities
from whyslowpc.core import Capability


def test_apple_static_frequency_is_verified_unsupported(monkeypatch):
    monkeypatch.setattr(capabilities.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(capabilities.psutil, "cpu_freq", lambda: NS(current=3204, max=3204),
                        raising=False)
    result = capabilities._cpu_frequency_is_dynamic()
    assert result == Capability.missing("cpu_frequency_is_dynamic", detail=result.detail)
    assert result.verified and not result.supported
    assert "static" in result.detail


def test_disk_counter_capabilities_inspect_fields(monkeypatch):
    counters = NS(read_time=1, write_time=2, read_bytes=3, write_bytes=4)
    monkeypatch.setattr(capabilities.psutil, "disk_io_counters", lambda: counters)
    assert not capabilities._disk_busy_time().supported
    assert capabilities._disk_io_time().usable


@pytest.mark.parametrize("probe", ["_cpu_frequency_is_dynamic", "_disk_busy_time", "_disk_io_time"])
def test_degenerate_none_response_is_verified_unsupported(monkeypatch, probe):
    if probe == "_cpu_frequency_is_dynamic":
        monkeypatch.setattr(capabilities.psutil, "cpu_freq", lambda: None, raising=False)
    else:
        monkeypatch.setattr(capabilities.psutil, "disk_io_counters", lambda: None)
    result = getattr(capabilities, probe)()
    assert result.verified and not result.supported


def test_absent_temperature_api_is_verified_unsupported(monkeypatch):
    monkeypatch.delattr(capabilities.psutil, "sensors_temperatures", raising=False)
    result = capabilities._cpu_temperature()
    assert result.verified and not result.supported


def test_absent_process_io_is_verified_unsupported(monkeypatch):
    monkeypatch.delattr(capabilities.psutil.Process, "io_counters", raising=False)
    result = capabilities._per_process_disk_io()
    assert result.verified and not result.supported


@pytest.mark.parametrize("probe", [
    "_cpu_frequency_is_dynamic", "_disk_busy_time", "_disk_io_time", "_per_process_disk_io",
    "_cpu_temperature", "_thermal_throttle_counter", "_thermal_speed_limit",
])
def test_probe_failure_isolated(monkeypatch, probe):
    monkeypatch.setattr(capabilities, probe, lambda: (_ for _ in ()).throw(PermissionError("denied")))
    result = capabilities.detect_capabilities()[probe.removeprefix("_")]
    assert not result.supported and not result.verified
    assert "PermissionError" in result.detail


def test_results_are_fresh_when_conditions_change(monkeypatch):
    calls = 0

    def frequency():
        nonlocal calls
        calls += 1
        return NS(current=1200, max=2400)

    monkeypatch.setattr(capabilities.psutil, "cpu_freq", frequency, raising=False)
    capabilities.detect_capabilities()
    capabilities.detect_capabilities()
    assert calls == 2


def test_optional_native_network_probe_uses_longer_timeout_and_no_shell(monkeypatch):
    seen = {}
    monkeypatch.setattr(capabilities.platform, "system", lambda: "Darwin")

    def run(args, **kwargs):
        seen.update(args=args, **kwargs)
        return NS(stdout="Safari.123,1,2\n")

    monkeypatch.setattr(capabilities.subprocess, "run", run)
    assert capabilities.probe_per_process_network().usable
    assert seen["args"] == ["nettop", "-P", "-L", "1", "-x", "-J", "bytes_in,bytes_out"]
    assert seen["timeout"] == 7
    assert "shell" not in seen


def test_default_network_capability_is_unverified_without_running_nettop(monkeypatch):
    monkeypatch.setattr(capabilities.platform, "system", lambda: "Darwin")

    def must_not_run(*args, **kwargs):
        raise AssertionError("default detector must not invoke nettop")

    monkeypatch.setattr(capabilities.subprocess, "run", must_not_run)
    result = capabilities.detect_capabilities()["per_process_network"]
    assert not result.verified and not result.supported
    assert "not probed" in result.detail


def test_results_are_immutable(monkeypatch):
    monkeypatch.setattr(capabilities.psutil, "cpu_freq", lambda: NS(current=1200, max=2400), raising=False)
    results = capabilities.detect_capabilities()
    with pytest.raises((AttributeError, TypeError)):
        results.clear()  # type: ignore[attr-defined]


def test_non_darwin_equal_frequency_is_unverified(monkeypatch):
    monkeypatch.setattr(capabilities.platform, "system", lambda: "Linux")
    monkeypatch.setattr(capabilities.psutil, "cpu_freq", lambda: NS(current=3204, max=3204), raising=False)
    result = capabilities._cpu_frequency_is_dynamic()
    assert not result.verified and not result.supported


def test_power_mode_capability_uses_current_battery_state(monkeypatch):
    monkeypatch.setattr(capabilities.psutil, "sensors_battery", lambda: NS(power_plugged=True), raising=False)
    assert capabilities._power_mode().usable


def test_macos_speed_limit_is_not_a_throttle_counter(monkeypatch):
    monkeypatch.setattr(capabilities.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(
        capabilities.subprocess,
        "run",
        lambda *args, **kwargs: NS(stdout="CPU_Speed_Limit = 75\n"),
    )
    assert not capabilities._thermal_throttle_counter().supported
    assert capabilities._thermal_speed_limit().usable


@pytest.mark.skipif(capabilities.platform.system() != "Darwin", reason="macOS hardware probe")
def test_macos_real_capabilities_are_observed_not_assumed():
    results = capabilities.detect_capabilities()
    assert results["cpu_frequency_is_dynamic"].verified
    assert not results["cpu_frequency_is_dynamic"].supported
    assert results["disk_busy_time"].verified
    assert not results["disk_busy_time"].supported
    assert results["disk_io_time"].usable
