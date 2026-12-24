"""What this machine can actually do, and the settings that follow from it.

The directive asks for the system to run on ordinary hardware and to choose its settings rather
than assume a workstation. So this reads the machine, states what it found, and derives a render
setting from it with the rule written down. When a probe fails, the answer says the probe failed
- it does not fill in a plausible number.
"""
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional


@dataclass
class Machine:
    cpu_count: int
    memory_gb: float
    gpu: str = ""
    gpu_source: str = ""
    notes: list = field(default_factory=list)

    def as_record(self) -> Dict[str, object]:
        return {"cpu_count": self.cpu_count, "memory_gb": self.memory_gb,
                "gpu": self.gpu, "gpu_source": self.gpu_source, "notes": list(self.notes)}


def _cpu_count() -> int:
    try:
        return len(os.sched_getaffinity(0))  # type: ignore[attr-defined]
    except AttributeError:
        return os.cpu_count() or 1


def _memory_gb() -> float:
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    return round(int(line.split()[1]) / (1024 * 1024), 2)
    except OSError:
        pass
    return 0.0


def _gpu() -> tuple:
    """The GPU, from the first tool that answers - and which tool answered."""
    if shutil.which("nvidia-smi"):
        try:
            completed = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=10)
            if completed.returncode == 0 and completed.stdout.strip():
                return completed.stdout.strip().splitlines()[0], "nvidia-smi"
        except (subprocess.SubprocessError, OSError):
            pass
    return "", "no GPU probe answered"


def detect(cpu: Optional[Callable[[], int]] = None,
           memory: Optional[Callable[[], float]] = None,
           gpu: Optional[Callable[[], tuple]] = None) -> Machine:
    cpu_count = (cpu or _cpu_count)()
    memory_gb = (memory or _memory_gb)()
    name, source = (gpu or _gpu)()
    notes = []
    if memory_gb <= 0:
        notes.append("memory could not be read: /proc/meminfo is not there")
    if not name:
        notes.append("no GPU was detected, so rendering is CPU-only here")
    return Machine(cpu_count=cpu_count, memory_gb=memory_gb, gpu=name,
                   gpu_source=source, notes=notes)


def render_settings(machine: Machine, asset_triangles: int = 0) -> Dict[str, object]:
    """Settings derived from the machine, with the rule that produced each one.

    The rules are deliberately conservative and stated: Cycles on the CPU unless a GPU was
    detected, samples scaled by the core count, and a resolution that does not grow past what
    an ordinary machine can render in a reasonable time.
    """
    samples = 32
    if machine.cpu_count >= 8:
        samples = 64
    if machine.cpu_count <= 2:
        samples = 16
    engine = "CYCLES"
    reason = "no GPU detected: Cycles on the CPU, which needs no display"
    if machine.gpu:
        engine = "BLENDER_EEVEE_NEXT"
        reason = "a GPU was detected (%s), so EEVEE Next is available" % (machine.gpu,)
    resolution = [640, 480]
    if machine.memory_gb >= 32 and asset_triangles and asset_triangles > 1_000_000:
        resolution = [1280, 720]
    return {"engine": engine, "samples": samples, "resolution": resolution,
            "reason": reason,
            "rules": {"samples": "16 below 3 cores, 32 normally, 64 from 8 cores",
                      "engine": "Cycles unless a GPU answered a probe",
                      "resolution": "640x480, or 1280x720 only with 32 GB and a million+ "
                                    "triangles"}}
