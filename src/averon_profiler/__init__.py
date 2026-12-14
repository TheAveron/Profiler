"""Profile functions and code blocks: CPU time (cProfile) and memory (tracemalloc).

::

    from averon_profiler import profile, profiled

    @profile                     # sync or async functions
    def compute(): ...

    @profile(memory=True, sort="tottime", limit=20)
    def load(): ...

    with profiled("parse", memory=True) as result:
        parse()

Set the ``AVERON_PROFILER_DISABLED`` environment variable to 1 to turn every
profiler off.
"""

from .core import (
    ENV_DISABLED,
    Output,
    ProfileResult,
    format_bytes,
    format_duration,
    is_disabled,
    profiled,
)
from .decorators import (
    profile,
    profile_async,
    profile_with_memory,
    profile_with_memory_graph,
)

__all__ = [
    "ENV_DISABLED",
    "Output",
    "ProfileResult",
    "format_bytes",
    "format_duration",
    "is_disabled",
    "profile",
    "profile_async",
    "profile_with_memory",
    "profile_with_memory_graph",
    "profiled",
]
__version__ = "2.0.0"
