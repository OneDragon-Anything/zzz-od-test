from concurrent.futures import ThreadPoolExecutor
from threading import Event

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
