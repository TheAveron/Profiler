"""Decorators built on ``profiled``: ``profile`` and its shortcuts."""

from __future__ import annotations

import functools
import inspect
import os
import warnings
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar, cast, overload

from .core import Output, SortKey, emit, is_disabled, profiled

if TYPE_CHECKING:
    from .graph import MemorySampler

__all__ = [
    "profile",
    "profile_async",
    "profile_with_memory",
    "profile_with_memory_graph",
]

P = ParamSpec("P")
R = TypeVar("R")
Decorator = Callable[[Callable[P, R]], Callable[P, R]]


@dataclass(frozen=True)
class _Options:
    sort: SortKey
    limit: int | float | None
    pattern: str | None
    memory: bool
    top_allocations: int
    output: Output
    dump: str | os.PathLike[str] | None
    enabled: bool | None
    graph: bool | str | os.PathLike[str]
    show_graph: bool
    graph_interval: float


class _Session:
    """A ``profiled`` session, plus the memory graph when asked for.

    A class rather than ``@contextmanager``, so that no ``contextlib`` frame
    shows up in the reports.
    """

    def __init__(self, name: str, graph_name: str, opts: _Options) -> None:
        self._name = name
        self._graph_name = graph_name
        self._opts = opts
        self._profiled = profiled(
            name,
            sort=opts.sort,
            limit=opts.limit,
            pattern=opts.pattern,
            memory=opts.memory or bool(opts.graph),
            top_allocations=opts.top_allocations,
            output=opts.output,
            dump=opts.dump,
            enabled=opts.enabled,
        )
        self._sampler: MemorySampler | None = None

    def __enter__(self) -> None:
        result = self._profiled.__enter__()
        if self._opts.graph and result.active:
            from .graph import MemorySampler

            self._sampler = MemorySampler(self._opts.graph_interval)
            self._sampler.start(result.baseline)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        sampler = self._sampler
        if sampler is not None:
            sampler.stop()
        self._profiled.__exit__(exc_type, exc, tb)
        if sampler is not None:
            # After the report, even if the function raised.
            self._plot(sampler)

    def _plot(self, sampler: MemorySampler) -> None:
        from .graph import plot_memory

        opts = self._opts
        path = None if isinstance(opts.graph, bool) else opts.graph
        if path is None and not opts.show_graph:
            path = f"{self._graph_name}_memory.png"
        try:
            plot_memory(
                self._name,
                sampler.times,
                sampler.samples,
                self._profiled.result.peak,
                path,
                opts.show_graph,
            )
            if path is not None:
                emit(opts.output, f"Memory graph saved to {path}")
        except Exception as error:  # never hide the function's own result
            warnings.warn(
                f"Could not plot the memory graph of {self._name}: {error!r}",
                RuntimeWarning,
                stacklevel=3,
            )


def _decorate(fnc: Callable[P, R], opts: _Options) -> Callable[P, R]:
    if opts.enabled is False or (opts.enabled is None and is_disabled()):
        return fnc  # zero cost when disabled at decoration time
    if opts.graph:
        from .graph import check_matplotlib

        check_matplotlib()

    name = fnc.__qualname__
    graph_name = fnc.__name__

    if inspect.iscoroutinefunction(fnc):
        afnc = cast(Callable[..., Awaitable[Any]], fnc)

        @functools.wraps(fnc)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            with _Session(name, graph_name, opts):
                return await afnc(*args, **kwargs)

        return cast(Callable[P, R], async_wrapper)

    @functools.wraps(fnc)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        with _Session(name, graph_name, opts):
            return fnc(*args, **kwargs)

    return wrapper


@overload
def profile(fnc: Callable[P, R], /) -> Callable[P, R]: ...


@overload
def profile(
    *,
    sort: SortKey = ...,
    limit: int | float | None = ...,
    pattern: str | None = ...,
    memory: bool = ...,
    top_allocations: int = ...,
    output: Output = ...,
    dump: str | os.PathLike[str] | None = ...,
    enabled: bool | None = ...,
    graph: bool | str | os.PathLike[str] = ...,
    show_graph: bool = ...,
    graph_interval: float = ...,
) -> Callable[[Callable[P, R]], Callable[P, R]]: ...


def profile(
    fnc: Callable[..., Any] | None = None,
    /,
    *,
    sort: SortKey = "cumulative",
    limit: int | float | None = 30,
    pattern: str | None = None,
    memory: bool = False,
    top_allocations: int = 10,
    output: Output = None,
    dump: str | os.PathLike[str] | None = None,
    enabled: bool | None = None,
    graph: bool | str | os.PathLike[str] = False,
    show_graph: bool = False,
    graph_interval: float = 0.01,
) -> Any:
    """Profile each call of a function or coroutine function.

    Usable bare (``@profile``) or with options (``@profile(memory=True)``).
    Coroutine functions are detected automatically.

    Options are those of ``profiled`` (``sort``, ``limit``, ``pattern``,
    ``memory``, ``top_allocations``, ``output``, ``dump``, ``enabled``), plus:

    - ``graph``: also draw memory over time (implies ``memory``, needs
      matplotlib). True saves it to ``<function name>_memory.png``, a path
      saves it there.
    - ``show_graph``: open the graph in a window (blocks until it is closed);
      with ``graph=True``, the graph is then not saved.
    - ``graph_interval``: memory sampling interval, in seconds.

    When profiling is disabled at decoration time (``enabled=False`` or the
    ``AVERON_PROFILER_DISABLED`` environment variable), the function is
    returned unchanged. For coroutines, the report also includes whatever else
    the event loop runs while the coroutine awaits.
    """
    opts = _Options(
        sort=sort,
        limit=limit,
        pattern=pattern,
        memory=memory,
        top_allocations=top_allocations,
        output=output,
        dump=dump,
        enabled=enabled,
        graph=graph,
        show_graph=show_graph,
        graph_interval=graph_interval,
    )
    if fnc is not None:
        return _decorate(fnc, opts)
    return lambda f: _decorate(f, opts)


def profile_async(fnc: Callable[P, R], /) -> Callable[P, R]:
    """Shortcut kept for readability: ``profile`` detects coroutines itself."""
    return profile(fnc)


def profile_with_memory(fnc: Callable[P, R], /) -> Callable[P, R]:
    """Shortcut for ``@profile(memory=True)``."""
    return profile(memory=True)(fnc)


@overload
def profile_with_memory_graph(fnc: Callable[P, R], /) -> Callable[P, R]: ...


@overload
def profile_with_memory_graph(
    *,
    output: str | os.PathLike[str] | None = ...,
    show: bool = ...,
    interval: float = ...,
) -> Callable[[Callable[P, R]], Callable[P, R]]: ...


def profile_with_memory_graph(
    fnc: Callable[..., Any] | None = None,
    /,
    *,
    output: str | os.PathLike[str] | None = None,
    show: bool = False,
    interval: float = 0.01,
) -> Any:
    """Shortcut for ``@profile(graph=output or True, show_graph=show, ...)``.

    ``output`` is the image file of the graph, not the report's destination.
    """
    decorator = profile(
        graph=output if output is not None else True,
        show_graph=show,
        graph_interval=interval,
    )
    if fnc is not None:
        return decorator(fnc)
    return decorator
