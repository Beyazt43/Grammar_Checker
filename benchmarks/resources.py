"""Best-effort sampling of Windows system RAM and NVIDIA device VRAM."""

import ctypes
import os
import shutil
import subprocess
from threading import Event, Thread


MIB = 1024 * 1024


class MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
        ("total_physical", ctypes.c_uint64), ("available_physical", ctypes.c_uint64),
        ("total_page", ctypes.c_uint64), ("available_page", ctypes.c_uint64),
        ("total_virtual", ctypes.c_uint64), ("available_virtual", ctypes.c_uint64),
        ("available_extended", ctypes.c_uint64),
    ]


def used_ram() -> float | None:
    if os.name != "nt":
        return None
    memory = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        return None
    return round((memory.total_physical - memory.available_physical) / MIB, 1)


class Sampler:
    def __init__(self, enabled: bool):
        self.enabled = enabled
        self.nvidia = shutil.which("nvidia-smi") if enabled else None
        self.stop = Event()
        self.thread = Thread(target=self.sample_loop, daemon=True)
        self.count = 0
        self.ram_peak = None
        self.gpu_peak = {}
        self.initial = None

    def __enter__(self):
        if self.enabled:
            self.initial = self.sample()
            self.thread.start()
        return self

    def __exit__(self, *_):
        if self.enabled:
            self.stop.set()
            self.thread.join()
            self.sample()

    def sample_loop(self):
        while not self.stop.wait(0.5):
            self.sample()

    def sample(self) -> dict:
        ram = used_ram()
        if ram is not None:
            self.ram_peak = max(self.ram_peak or ram, ram)
        gpu = {}
        if self.nvidia:
            try:
                result = subprocess.run(
                    [self.nvidia, "--query-gpu=index,memory.used", "--format=csv,noheader,nounits"],
                    check=True, capture_output=True, text=True, timeout=2,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                for line in result.stdout.splitlines():
                    index, used = (part.strip() for part in line.split(","))
                    gpu[index] = int(used)
            except (OSError, ValueError, subprocess.SubprocessError):
                gpu = {}
            for index, used in gpu.items():
                self.gpu_peak[index] = max(self.gpu_peak.get(index, 0), used)
        self.count += 1
        return {"system_ram_mib": ram, "device_vram_mib": gpu}

    def summary(self) -> dict:
        return {"enabled": self.enabled, "samples": self.count,
                "initial_with_engines_loaded": self.initial,
                "sampled_peak_system_ram_mib": self.ram_peak,
                "sampled_peak_device_vram_mib": self.gpu_peak}
