"""Pengukuran sumber daya seluruh container simulasi selama pengiriman dan pemrosesan order."""

import re
import subprocess
import threading


def memory_mib(usage):
    """Konversi bagian terpakai dari kolom MemUsage Docker (contoh 18MiB / 8GiB)."""
    value = usage.split("/")[0].strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([KMGT]?i?B)", value, re.I)
    if not match:
        raise ValueError(f"Satuan memori Docker tidak dikenali: {value}")
    unit = match[2].upper()
    exponent = "BKMGT".index(unit[0])
    base = 1024 if "I" in unit else 1000
    return float(match[1]) * base ** exponent / 1024**2


class ContainerMonitor:
    def __init__(self, directory, worker_count):
        self.directory = directory
        self.expected = worker_count + 4  # Gateway, dispatcher, Redis, MongoDB.
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._sample, daemon=True)
        self.samples = 0
        self.cpu_sum = self.cpu_peak = self.memory_peak = 0.0
        self.error = None

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stopped.set()
        self.thread.join()

    def _docker(self, *args):
        return subprocess.run(
            ["docker", *args], cwd=self.directory, capture_output=True, text=True,
            check=True, timeout=8,
        ).stdout.splitlines()

    def _sample(self):
        try:
            ids = self._docker("compose", "ps", "-q", "--status", "running",
                               "worker", "dispatcher", "gateway", "redis", "mongodb")
            if len(ids) != self.expected:
                raise ValueError("Jumlah container aktif berbeda dari konfigurasi.")
            while not self.stopped.is_set():
                rows = self._docker("stats", "--no-stream", "--format",
                                    "{{.CPUPerc}}|{{.MemUsage}}", *ids)
                if self.stopped.is_set():
                    break
                if len(rows) != len(ids):
                    raise ValueError("Sampel hanya mencakup sebagian container.")
                cpu = memory = 0.0
                for row in rows:
                    percent, usage = row.split("|")
                    cpu += float(percent.removesuffix("%"))
                    memory += memory_mib(usage)
                self.samples += 1
                self.cpu_sum += cpu
                self.cpu_peak = max(self.cpu_peak, cpu)
                self.memory_peak = max(self.memory_peak, memory)
                self.stopped.wait(1)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            self.error = str(exc)

    def summary(self):
        return {
            "samples": self.samples,
            "cpu_mean_pct": self.cpu_sum / self.samples if self.samples else None,
            "cpu_peak_pct": self.cpu_peak if self.samples else None,
            "memory_peak_mib": self.memory_peak if self.samples else None,
            "note": self.error or (None if self.samples else "Belum ada sampel dalam durasi simulasi."),
        }
