from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

from one_dragon.base.operation import context_event_bus
from one_dragon.base.operation.context_event_bus import ContextEventBus


def test_worker_can_finish_after_shared_event_bus_shutdown(monkeypatch):
    started, resume, finished = Event(), Event(), Event()
    late_notification = Event()
    task_bus, app_bus = ContextEventBus(), ContextEventBus()
    task_bus.listen_event("finished", lambda _: late_notification.set())

    def worker(_):
        started.set()
        if resume.wait(5):
            task_bus.dispatch_event("finished")
            finished.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        monkeypatch.setattr(context_event_bus, "_od_event_bus_executor", executor)
        app_bus.listen_event("running", worker)
        app_bus.dispatch_event("running")
        try:
            assert started.wait(5)
            app_bus.after_app_shutdown()
        finally:
            resume.set()
        assert finished.wait(5)
        task_bus.after_app_shutdown()
    assert not late_notification.is_set()


def test_failed_future_can_dispatch_an_event_from_error_logging(monkeypatch):
    bus = ContextEventBus()
    failed, logged = Future(), Future()
    failed.set_exception(ValueError("listener failed"))
    logged.set_result(None)
    executor = Mock()
    executor.submit.side_effect = [failed, logged]
    monkeypatch.setattr(context_event_bus, "_od_event_bus_executor", executor)

    def log_error(*args, **kwargs):
        # Detect a deadlock without leaving a blocked thread in the test process.
        lock = context_event_bus._od_event_bus_lock
        if lock.acquire(blocking=False):
            lock.release()
            bus.dispatch_event("overlay_log")

    monkeypatch.setattr(context_event_bus.thread_utils.log, "error", log_error)
    listener, overlay = Mock(), Mock()
    bus.listen_event("task", listener)
    bus.listen_event("overlay_log", overlay)
    bus.dispatch_event("task")

    assert [call.args[0] for call in executor.submit.call_args_list] == [listener, overlay]
