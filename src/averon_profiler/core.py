"""Profiling session shared by every decorator: the ``profiled`` context manager."""

from __future__ import annotations

import contextlib
import cProfile
import io
import logging
import os
import pstats
import sys
import threading
import time
import tracemalloc
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from types import TracebackType
from typing import TextIO, TypeAlias

__all__ = [
    "ENV_DISABLED",
    "Output",
    "ProfileResult",
    "format_bytes",
    "format_duration",
    "is_disabled",
    "profiled",
]

#: Environment variable that disables every profiler when set to 1/true/yes/on.
ENV_DISABLED = "AVERON_PROFILER_DISABLED"

#: Where reports go: ``None`` (stdout), a text stream, a ``logging.Logger``
#: (logged at INFO level) or any callable taking the report as a string.
Output: TypeAlias = TextIO | logging.Logger | Callable[[str], object] | None

SortKey: TypeAlias = str | pstats.SortKey

# cProfile cannot run two profilers at once (Python >= 3.12), so only one
# session is active in the process at a time.
_session_lock = threading.Lock()

# Allocations made by tracemalloc, this package or the import machinery are
# noise in the "top allocations" list.
_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
_ALLOCATION_FILTERS = [
    tracemalloc.Filter(False, tracemalloc.__file__),
    tracemalloc.Filter(False, os.path.join(_PACKAGE_DIR, "*")),
    tracemalloc.Filter(False, contextlib.__file__),
    tracemalloc.Filter(False, "<frozen abc>"),
    tracemalloc.Filter(False, "<frozen importlib._bootstrap>"),
    tracemalloc.Filter(False, "<frozen importlib._bootstrap_external>"),
    tracemalloc.Filter(False, "<unknown>"),
]


