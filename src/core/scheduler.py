from typing import Any, Callable


class Scheduler:
    def post(self, fn: Callable[..., Any], *args: Any) -> None:
        raise NotImplementedError


class SynchronousScheduler(Scheduler):
    """Runs on the caller's thread. Default in core; use it in tests
    and CLI mode."""

    def post(self, fn, *args):
        fn(*args)