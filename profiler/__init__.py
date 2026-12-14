"""Decorators to profile functions (CPU time and memory)."""

from .profiler import (
    profile,
    profile_async,
    profile_with_memory,
    profile_with_memory_graph,
)

__all__ = [
    "profile",
    "profile_async",
    "profile_with_memory",
    "profile_with_memory_graph",
]
__version__ = "1.1.0"