def is_disabled() -> bool:
    """Whether profiling is disabled by the ``AVERON_PROFILER_DISABLED`` variable."""
    value = os.environ.get(ENV_DISABLED, "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def format_bytes(size: float) -> str:
    """Format a number of bytes with a binary unit: ``1536`` -> ``"1.50 KiB"``."""
    sign = "-" if size < 0 else ""
    value = abs(float(size))
    if value < 1024:
        return f"{sign}{value:.0f} B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        value /= 1024
        if value < 1024 or unit == "TiB":
            break
    return f"{sign}{value:.2f} {unit}"


def format_duration(seconds: float) -> str:
    """Format a duration: ``0.0123`` -> ``"12.30 ms"``."""
    if seconds < 1e-3:
        return f"{seconds * 1e6:.2f} µs"
    if seconds < 1:
        return f"{seconds * 1e3:.2f} ms"
    return f"{seconds:.3f} s"


@dataclass
class ProfileResult:
    """What a profiling session measured.

    ``active`` is False when the block ran unprofiled: profiling disabled, or
    another session (or another profiler) already active. Memory figures are
    in bytes, relative to the start of the block, and only filled with
    ``memory=True``.
    """

    name: str
    active: bool = False
    elapsed: float = 0.0
    stats: pstats.Stats | None = None
    memory: bool = False
    baseline: int = 0
    current: int = 0
    peak: int = 0
    top_allocations: list[tracemalloc.StatisticDiff] = field(default_factory=list)
    report: str = ""


def emit(output: Output, text: str) -> None:
    """Send ``text`` to ``output`` (see ``Output``)."""
    if output is None:
        print(text, file=sys.stdout)
    elif isinstance(output, logging.Logger):
        output.info(text)
    elif hasattr(output, "write"):
        output.write(text + "\n")
    elif callable(output):
        output(text)
    else:
        raise TypeError(f"Unsupported output: {output!r}")


def _is_internal(func: tuple[str, int, str]) -> bool:
    filename, _, funcname = func
    if filename == "~":
        return funcname == "<method 'disable' of '_lsprof.Profiler' objects>"
    return os.path.dirname(os.path.abspath(filename)) == _PACKAGE_DIR


def _strip_internal_frames(stats: pstats.Stats) -> None:
    """Remove this package's own frames from the stats, and recount totals."""
    table = stats.stats  # type: ignore[attr-defined]
    for func in [f for f in table if _is_internal(f)]:
        del table[func]
    for *_, callers in table.values():
        for caller in [c for c in callers if _is_internal(c)]:
            del callers[caller]
    stats.total_calls = sum(v[1] for v in table.values())  # type: ignore[attr-defined]
    stats.prim_calls = sum(v[0] for v in table.values())  # type: ignore[attr-defined]
    stats.total_tt = sum(v[2] for v in table.values())  # type: ignore[attr-defined]


def _format_report(
    result: ProfileResult,
    profile: cProfile.Profile,
    sort: SortKey,
    limit: int | float | None,
    pattern: str | None,
) -> str:
    lines = [f"=== Profile of {result.name} ===", ""]
    lines.append(f"Wall time: {format_duration(result.elapsed)}")
    if result.memory:
        lines.append(
            f"Memory: peak {format_bytes(result.peak)}, "
            f"still allocated at the end {format_bytes(result.current)}"
        )
        if result.top_allocations:
            lines.append("")
            lines.append("Top allocations still held at the end, by line:")
            for stat in result.top_allocations:
                frame = stat.traceback[0]
                lines.append(
                    f"  {frame.filename}:{frame.lineno}: "
                    f"{format_bytes(stat.size_diff)} in {stat.count_diff} blocks"
                )

    stream = io.StringIO()
    stats = pstats.Stats(profile, stream=stream)
    _strip_internal_frames(stats)
    stats.sort_stats(sort)
    restrictions: list[int | float | str] = []
    if pattern is not None:
        restrictions.append(pattern)
    if limit is not None:
        restrictions.append(limit)
    stats.print_stats(*restrictions)
    result.stats = stats
    lines.append(stream.getvalue().rstrip())
    return "\n".join(lines)


class profiled:  # noqa: N801 - used like a function: ``with profiled(...)``
    """Profile the enclosed block and report when it ends, even if it raises.

    ::

        with profiled("load data", memory=True) as result:
            load()
        print(result.peak)

    - ``sort``: pstats sort key (``"cumulative"``, ``"tottime"``, ``"calls"``...).
    - ``limit``: number of lines of the report (int), fraction of them
      (float between 0 and 1), or ``None`` for all.
    - ``pattern``: regex the function lines must match (e.g. your package name).
    - ``memory``: also measure memory with tracemalloc. Slows the code down a
      lot, so timings are pessimistic in this mode.
    - ``top_allocations``: with ``memory``, number of source lines holding the
      most memory at the end of the block to list (0 to skip).
    - ``output``: where the report goes, see ``Output``. Default: stdout.
    - ``dump``: file to save the profile to, for snakeviz, tuna...
    - ``enabled``: force profiling on or off. Default: on, unless the
      ``AVERON_PROFILER_DISABLED`` environment variable is set.

    Only one session runs at a time: a block entered while another session
    is active (recursion, nested decorated calls, concurrent coroutines, other
    threads, an external profiler) runs unprofiled, with ``result.active``
    False and no report. An instance can be entered once.
    """

    def __init__(
        self,
        name: str = "block",
        *,
        sort: SortKey = "cumulative",
        limit: int | float | None = 30,
        pattern: str | None = None,
        memory: bool = False,
        top_allocations: int = 10,
        output: Output = None,
        dump: str | os.PathLike[str] | None = None,
        enabled: bool | None = None,
    ) -> None:
        self.result = ProfileResult(name=name, memory=memory)
        self._sort = sort
        self._limit = limit
        self._pattern = pattern
        self._top_allocations = top_allocations
        self._output = output
        self._dump = dump
        self._enabled = enabled
        self._locked = False
        self._started_tracemalloc = False
        self._before: tracemalloc.Snapshot | None = None
        self._profile: cProfile.Profile | None = None
        self._start = 0.0

    def __enter__(self) -> ProfileResult:
        result = self.result
        enabled = self._enabled
        if enabled is None:
            enabled = not is_disabled()
        if not enabled or not _session_lock.acquire(blocking=False):
            return result
        self._locked = True

        if result.memory:
            if tracemalloc.is_tracing():
                tracemalloc.reset_peak()
            else:
                tracemalloc.start()
                self._started_tracemalloc = True
            if self._top_allocations > 0:
                self._before = tracemalloc.take_snapshot().filter_traces(
                    _ALLOCATION_FILTERS
                )
            result.baseline, _ = tracemalloc.get_traced_memory()

        profile = cProfile.Profile()
        # Read the clock before enabling, so that it is not in the report.
        self._start = time.perf_counter()
        try:
            profile.enable()
        except ValueError:
            # Another profiler (e.g. `python -m cProfile`) is already active.
            self._release()
            return result

        self._profile = profile
        result.active = True
        return result

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        profile = self._profile
        if profile is None:
            return
        profile.disable()
        result = self.result
        result.elapsed = time.perf_counter() - self._start
        try:
            if result.memory:
                current, peak = tracemalloc.get_traced_memory()
                result.current = current - result.baseline
                result.peak = peak - result.baseline
                if self._before is not None:
                    after = tracemalloc.take_snapshot().filter_traces(
                        _ALLOCATION_FILTERS
                    )
                    diffs = after.compare_to(self._before, "lineno")
                    positive = [d for d in diffs if d.size_diff > 0]
                    result.top_allocations = positive[: self._top_allocations]
                    self._before = None
        finally:
            self._release()

        # Never let reporting hide the block's own exception.
        try:
            result.report = _format_report(
                result, profile, self._sort, self._limit, self._pattern
            )
            if self._dump is not None and result.stats is not None:
                result.stats.dump_stats(self._dump)
            emit(self._output, result.report)
        except Exception as error:
            warnings.warn(
                f"Could not report profile of {result.name}: {error!r}",
                RuntimeWarning,
                stacklevel=2,
            )

    def _release(self) -> None:
        if self._started_tracemalloc:
            tracemalloc.stop()
            self._started_tracemalloc = False
        if self._locked:
            self._locked = False
            _session_lock.release()
