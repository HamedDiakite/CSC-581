"""CloudFlow metrics-collector sidecar.

Runs in the same pod as the classifier. On every Prometheus scrape of
:9090/metrics it reads the classifier's loopback stats endpoint
(http://localhost:8080/stats, reachable because containers in a pod share a
network namespace) and converts the JSON into Prometheus metrics. It also adds
its own overhead measurement (time spent polling the classifier).
"""
import json
import logging
import os
import time
import urllib.request

from prometheus_client import start_http_server
from prometheus_client.core import (
    REGISTRY,
    CounterMetricFamily,
    GaugeMetricFamily,
    HistogramMetricFamily,
)

STATS_URL = os.getenv("STATS_URL", "http://localhost:8080/stats")
METRICS_PORT = int(os.getenv("METRICS_PORT", "9090"))
POLL_TIMEOUT = float(os.getenv("POLL_TIMEOUT", "2"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s metrics-collector %(message)s")
log = logging.getLogger(__name__)


def fetch_stats() -> tuple[dict | None, float]:
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(STATS_URL, timeout=POLL_TIMEOUT) as resp:
            data = json.loads(resp.read().decode())
    except Exception as exc:  # classifier not up yet, or restarting
        log.warning("poll failed: %s", exc)
        data = None
    return data, (time.perf_counter() - started) * 1000


class ClassifierCollector:
    def collect(self):
        data, poll_ms = fetch_stats()
        up = GaugeMetricFamily("cloudflow_classifier_up", "1 if the classifier stats endpoint answered")
        up.add_metric([], 1 if data else 0)
        yield up
        overhead = GaugeMetricFamily("cloudflow_sidecar_poll_ms", "Time the sidecar spent polling the classifier (ms)")
        overhead.add_metric([], round(poll_ms, 3))
        yield overhead
        if not data:
            return

        labels = ["pod", "node", "model"]
        values = [data.get("pod", ""), data.get("node", ""), data.get("model", "")]

        def counter(name, doc, key):
            c = CounterMetricFamily(name, doc, labels=labels)
            c.add_metric(values, data.get(key, 0))
            return c

        yield counter("cloudflow_inference_requests", "Classification requests served", "requests_total")
        yield counter("cloudflow_inference_errors", "Classification requests rejected", "errors_total")
        yield counter("cloudflow_storage_failures", "Results that could not be persisted", "storage_failures_total")

        last = GaugeMetricFamily("cloudflow_inference_last_latency_ms", "Latency of the most recent request (ms)", labels=labels)
        last.add_metric(values, data.get("last_latency_ms", 0))
        yield last
        uptime = GaugeMetricFamily("cloudflow_classifier_uptime_seconds", "Classifier process uptime", labels=labels)
        uptime.add_metric(values, data.get("uptime_seconds", 0))
        yield uptime

        # Classifier keeps cumulative bucket counts in ms; expose a standard histogram.
        buckets = sorted(((float(k), v) for k, v in data.get("latency_ms_buckets", {}).items()))
        hist = HistogramMetricFamily("cloudflow_inference_latency_ms", "Inference latency (ms)", labels=labels)
        hist.add_metric(
            values,
            buckets=[(str(b), v) for b, v in buckets] + [("+Inf", data.get("requests_total", 0))],
            sum_value=data.get("latency_ms_sum", 0.0),
        )
        yield hist


def main() -> None:
    REGISTRY.register(ClassifierCollector())
    start_http_server(METRICS_PORT)
    log.info("serving /metrics on :%d, polling %s", METRICS_PORT, STATS_URL)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
