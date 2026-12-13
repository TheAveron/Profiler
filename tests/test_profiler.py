# tests/test_profiler.py

import asyncio
import inspect
import contextlib
import io
import os
import random
import string
import tempfile
import threading
import time
import tracemalloc
import unittest

from profiler import (
    profile,
    profile_async,
    profile_with_memory,
    profile_with_memory_graph,
)


def run_quiet(fnc, *args, **kwargs):
    """Call fnc, returning (result, captured stdout)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = fnc(*args, **kwargs)
    return result, out.getvalue()


class TestProfiler(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory()
        os.chdir(self._tmp.name)  # default graph files land here

    def tearDown(self):
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def test_sync_profile(self):
        @profile
        def simple_add(a, b):
            return a + b

        result, out = run_quiet(simple_add, 1, 2)
        self.assertEqual(result, 3)
        self.assertIn("Profiling simple_add...", out)
        self.assertIn("function calls", out)

    def test_async_profile(self):
        @profile_async
        async def async_add(a, b):
            return a + b

        result, out = run_quiet(asyncio.run, async_add(1, 2))
        self.assertEqual(result, 3)
        self.assertIn("Profiling asynchronous async_add...", out)

    def test_profile_with_memory(self):
        @profile_with_memory
        def allocate():
            return [0] * 100_000

        result, out = run_quiet(allocate)
        self.assertEqual(len(result), 100_000)
        self.assertIn("Current memory usage", out)
        self.assertIn("Peak memory usage", out)

    def test_profile_with_memory_graph(self):
        @profile_with_memory_graph
        def complex_memory_function(iterations=3, base_size=20_000, spike_factor=5):
            """Progressive growth, temporary spikes and garbage creation."""
            rng = random.Random(0)
            results = []
            for i in range(iterations):
                data = [rng.random() for _ in range(base_size * (i + 1))]
                results.append(sum(data[:1000]))
                time.sleep(0.02)
                mapping = {
                    j: "".join(rng.choices(string.ascii_letters, k=20))
                    for j in range(base_size // 10)
                }
                time.sleep(0.02)
                spike = [
                    [rng.randint(0, 1000) for _ in range(100)]
                    for _ in range((base_size // 100) * spike_factor)
                ]
                time.sleep(0.02)
                del spike
                del mapping
                text = ""
                for _ in range(2000):
                    text += rng.choice(string.ascii_lowercase)
                results.append(len(text))
            return {"max": max(results), "count": len(results)}

        result, out = run_quiet(complex_memory_function)
        self.assertEqual(result["count"], 6)
        self.assertTrue(os.path.exists("complex_memory_function_memory.png"))
        self.assertIn("Memory graph saved to", out)

    def test_profile_with_memory_graph_options(self):
        path = os.path.join(self._tmp.name, "fibo.png")

        @profile_with_memory_graph(output=path, interval=0.005)
        def fibo():
            numbers = {0: 0, 1: 1}
            for i in range(2, 10_000):
                numbers[i] = numbers[i - 1] + numbers[i - 2]
            return numbers

        result, _ = run_quiet(fibo)
        self.assertEqual(result[10], 55)
        self.assertTrue(os.path.exists(path))

    # Regression tests -----------------------------------------------------

    def test_metadata_preserved(self):
        def documented(a, b=1):
            """Docstring."""
            return a + b

        for decorator in (profile, profile_with_memory, profile_with_memory_graph):
            wrapped = decorator(documented)
            self.assertEqual(wrapped.__name__, "documented")
            self.assertEqual(wrapped.__doc__, "Docstring.")
            self.assertIs(wrapped.__wrapped__, documented)

        async def coro():
            """Coroutine."""

        wrapped = profile_async(coro)
        self.assertEqual(wrapped.__name__, "coro")
        self.assertTrue(inspect.iscoroutinefunction(wrapped))

    def test_exception_propagates_and_profiler_is_released(self):
        for decorator in (profile, profile_with_memory, profile_with_memory_graph):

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
                self.assertIn("Profiling", out)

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
        self.assertEqual(out.count("Profiling fact..."), 1)

    def test_nested_decorated_calls(self):
        @profile_with_memory
        def inner():
            return tracemalloc.is_tracing()

        @profile_with_memory
        def outer():
            return inner() and tracemalloc.is_tracing()

        result, _ = run_quiet(outer)
        self.assertTrue(result)
        self.assertFalse(tracemalloc.is_tracing())

    def test_tracemalloc_left_running_if_already_started(self):
        @profile_with_memory
        def allocate():
            return [0] * 1000

        tracemalloc.start()
        try:
            run_quiet(allocate)
            self.assertTrue(tracemalloc.is_tracing())
        finally:
            tracemalloc.stop()

    def test_concurrent_coroutines(self):
        @profile_async
        async def wait(value):
            await asyncio.sleep(0.01)
            return value

        async def main():
            return await asyncio.gather(wait(1), wait(2))

        result, _ = run_quiet(asyncio.run, main())
        self.assertEqual(result, [1, 2])

    def test_graph_thread_stopped_after_exception(self):
        @profile_with_memory_graph
        def boom():
            raise RuntimeError("boom")

        before = set(threading.enumerate())
        with self.assertRaises(RuntimeError):
            run_quiet(boom)
        self.assertEqual(set(threading.enumerate()) - before, set())
        self.assertFalse(tracemalloc.is_tracing())


if __name__ == "__main__":
    unittest.main()
