# Profiler

This Python module provides decorators to profile functions, both synchronous and asynchronous, as well as profile memory usage.

## Installation

To install the module locally in editable mode:

```bash
pip install -e .
# with the memory graph (installs matplotlib):
pip install -e ".[plot]"
```

From another project:

```bash
pip install "profiler_module[plot] @ git+https://github.com/TheAveron/Profiler"
```

## Usage

```python
from profiler import (
    profile,
    profile_async,
    profile_with_memory,
    profile_with_memory_graph,
)

@profile                      # CPU profile (cProfile), sorted by cumulative time
def compute(): ...

@profile_async                # same, for coroutine functions
async def fetch(): ...

@profile_with_memory          # CPU profile + current and peak memory (tracemalloc)
def load(): ...

@profile_with_memory_graph    # + graph saved to load_all_memory.png
def load_all(): ...

@profile_with_memory_graph(output="mem.png", show=True, interval=0.01)
def load_more(): ...
```

The report is printed when the function returns, and also when it raises.

## Limitations

- Only one profiling session runs at a time in the process. A decorated
  function called while a session is active (recursion, nested decorated
  calls, concurrent coroutines, other threads, an external profiler) runs
  normally, without a report of its own.
- `profile_async` keeps the profiler enabled while the coroutine awaits, so
  the report includes whatever else the event loop runs meanwhile.
- `tracemalloc` slows the code down a lot: timings are pessimistic in the
  memory modes. It only sees memory allocated through Python's allocator.
