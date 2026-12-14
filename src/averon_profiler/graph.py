"""Memory-over-time sampling and graph (needs matplotlib, the ``plot`` extra)."""

from __future__ import annotations

import os
import threading
import time
import tracemalloc

from .core import format_bytes

__all__ = ["MemorySampler", "check_matplotlib", "plot_memory"]


def check_matplotlib() -> None:
    """Raise a helpful ImportError if matplotlib is missing."""
    try:
        import matplotlib  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            "The memory graph needs matplotlib: install it with "
            '`pip install "averon-profiler[plot]"` or `pip install matplotlib`.'
        ) from exc


class MemorySampler:
    """Background thread recording tracemalloc's traced memory over time.

    Samples are in bytes, relative to ``baseline``. Being a thread, it needs
    the GIL to run: spikes shorter than ``interval`` can be missed.
    """

    def __init__(self, interval: float = 0.01) -> None:
        self.interval = interval
        self.times: list[float] = []
        self.samples: list[int] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, baseline: int = 0) -> None:
        start_time = time.perf_counter()

        def run() -> None:
            while not self._stop.is_set():
                current, _ = tracemalloc.get_traced_memory()
                self.samples.append(current - baseline)
                self.times.append(time.perf_counter() - start_time)
                self._stop.wait(self.interval)

        self._thread = threading.Thread(
            target=run, name="averon-profiler-memory-sampler", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()


def _scale(max_bytes: float) -> tuple[float, str]:
    for divisor, unit in ((1024**3, "GiB"), (1024**2, "MiB"), (1024, "KiB")):
        if max_bytes >= divisor:
            return divisor, unit
    return 1, "B"


def plot_memory(
    name: str,
    times: list[float],
    samples: list[int],
    peak: int,
    output: str | os.PathLike[str] | None,
    show: bool,
) -> None:
    """Draw memory over time; save it to ``output`` and/or show it in a window."""
    divisor, unit = _scale(max([peak, *samples], default=0))
    if show:
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots()
    else:
        # No pyplot: no GUI backend, no global state, works headless.
        from matplotlib.figure import Figure

        fig = Figure()
        ax = fig.subplots()

    ax.plot(times, [s / divisor for s in samples])
    ax.axhline(peak / divisor, color="tab:red", linestyle="--", linewidth=1)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel(f"Memory ({unit})")
    ax.set_title(f"Memory over time: {name} (peak {format_bytes(peak)})")
    ax.grid(True)

    if output is not None:
        fig.savefig(output)
    if show:
        plt.show()
        plt.close(fig)
