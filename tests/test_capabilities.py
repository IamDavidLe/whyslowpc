from types import SimpleNamespace as NS

import pytest

from whyslowpc.collector import capabilities
from whyslowpc.core import Capability


@pytest.fixture(autouse=True)
def clear_capability_cache():
    capabilities.detect_capabilities.cache_clear()
    yield
    capabilities.detect_capabilities.cache_clear()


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
    "_per_process_network", "_cpu_temperature", "_thermal_throttle_counter",
])
def test_probe_failure_isolated(monkeypatch, probe):
    monkeypatch.setattr(capabilities, probe, lambda: (_ for _ in ()).throw(PermissionError("denied")))
    result = capabilities.detect_capabilities()[probe.removeprefix("_")]
    assert not result.supported and not result.verified
    assert "PermissionError" in result.detail


def test_results_are_cached(monkeypatch):
    calls = 0

    def frequency():
        nonlocal calls
        calls += 1
        return NS(current=1200, max=2400)

    monkeypatch.setattr(capabilities.psutil, "cpu_freq", frequency, raising=False)
    capabilities.detect_capabilities()
    capabilities.detect_capabilities()
    assert calls == 1


def test_native_probe_uses_timeout_and_no_shell(monkeypatch):
    seen = {}
    monkeypatch.setattr(capabilities.platform, "system", lambda: "Darwin")

    def run(args, **kwargs):
        seen.update(args=args, **kwargs)
        return NS(stdout="Safari.123,1,2\n")

    monkeypatch.setattr(capabilities.subprocess, "run", run)
    assert capabilities._per_process_network().usable
    assert seen["args"] == ["nettop", "-P", "-L", "1", "-x", "-J", "bytes_in,bytes_out"]
    assert seen["timeout"] == 2
    assert "shell" not in seen


@pytest.mark.skipif(capabilities.platform.system() != "Darwin", reason="macOS hardware probe")
def test_macos_real_capabilities_are_observed_not_assumed():
    results = capabilities.detect_capabilities()
    assert results["cpu_frequency_is_dynamic"].verified
    assert not results["cpu_frequency_is_dynamic"].supported
    assert results["disk_busy_time"].verified
    assert not results["disk_busy_time"].supported
    assert results["disk_io_time"].usable
