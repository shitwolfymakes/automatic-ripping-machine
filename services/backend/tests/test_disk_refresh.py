import asyncio
import threading

import arm_backend.disk_refresh as dr


def test_refresher_refreshes_each_path_then_stops(monkeypatch):
    called: list[str] = []
    monkeypatch.setattr(dr, "refresh_path", lambda p: called.append(p))
    monkeypatch.setattr(dr, "ensure_helper", lambda: None)
    monkeypatch.setattr(dr, "stop_helper", lambda: None)
    monkeypatch.setattr(dr, "REFRESH_INTERVAL", 0.01)

    async def go():
        r = dr.DiskRefresher(["/raw", "/media"])
        task = asyncio.create_task(r.run())
        await asyncio.sleep(0.05)
        r.stop()
        await asyncio.wait_for(task, timeout=1.0)

    asyncio.run(go())
    assert "/raw" in called and "/media" in called


def test_refresher_stopped_mid_cycle_skips_the_remaining_paths(monkeypatch):
    called: list[str] = []
    refresher = dr.DiskRefresher(["/raw", "/media"])

    def _refresh_then_stop(path: str) -> None:
        called.append(path)
        refresher.stop()

    monkeypatch.setattr(dr, "refresh_path", _refresh_then_stop)
    monkeypatch.setattr(dr, "ensure_helper", lambda: None)
    monkeypatch.setattr(dr, "stop_helper", lambda: None)
    asyncio.run(asyncio.wait_for(refresher.run(), timeout=1.0))
    assert called == ["/raw"]


def test_start_runs_the_helper_off_the_event_loop(monkeypatch):
    started_on: list[threading.Thread] = []
    monkeypatch.setattr(dr, "start_helper", lambda: started_on.append(threading.current_thread()))

    async def go() -> threading.Thread:
        await dr.DiskRefresher(["/raw"]).start()
        return threading.current_thread()

    loop_thread = asyncio.run(go())
    assert len(started_on) == 1
    assert started_on[0] is not loop_thread


def test_stop_stops_the_helper(monkeypatch):
    stopped: list[bool] = []
    monkeypatch.setattr(dr, "stop_helper", lambda: stopped.append(True))
    dr.DiskRefresher(["/raw"]).stop()
    assert stopped == [True]


def test_each_cycle_restarts_a_dead_helper_off_the_event_loop_before_refreshing(monkeypatch):
    calls: list[str] = []
    refresher = dr.DiskRefresher(["/raw", "/media"])
    loop_threads: list[threading.Thread] = []

    def _ensure() -> None:
        assert threading.current_thread() is not loop_threads[0]
        calls.append("ensure")

    def _refresh(path: str) -> None:
        calls.append(path)
        if calls.count("ensure") == 2 and path == "/media":
            refresher.stop()

    monkeypatch.setattr(dr, "ensure_helper", _ensure)
    monkeypatch.setattr(dr, "refresh_path", _refresh)
    monkeypatch.setattr(dr, "stop_helper", lambda: None)
    monkeypatch.setattr(dr, "REFRESH_INTERVAL", 0.01)

    async def go() -> None:
        loop_threads.append(threading.current_thread())
        await asyncio.wait_for(refresher.run(), timeout=2.0)

    asyncio.run(go())
    assert calls == ["ensure", "/raw", "/media", "ensure", "/raw", "/media"]
