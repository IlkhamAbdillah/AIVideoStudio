"""Processor, graphics and memory use of this computer, measured only while a task runs or somebody looks."""

from __future__ import annotations

import logging
import os
import select
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from .paths import on_wsl

log = logging.getLogger("avs.load")
INTERVAL = 2
WINDOW = 300
WATCHED_FOR = 15
ANSWER_WITHIN = 30  # PowerShell starts slowly when the computer is busy
POWERSHELL = Path("/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
# Under WSL, /proc shows only the Linux machine, and a Blender on Windows would be missing. This answers one line for each line
# it receives, so it ends by itself when the app does. ProcessorUtility is the number that Task Manager shows.
# Windows counts graphics work per program and per part of the card (3D, copy, video, …). As in Task Manager, the programs are added
# up and the busiest part counts. A computer without these counters answers "-".
SCRIPT = r"""$ErrorActionPreference = 'Stop'
while ($null -ne [Console]::In.ReadLine()) {
  $c = Get-CimInstance -Query "SELECT PercentProcessorUtility FROM Win32_PerfFormattedData_Counters_ProcessorInformation WHERE Name='_Total'"
  $m = Get-CimInstance -Query 'SELECT TotalVisibleMemorySize, FreePhysicalMemory FROM Win32_OperatingSystem'
  $g = '-'
  try {
    $parts = @{}
    Get-CimInstance -Query 'SELECT Name, UtilizationPercentage FROM Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine' |
      ForEach-Object { $parts[($_.Name -replace '^pid_\d+_', '')] += $_.UtilizationPercentage }
    if ($parts.Count) { $g = ($parts.Values | Measure-Object -Maximum).Maximum }
  } catch {}
  [Console]::Out.WriteLine("$($c.PercentProcessorUtility) $($m.TotalVisibleMemorySize) $($m.FreePhysicalMemory) $g")
}"""

Reading = tuple[float, int, int, int | None]  # processor in percent, memory in use, memory in total, graphics in percent if known


class WindowsReader:
    source = "windows"

    def __init__(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "WSLENV" and not k.startswith(("ANTHROPIC_", "CLAUDE_", "AVS_"))}
        self.process = subprocess.Popen(
            [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-Command", SCRIPT], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0, cwd=POWERSHELL.parent, env=env,
        )  # fmt: skip

    def read(self) -> Reading:
        self.process.stdin.write(b"\n")
        answer, end = b"", time.monotonic() + ANSWER_WITHIN
        while not answer.endswith(b"\n"):
            ready, _, _ = select.select([self.process.stdout], [], [], max(0, end - time.monotonic()))
            part = os.read(self.process.stdout.fileno(), 4096) if ready else b""
            if not part:
                raise OSError("Windows did not answer")
            answer += part
        *numbers, gpu = answer.decode().split()
        cpu, total, free = (int(n) for n in numbers)
        return min(100, cpu), (total - free) * 1024, total * 1024, None if gpu == "-" else min(100, int(gpu))  # utility exceeds 100 when the processor boosts

    def close(self) -> None:
        self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        self.process.stdout.close()


class LinuxReader:
    source = "linux"

    def __init__(self) -> None:
        self._last = self._times()

    @staticmethod
    def _times() -> tuple[int, int]:
        """(all, idle) since the start of the computer"""
        times = [int(n) for n in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]]
        return sum(times), times[3] + times[4]

    def read(self) -> Reading | None:
        now = self._times()
        total, idle = now[0] - self._last[0], now[1] - self._last[1]
        if total <= 0:
            return None
        self._last = now
        facts = {k: int(v.split()[0]) * 1024 for k, v in (line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())}
        return max(0.0, round(100 * (1 - idle / total), 1)), facts["MemTotal"] - facts["MemAvailable"], facts["MemTotal"], None

    def close(self) -> None:
        pass


class LoadMonitor:
    def __init__(self, working: Callable[[], bool]) -> None:
        self.working = working
        self.windows = on_wsl() and POWERSHELL.is_file()
        self.source: str | None = None
        self.memory_total = 0
        self._samples: deque[dict] = deque(maxlen=WINDOW // INTERVAL + 1)
        self._watched = float("-inf")
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="load", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=10)

    def view(self) -> dict:
        self._watched = time.monotonic()
        self._wake.set()
        since = time.time() - WINDOW
        return {
            "source": self.source, "partial": self.source == "linux" and on_wsl(), "interval": INTERVAL, "window": WINDOW,
            "now": time.time(), "memory_total": self.memory_total,
            "samples": [s for s in list(self._samples) if s["at"] >= since],
        }  # fmt: skip

    def _wanted(self) -> bool:
        return self.working() or time.monotonic() - self._watched < WATCHED_FOR

    def _loop(self) -> None:
        reader = None
        windows = self.windows
        while not self._stopping.is_set():
            if not self._wanted():
                if reader:
                    reader = self._close(reader)
                windows = self.windows  # after a pause, a failure of Windows is forgotten
                self._wake.wait(timeout=INTERVAL)
                self._wake.clear()
                continue
            try:
                if reader is None:
                    reader = WindowsReader() if windows else LinuxReader()
                    self._stopping.wait(0 if windows else 0.5)  # Linux needs two moments to compare
                if reading := reader.read():
                    self._add(reader.source, reading)
            except (OSError, ValueError) as error:
                log.warning("cannot read the load of this computer (%s): %s", "Windows" if windows else "Linux", error)
                if reader:
                    reader = self._close(reader)
                if windows:
                    windows = False
                    continue
            self._stopping.wait(INTERVAL)
        if reader:
            self._close(reader)

    @staticmethod
    def _close(reader: WindowsReader | LinuxReader) -> None:
        try:
            reader.close()
        except (OSError, subprocess.SubprocessError) as error:
            log.warning("the load reader did not end: %s", error)

    def _add(self, source: str, reading: Reading) -> None:
        if source != self.source:
            self._samples.clear()  # numbers of Windows and of the Linux machine cannot be compared
        cpu, used, self.memory_total, gpu = reading
        self.source = source
        self._samples.append({"at": round(time.time(), 1), "cpu": cpu, "memory": used, "gpu": gpu})
