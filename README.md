# averon-profiler

Profile Python functions and code blocks: CPU time with `cProfile`, memory
with `tracemalloc`, and optionally a graph of memory over time. Standard
library only (matplotlib for the graph).

## Installation

```bash
# from another project
pip install "averon-profiler @ git+https://github.com/TheAveron/Profiler"
# with the memory graph (installs matplotlib)
pip install "averon-profiler[plot] @ git+https://github.com/TheAveron/Profiler"

# for development, from a clone
pip install -e ".[dev]"
```

Requires Python 3.10 or later.

## Usage

### Decorator

```python
from averon_profiler import profile

@profile                                  # sync or async functions
def compute(): ...

@profile
async def fetch(): ...

@profile(memory=True)                     # + peak memory and top allocating lines
def load(): ...

@profile(sort="tottime", limit=10, pattern="my_package")
def run(): ...

@profile(graph=True)                      # + graph saved to plot_me_memory.png
def plot_me(): ...
```

### Context manager

```python
from averon_profiler import profiled

with profiled("parse input", memory=True) as result:
    parse()

print(result.elapsed, result.peak, result.current)  # seconds, bytes, bytes
```

### Example report

```text
=== Profile of build ===

Wall time: 61.47 ms
Memory: peak 12.29 MiB, still allocated at the end 4.66 MiB

Top allocations still held at the end, by line:
  /path/to/demo.py:6: 4.66 MiB in 50001 blocks
         2 function calls in 0.061 seconds

   Ordered by: cumulative time

   ncalls  tottime  percall  cumtime  percall filename:lineno(function)
        1    0.061    0.061    0.061    0.061 /path/to/demo.py:4(build)
```

## Options

`profile(...)` and `profiled(name, ...)` accept:

| Option | Default | Description |
|---|---|---|
| `sort` | `"cumulative"` | pstats sort key: `"cumulative"`, `"tottime"`, `"calls"`, `"name"`... |
| `limit` | `30` | Lines of the report: a number, a fraction (`0.1`), or `None` for all |
| `pattern` | `None` | Regex the report lines must match, e.g. your package name |
| `memory` | `False` | Measure memory with tracemalloc (peak, still allocated at the end) |
| `top_allocations` | `10` | With `memory`: source lines holding the most memory at the end (0 to skip) |
| `output` | stdout | A text stream, a `logging.Logger` (INFO level) or a callable taking the report |
| `dump` | `None` | File to save the profile to, to explore it with [snakeviz](https://jiffyclub.github.io/snakeviz/) or [tuna](https://github.com/nschloe/tuna) |
| `enabled` | `None` | Force profiling on (`True`) or off (`False`); `None` follows the environment variable |

`profile(...)` also accepts, for the memory graph (needs the `plot` extra):

| Option | Default | Description |
|---|---|---|
| `graph` | `False` | `True` saves the graph to `<function name>_memory.png`, a path saves it there |
| `show_graph` | `False` | Open the graph in a window (blocks until it is closed) |
| `graph_interval` | `0.01` | Memory sampling interval, in seconds |

Shortcuts: `profile_with_memory` is `profile(memory=True)`,
`profile_with_memory_graph(output=..., show=..., interval=...)` is
`profile(graph=..., show_graph=..., graph_interval=...)`, and `profile_async`
is `profile` (which detects coroutines itself).

## Turning profiling off

Set `AVERON_PROFILER_DISABLED=1` (or `true`, `yes`, `on`) to leave the
decorators in your code at no cost: functions decorated while it is set are
returned unchanged, and sessions started while it is set do nothing. Pass
`enabled=True` to profile one function regardless.

## Limitations

- Only one profiling session runs at a time in the process. A function or
  block entered while one is active (recursion, nested decorated calls,
  concurrent coroutines, other threads, an external profiler) runs normally,
  without a report of its own; its calls appear in the outer report.
- For coroutines, the profiler stays enabled while the coroutine awaits, so
  the report includes whatever else the event loop runs meanwhile.
- `tracemalloc` slows the code down a lot (often 5 to 15 times): timings are
  pessimistic with `memory=True`. It only sees memory allocated through
  Python's allocator, not all memory allocated by C extensions.
- "Top allocations" lists memory still held at the end of the call, not
  temporary allocations freed before it returns (those count in the peak).
- The memory graph is sampled by a thread: spikes shorter than the sampling
  interval can be missed, but the reported peak is exact.

## Migrating from 1.x (`profiler_module`)

- Uninstall the old package: `pip uninstall profiler_module`.
- Replace `from profiler import ...` with `from averon_profiler import ...`.
- Reports are now limited to 30 lines by default (`limit=None` for all), start
  with `=== Profile of <name> ===`, use binary units (KiB, MiB) and hide this
  package's own frames.
