import asyncio
import contextlib
import importlib.util
import inspect
import io
import logging
import os
import pstats
import random
import string
import tempfile
import threading
import time
import tracemalloc
import unittest
from unittest import mock

from averon_profiler import (
    ENV_DISABLED,
    format_bytes,
    format_duration,
    profile,
    profile_async,
    profile_with_memory,
    profile_with_memory_graph,
    profiled,
)

HAS_MATPLOTLIB = importlib.util.find_spec("matplotlib") is not None
needs_matplotlib = unittest.skipUnless(HAS_MATPLOTLIB, "matplotlib not installed")


def run_quiet(fnc, *args, **kwargs):
    """Call fnc, returning (result, captured stdout)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = fnc(*args, **kwargs)
    return result, out.getvalue()


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        os.chdir(self.tmp)  # default graph files land here
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(ENV_DISABLED, None)

    def tearDown(self):
        os.chdir(self._cwd)
        self._tmp.cleanup()


class TestProfile(TempDirTestCase):
    def test_sync(self):
        @profile
        def simple_add(a, b):
            return a + b

        result, out = run_quiet(simple_add, 1, 2)
        self.assertEqual(result, 3)
        self.assertIn("Profile of TestProfile.test_sync.<locals>.simple_add", out)
        self.assertIn("Wall time:", out)
        self.assertIn("function calls", out)
        self.assertNotIn("Memory:", out)

    def test_async_detected(self):
        @profile
        async def async_add(a, b):
            await asyncio.sleep(0)
            return a + b

        self.assertTrue(inspect.iscoroutinefunction(async_add))
        result, out = run_quiet(asyncio.run, async_add(1, 2))
        self.assertEqual(result, 3)
        self.assertIn("async_add", out)

    def test_metadata_preserved(self):
        def documented(a, b=1):
            """Docstring."""
            return a + b

        for decorator in (
            profile,
            profile(memory=True),
            profile_with_memory,
            profile_with_memory_graph if HAS_MATPLOTLIB else profile,
        ):
            wrapped = decorator(documented)
            self.assertEqual(wrapped.__name__, "documented")
            self.assertEqual(wrapped.__doc__, "Docstring.")
            self.assertIs(wrapped.__wrapped__, documented)

    def test_internal_frames_hidden(self):
        @profile(limit=None)
        def work():
            return sorted(range(100))

        _, out = run_quiet(work)
        self.assertIn("(work)", out)
        self.assertIn("sorted", out)
        for noise in ("averon_profiler", "contextlib", "_lsprof", "perf_counter"):
            self.assertNotIn(noise, out)

    def test_sort_limit_pattern(self):
        def helper():
            return sum(range(1000))

        @profile(sort="calls", limit=1, pattern="helper|work")
        def work():
            return [helper() for _ in range(3)]

        _, out = run_quiet(work)
        self.assertIn("Ordered by: call count", out)
        self.assertIn("(helper)", out)
        self.assertNotIn("(work)", out)  # cut by limit=1 after the pattern

    def test_memory(self):
        @profile(memory=True, top_allocations=3)
        def allocate():
            return [str(i) for i in range(50_000)]

        result, out = run_quiet(allocate)
        self.assertEqual(len(result), 50_000)
        self.assertIn("Memory: peak", out)
        self.assertIn("Top allocations still held at the end, by line:", out)
        self.assertIn(f"{__file__}:", out)
        self.assertFalse(tracemalloc.is_tracing())

    def test_memory_without_top_allocations(self):
        @profile(memory=True, top_allocations=0)
        def allocate():
            return [0] * 1000

        _, out = run_quiet(allocate)
        self.assertIn("Memory: peak", out)
        self.assertNotIn("Top allocations", out)

    def test_output_stream(self):
        stream = io.StringIO()

        @profile(output=stream)
        def work():
            return 1

        _, out = run_quiet(work)
        self.assertEqual(out, "")
        self.assertIn("Profile of", stream.getvalue())

    def test_output_logger(self):
        logger = logging.getLogger("averon_profiler.tests")

        @profile(output=logger)
        def work():
            return 1

        with self.assertLogs(logger, level="INFO") as logs:
            work()
        self.assertIn("Profile of", logs.output[0])

    def test_output_callable(self):
        reports = []

        @profile(output=reports.append)
        def work():
            return 1

        work()
        self.assertEqual(len(reports), 1)
        self.assertIn("Profile of", reports[0])

    def test_dump(self):
        path = os.path.join(self.tmp, "work.prof")

        @profile(dump=path)
        def work():
            return sorted(range(100))

        run_quiet(work)
        stats = pstats.Stats(path)
        self.assertTrue(any(func[2] == "work" for func in stats.stats))

    def test_reporting_error_does_not_hide_result(self):
        def broken_output(text):
            raise OSError("disk full")

        @profile(output=broken_output)
        def work():
            return 42

        with self.assertWarns(RuntimeWarning):
            self.assertEqual(work(), 42)

    def test_shortcuts(self):
        @profile_async
        async def coro():
            return 1

        @profile_with_memory
        def allocate():
            return [0] * 1000

        self.assertEqual(run_quiet(asyncio.run, coro())[0], 1)
        _, out = run_quiet(allocate)
        self.assertIn("Memory: peak", out)


class TestDisabling(TempDirTestCase):
    def test_disabled_at_decoration_returns_function_unchanged(self):
        def work():
            return 1

        os.environ[ENV_DISABLED] = "1"
        self.assertIs(profile(work), work)
        self.assertIs(profile(memory=True)(work), work)

    def test_enabled_false(self):
        def work():
            return 1

        self.assertIs(profile(enabled=False)(work), work)

    def test_enabled_true_overrides_environment(self):
        os.environ[ENV_DISABLED] = "true"

        @profile(enabled=True)
        def work():
            return 1

        _, out = run_quiet(work)
        self.assertIn("Profile of", out)

    def test_disabled_at_call_time(self):
        @profile
        def work():
            return 1

        os.environ[ENV_DISABLED] = "yes"
        result, out = run_quiet(work)
        self.assertEqual(result, 1)
        self.assertEqual(out, "")

    def test_other_values_do_not_disable(self):
        os.environ[ENV_DISABLED] = "0"

        @profile
        def work():
            return 1

        _, out = run_quiet(work)
        self.assertIn("Profile of", out)


class TestProfiled(TempDirTestCase):
    def test_block(self):
        def block():
            with profiled("parse", memory=True) as result:
                data = [0] * 100_000
            return result, data

        (result, _), out = run_quiet(block)
        self.assertTrue(result.active)
        self.assertIn("Profile of parse", out)
        self.assertEqual(result.report, out.rstrip("\n"))
        self.assertGreater(result.peak, 100_000 * 8 * 0.9)
        self.assertGreater(result.elapsed, 0)
        self.assertIsNotNone(result.stats)

    def test_disabled(self):
        with profiled("block", enabled=False) as result:
            pass
        self.assertFalse(result.active)
        self.assertEqual(result.report, "")

    def test_nested_block_inactive(self):
        def block():
            with profiled("outer") as outer, profiled("inner") as inner:
                pass
            return outer, inner

        (outer, inner), out = run_quiet(block)
        self.assertTrue(outer.active)
        self.assertFalse(inner.active)
        self.assertEqual(out.count("Profile of"), 1)


class TestRegressions(TempDirTestCase):
    """Problems B3 to B6 of the audit report."""

    def test_exception_propagates_and_profiler_is_released(self):
        decorators = [profile, profile_with_memory]
        if HAS_MATPLOTLIB:
            decorators.append(profile_with_memory_graph)
        for decorator in decorators:

            @decorator
            def boom():
                raise RuntimeError("boom")

            @decorator
            def ok():
                return 42

            with self.subTest(decorator=decorator.__name__):
                with self.assertRaises(RuntimeError):
                    run_quiet(boom)
                result, out = run_quiet(ok)
                self.assertEqual(result, 42)
                self.assertIn("Profile of", out)

    def test_report_printed_on_exception(self):
        @profile
        def boom():
            raise RuntimeError("boom")

        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(RuntimeError):
            boom()
        self.assertIn("function calls", out.getvalue())

    def test_recursion(self):
        @profile
        def fact(n):
            return 1 if n <= 1 else n * fact(n - 1)

        result, out = run_quiet(fact, 5)
        self.assertEqual(result, 120)
        self.assertEqual(out.count("Profile of"), 1)

    def test_nested_decorated_calls(self):
        @profile(memory=True)
        def inner():
            return tracemalloc.is_tracing()

        @profile(memory=True)
        def outer():
            return inner() and tracemalloc.is_tracing()

        result, _ = run_quiet(outer)
        self.assertTrue(result)
        self.assertFalse(tracemalloc.is_tracing())

    def test_tracemalloc_left_running_if_already_started(self):
        @profile(memory=True)
        def allocate():
            return [0] * 1000

        tracemalloc.start()
        try:
            run_quiet(allocate)
            self.assertTrue(tracemalloc.is_tracing())
        finally:
            tracemalloc.stop()

    def test_concurrent_coroutines(self):
        @profile
        async def wait(value):
            await asyncio.sleep(0.01)
            return value

        async def main():
            return await asyncio.gather(wait(1), wait(2))

        result, out = run_quiet(asyncio.run, main())
        self.assertEqual(result, [1, 2])
        self.assertEqual(out.count("Profile of"), 1)

    @needs_matplotlib
    def test_graph_thread_stopped_after_exception(self):
        @profile(graph=True)
        def boom():
            raise RuntimeError("boom")

        before = set(threading.enumerate())
        with self.assertRaises(RuntimeError):
            run_quiet(boom)
        self.assertEqual(set(threading.enumerate()) - before, set())
        self.assertFalse(tracemalloc.is_tracing())


@needs_matplotlib
class TestGraph(TempDirTestCase):
    def test_default_path(self):
        @profile(graph=True)
        def complex_memory_function(iterations=3, base_size=20_000):
            """Progressive growth, temporary spikes and garbage creation."""
            rng = random.Random(0)
            results = []
            for i in range(iterations):
                data = [rng.random() for _ in range(base_size * (i + 1))]
                results.append(sum(data[:1000]))
                time.sleep(0.02)
                spike = [[rng.randint(0, 1000) for _ in range(100)] for _ in range(500)]
                time.sleep(0.02)
                del spike
                text = "".join(rng.choices(string.ascii_lowercase, k=2000))
                results.append(len(text))
            return len(results)

        result, out = run_quiet(complex_memory_function)
        self.assertEqual(result, 6)
        self.assertTrue(os.path.exists("complex_memory_function_memory.png"))
        self.assertIn("Memory graph saved to complex_memory_function_memory.png", out)
        self.assertIn("Memory: peak", out)

    def test_custom_path_and_shortcut(self):
        path = os.path.join(self.tmp, "fibo.png")

        @profile_with_memory_graph(output=path, interval=0.005)
        def fibo():
            numbers = {0: 0, 1: 1}
            for i in range(2, 10_000):
                numbers[i] = numbers[i - 1] + numbers[i - 2]
            return numbers

        result, _ = run_quiet(fibo)
        self.assertEqual(result[10], 55)
        self.assertTrue(os.path.exists(path))

    def test_async_graph(self):
        @profile(graph="async.png")
        async def work():
            data = [0] * 100_000
            await asyncio.sleep(0.02)
            return len(data)

        result, _ = run_quiet(asyncio.run, work())
        self.assertEqual(result, 100_000)
        self.assertTrue(os.path.exists("async.png"))

    def test_plot_error_does_not_hide_result(self):
        @profile(graph=os.path.join(self.tmp, "missing", "dir", "g.png"))
        def work():
            return 7

        with self.assertWarns(RuntimeWarning):
            result, _ = run_quiet(work)
        self.assertEqual(result, 7)


class TestFormatting(unittest.TestCase):
    def test_format_bytes(self):
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(1023), "1023 B")
        self.assertEqual(format_bytes(1536), "1.50 KiB")
        self.assertEqual(format_bytes(5 * 2**20), "5.00 MiB")
        self.assertEqual(format_bytes(-3 * 2**30), "-3.00 GiB")
        self.assertEqual(format_bytes(2**50), "1024.00 TiB")

    def test_format_duration(self):
        self.assertEqual(format_duration(0.000_012), "12.00 µs")
        self.assertEqual(format_duration(0.0123), "12.30 ms")
        self.assertEqual(format_duration(2.5), "2.500 s")


if __name__ == "__main__":
    unittest.main()
