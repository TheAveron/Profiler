# setup.py

from setuptools import setup, find_packages

setup(
    name="profiler_module",
    version="1.1.0",
    description="Decorators to profile functions (CPU time and memory)",
    packages=find_packages(exclude=["tests", "tests.*"]),
    python_requires=">=3.10",
    install_requires=[],
    extras_require={
        # Needed only by profile_with_memory_graph.
        "plot": ["matplotlib>=3.5"],
    },
)
