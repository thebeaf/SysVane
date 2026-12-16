"""Run blocking work off the UI thread and deliver results back on the UI thread."""
from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot


class _Dispatcher(QObject):
    """Lives on the UI thread; queued signal hops callbacks back onto it."""
    call = Signal(object, object)

    def __init__(self) -> None:
        super().__init__()
        self.call.connect(self._invoke)

    @Slot(object, object)
    def _invoke(self, fn: Callable, arg: Any) -> None:
        try:
            fn(arg)
        except Exception:  # never let a callback crash the event loop
            traceback.print_exc()


_dispatcher: _Dispatcher | None = None


def _get_dispatcher() -> _Dispatcher:
    global _dispatcher
    if _dispatcher is None:
        _dispatcher = _Dispatcher()
    return _dispatcher


def call_in_ui(fn: Callable[[Any], None], arg: Any = None) -> None:
    """Thread-safe: schedule fn(arg) on the UI thread."""
    try:
        _get_dispatcher().call.emit(fn, arg)
    except RuntimeError:
        pass  # app is shutting down


class _Job(QRunnable):
    def __init__(self, fn, args, kwargs, on_result, on_error, on_progress):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.on_result, self.on_error, self.on_progress = on_result, on_error, on_progress
        self.setAutoDelete(True)

    def run(self) -> None:
        if self.on_progress is not None:
            cb = self.on_progress
            self.kwargs["progress"] = lambda value: call_in_ui(cb, value)
        try:
            result = self.fn(*self.args, **self.kwargs)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            if self.on_error:
                call_in_ui(self.on_error, exc)
            return
        if self.on_result:
            call_in_ui(self.on_result, result)


def run_async(fn: Callable, *args, on_result: Callable | None = None,
              on_error: Callable | None = None, on_progress: Callable | None = None,
              **kwargs) -> None:
    """Run fn(*args, **kwargs) on the thread pool. If on_progress is given, fn receives a
    `progress` keyword callback it can call from the worker thread."""
    _get_dispatcher()  # make sure it's created on the UI thread
    pool = QThreadPool.globalInstance()
    if pool.maxThreadCount() < 6:
        pool.setMaxThreadCount(6)
    pool.start(_Job(fn, args, kwargs, on_result, on_error, on_progress))
