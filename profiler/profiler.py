"""profiler: decorators to profile functions.

Decorators:

- ``profile``: CPU profile (cProfile) of a synchronous function.
- ``profile_async``: CPU profile of a coroutine function.
- ``profile_with_memory``: CPU profile plus current/peak memory (tracemalloc).
- ``profile_with_memory_graph``: same as ``profile_with_memory``, plus a graph
  of memory usage over time (requires the ``plot`` extra: matplotlib).

Only one profiling session can be active at a time in the process (cProfile
cannot run two profilers at once since Python 3.12). When a decorated function
is called while a session is already active (recursion, a decorated function
calling another one, concurrent coroutines, another thread, or an external
profiler), it runs normally without starting a second session: its calls are
then part of the outer session's report, if any.
"""

import cProfile
import functools
import io
import pstats
import threading
import time
import tracemalloc
import warnings
from contextlib import contextmanager

# Guards the single profiling session allowed in the process.
_session_lock = threading.Lock()


def _print_stats(pr, limit=None):
    s = io.StringIO()
    ps = pstats.Stats(pr, stream=s).sort_stats(pstats.SortKey.CUMULATIVE)
    if limit is None:
        ps.print_stats()
    else:
        ps.print_stats(limit)
    print(s.getvalue())


class _Session:
    """State of a profiling session, as seen by the decorated call."""

    def __init__(self):
        self.active = False  # False: the call runs unprofiled
        self.baseline = 0  # traced memory (bytes) at the start of the call
        self.current = 0  # traced memory at the end, relative to baseline
        self.peak = 0  # peak traced memory during the call, relative to baseline


@contextmanager
def _profiling_session(label, *, memory=False, limit=None):
    """Profile the enclosed block, printing the report even if it raises.

    Yields a ``_Session`` whose ``active`` attribute is False when the block
    runs unprofiled because another session (or another profiler) is active.
    """
    session = _Session()
    if not _session_lock.acquire(blocking=False):
        yield session
        return

    try:
        pr = cProfile.Profile()
        try:
            pr.enable()
        except ValueError:
            # Another profiler (e.g. `python -m cProfile`) is already active.
            yield session
            return

        session.active = True
        print(f"Profiling {label}...")
        started_tracemalloc = False
        if memory:
            if tracemalloc.is_tracing():
                tracemalloc.reset_peak()
            else:
                tracemalloc.start()
                started_tracemalloc = True
            session.baseline, _ = tracemalloc.get_traced_memory()

        try:
            yield session
        finally:
            pr.disable()
            if memory:
                current, peak = tracemalloc.get_traced_memory()
                session.current = current - session.baseline
                session.peak = peak - session.baseline
                if started_tracemalloc:
                    tracemalloc.stop()
            _print_stats(pr, limit)
            if memory:
                print(f"Current memory usage: {session.current / 1024:.2f} KB")
                print(f"Peak memory usage: {session.peak / 1024:.2f} KB")
    finally:
        _session_lock.release()


def profile(fnc):
    """Profile a synchronous function with cProfile.

    Prints the 100 first lines of the report, sorted by cumulative time.
    """

    @functools.wraps(fnc)
    def inner(*args, **kwargs):
        with _profiling_session(fnc.__name__, limit=100):
            return fnc(*args, **kwargs)

    return inner


def profile_async(fnc):
    """Profile a coroutine function with cProfile.

    Note: the profiler stays enabled while the coroutine awaits, so the report
    also includes whatever else the event loop runs in the meantime.
    """

    @functools.wraps(fnc)
    async def inner(*args, **kwargs):
        with _profiling_session(f"asynchronous {fnc.__name__}"):
            return await fnc(*args, **kwargs)

    return inner


def profile_with_memory(fnc):
    """Profile a function with cProfile and report its memory usage.

    "Current" is the memory still allocated when the function returns
    (including its return value), "peak" the maximum reached during the call,
    both relative to the start of the call. Note that tracemalloc slows the
    code down a lot, so timings are pessimistic in this mode.
    """

    @functools.wraps(fnc)
    def inner(*args, **kwargs):
        with _profiling_session(f"with memory {fnc.__name__}", memory=True):
            return fnc(*args, **kwargs)

    return inner


def _check_matplotlib():
    try:
        import matplotlib  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            "profile_with_memory_graph needs matplotlib: "
            "install it with `pip install matplotlib` "
            "or install this package with the `plot` extra."
        ) from exc


def _plot_memory(name, times, samples, peak_kb, output, show):
    title = f"Memory allocation over time: {name} (peak {peak_kb:.0f} KB)"
    if show:
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots()
    else:
        # No pyplot: no GUI backend, no global state, works headless.
        from matplotlib.figure import Figure

        fig = Figure()
        ax = fig.subplots()

    ax.plot(times, samples)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Memory usage (KB)")
    ax.set_title(title)
    ax.grid(True)

    if output is not None:
        fig.savefig(output)
        print(f"Memory graph saved to {output}")
    if show:
        plt.show()
        plt.close(fig)


def profile_with_memory_graph(fnc=None, *, output=None, show=False, interval=0.01):
    """Like ``profile_with_memory``, plus a graph of memory usage over time.

    Usable as ``@profile_with_memory_graph`` or with options:
    ``@profile_with_memory_graph(output="mem.png", show=True, interval=0.01)``.

    - ``output``: image file to save the graph to. Defaults to
      ``<function name>_memory.png`` in the current directory, unless
      ``show`` is True.
    - ``show``: open the graph in a window (blocks until it is closed).
    - ``interval``: sampling interval in seconds.

    Memory is sampled by a background thread, so short spikes can be missed;
    the reported peak, however, is exact.
    """

    def decorator(fnc):
        _check_matplotlib()
        path = output
        if path is None and not show:
            path = f"{fnc.__name__}_memory.png"

        @functools.wraps(fnc)
        def inner(*args, **kwargs):
            memory_samples = []
            time_samples = []
            stop_event = threading.Event()
            session = None

            try:
                with _profiling_session(
                    f"with memory {fnc.__name__}", memory=True
                ) as session:
                    if not session.active:
                        return fnc(*args, **kwargs)

                    start_time = time.perf_counter()

                    def sample_memory():
                        while not stop_event.is_set():
                            current, _ = tracemalloc.get_traced_memory()
                            memory_samples.append(
                                (current - session.baseline) / 1024  # KB
                            )
                            time_samples.append(time.perf_counter() - start_time)
                            stop_event.wait(interval)

                    sampler = threading.Thread(target=sample_memory, daemon=True)
                    sampler.start()
                    try:
                        return fnc(*args, **kwargs)
                    finally:
                        stop_event.set()
                        sampler.join()
            finally:
                # After the session has printed its report, even if fnc raised.
                if session is not None and session.active:
                    try:
                        _plot_memory(
                            fnc.__name__,
                            time_samples,
                            memory_samples,
                            session.peak / 1024,
                            path,
                            show,
                        )
                    except Exception as exc:  # never hide fnc's own result
                        warnings.warn(
                            f"Could not plot the memory graph: {exc!r}",
                            RuntimeWarning,
                            stacklevel=2,
                        )

        return inner

    if fnc is not None:
        return decorator(fnc)
    return decorator
