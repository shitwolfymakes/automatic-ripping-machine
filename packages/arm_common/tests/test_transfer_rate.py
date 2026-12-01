"""Windowed transfer rate and ETA helpers."""

from __future__ import annotations

from arm_common.transfer_rate import RATE_WINDOW_SECONDS, RateWindow, eta_seconds, transfer_rate


def test_transfer_rate_is_bytes_per_second_and_zero_for_an_empty_interval() -> None:
    assert transfer_rate(100, 2.0) == 50.0
    assert transfer_rate(100, 0.0) == 0.0


def test_eta_rounds_down_and_is_none_when_nothing_moves() -> None:
    assert eta_seconds(50, 150, 50.0) == 2
    assert eta_seconds(0, 100, 30.0) == 3
    assert eta_seconds(50, 150, 0.0) is None


def test_rate_window_is_steady_when_bytes_move_on_alternate_ticks() -> None:
    window = RateWindow(0.0, 0)
    done, rates = 0, []
    for tick in range(1, 13):
        if tick % 2 == 0:
            done += 400
        rates.append(window.add(tick * 2.0, done))
    steady = rates[5:]  # past the first window every tick has bytes in view
    assert all(rate > 0 for rate in steady)
    assert all(eta_seconds(done, 10_000, rate) is not None for rate in steady)
    assert max(steady) - min(steady) <= 0.5 * max(steady)


def test_rate_window_reports_zero_after_a_full_window_without_bytes() -> None:
    window = RateWindow(0.0, 0)
    assert window.add(2.0, 500) == 250.0
    rate = 1.0
    for tick in range(2, 2 + int(RATE_WINDOW_SECONDS / 2) + 1):
        rate = window.add(tick * 2.0, 500)
    assert rate == 0.0
    assert eta_seconds(500, 10_000, rate) is None


def test_rate_window_drops_samples_older_than_the_window() -> None:
    window = RateWindow(0.0, 0)
    window.add(2.0, 1000)
    late = 2.0 + RATE_WINDOW_SECONDS + 1.0
    window.add(late, 1000)
    # the 1000 bytes moved before the window: only the flat span is left
    assert window.add(late + 1.0, 1000) == 0.0
