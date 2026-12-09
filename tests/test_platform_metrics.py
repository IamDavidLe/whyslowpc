from types import SimpleNamespace as NS

import whyslowpc.collector.platform_metrics as module
from whyslowpc.collector.platform_metrics import collect_platform_metrics
from whyslowpc.core import Capability


def test_every_platform_metric_is_explicit_when_capabilities_are_unavailable():
    metrics = collect_platform_metrics({}, collected_at="2026-12-09T00:00:00+00:00")
    assert set(metrics) == {
        "net_bytes_per_process", "thermal_throttle_events", "thermal_speed_limit_pct",
        "cpu_clock_achieved_pct", "disk_utilization_pct", "disk_queue_depth",
        "disk_throughput_bps", "disk_latency_ms",
    }
    assert all(not metric.is_available and metric.reason for metric in metrics.values())


def test_queue_depth_is_a_derived_ratio_not_a_capped_utilization(monkeypatch):
    monkeypatch.setattr(module.psutil, "disk_io_counters", lambda: NS(read_time=4000, write_time=2000))
    capability = {"disk_io_time": Capability.available("disk_io_time", detail="test counters")}
    metric = module.disk_queue_depth(capability, elapsed_s=1, previous=NS(read_time=1000, write_time=0),
                                     collected_at="2026-12-09T00:00:00+00:00")
    assert metric.require() == 5.0
    assert metric.unit == "ratio"
    assert metric.provenance == "derived"
