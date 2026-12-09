"""背面撮影の「画面が変わったらすぐ撮る」経路のテスト.

決め打ちで 1 秒待つ代わりに、窓の画素のダイジェストを見て、前のページから変わって
落ち着いたところで撮る。Kindle の窓・時計・キー送信・PNG の書き出しを偽物に差し替え、
どのページが何枚目として保存されるかと、キーを送る間隔を検証する。
"""

from __future__ import annotations

import logging
import threading
from itertools import pairwise
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from kindle_cap import orchestrator
from kindle_cap.background import Frame, wait_for_new_frame
from kindle_cap.config import CaptureConfig, Direction
from kindle_cap.orchestrator import run


class FakeScreen:
    """予定した時刻に表示が切り替わる偽の Kindle 窓と、偽の時計."""

    GRAB_COST = 0.02  # 窓を 1 回撮ってダイジェストを取るのにかかる時間

    def __init__(self, first: str = "p0") -> None:
        self.now = 0.0
        self._timeline: list[tuple[float, str]] = [(0.0, first)]

    def show_at(self, when: float, label: str) -> None:
        self._timeline.append((when, label))
        self._timeline.sort(key=lambda item: item[0])

    def current(self) -> str:
        return [label for when, label in self._timeline if when <= self.now][-1]

    def grab(self) -> Frame:
        self.now += self.GRAB_COST
        label = self.current()
        return Frame(image=label, digest=label, window_height=923)

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def clock(self) -> float:
        return self.now


# ---------------------------------------------------------------------------
# wait_for_new_frame: 変わって、落ち着いたら返す
# ---------------------------------------------------------------------------


def test_wait_for_new_frame_returns_as_soon_as_the_page_changed_and_settled() -> None:
    def wait(screen: FakeScreen, last: str | None, *, hold: float = 0.15) -> tuple[str, float]:
        frame = wait_for_new_frame(
            last, timeout=1.0, hold=hold, grab=screen.grab, clock=screen.clock, sleeper=screen.sleep
        )
        assert frame is not None
        return frame.digest, screen.now

    # キーから 0.10 秒で切り替わり始め、途中の画面を挟んで 0.16 秒で次のページになる
    screen = FakeScreen("p1")
    screen.show_at(0.10, "transition")
    screen.show_at(0.16, "p2")
    digest, elapsed = wait(screen, "p1")
    assert digest == "p2"  # 途中の画面では返さない
    assert elapsed < 0.5  # 1 秒待たない

    # 変わらなければ、上限まで待って変わっていない画面を返す (呼び出し側が終端か判断する)
    digest, elapsed = wait(FakeScreen("p1"), "p1")
    assert digest == "p1"
    assert 1.0 <= elapsed < 1.2

    # 前のページが無い (1 枚目): 落ち着いた画面をそのまま返す
    digest, elapsed = wait(FakeScreen("cover"), None)
    assert (digest, elapsed < 0.4) == ("cover", True)

    # 粗い画像が先に出て 0.2 秒後に鮮明になるページ: 落ち着きを待つ時間 (hold) より間隔が
    # 長いと粗い方を返してしまう。hold を延ばせば鮮明な方まで待つ (撮影ループが自動で延ばす)
    def lowres_then_sharp() -> FakeScreen:
        s = FakeScreen("p1")
        s.show_at(0.10, "p2-lowres")
        s.show_at(0.30, "p2")
        return s

    assert wait(lowres_then_sharp(), "p1", hold=0.15)[0] == "p2-lowres"
    assert wait(lowres_then_sharp(), "p1", hold=0.25)[0] == "p2"


# ---------------------------------------------------------------------------
# 撮影ループ
# ---------------------------------------------------------------------------


def _config(tmp_path: Path, **overrides: Any) -> CaptureConfig:
    base: dict[str, Any] = dict(
        name="bk",
        pages=3000,
        direction=Direction.RTL,
        wait=1.0,
        out=tmp_path,
        keep_png=True,
        background=True,
    )
    base.update(overrides)
    return CaptureConfig(**base)


class Recorder:
    """write_frame の代わり。別スレッドから呼ばれるので、保存された内容を鍵つきで記録する."""

    def __init__(self) -> None:
        self.saved: dict[str, str] = {}
        self._lock = threading.Lock()

    def write_frame(self, frame: Frame, out_path: Path, *, crop_top: int = 0) -> None:
        out_path.write_bytes(frame.digest.encode())
        with self._lock:
            self.saved[out_path.name] = frame.digest


def _run_with_fakes(
    monkeypatch: pytest.MonkeyPatch,
    screen: FakeScreen,
    recorder: Recorder,
    press: Any,
    config: CaptureConfig,
    before_capture: Any = None,
) -> None:
    monkeypatch.setattr(orchestrator, "grab_frame", screen.grab)
    monkeypatch.setattr(orchestrator, "sleep", screen.sleep)
    monkeypatch.setattr(orchestrator, "monotonic", screen.clock)
    monkeypatch.setattr(orchestrator, "post_next_page", press)
    monkeypatch.setattr(orchestrator, "write_frame", recorder.write_frame)
    with (
        patch("kindle_cap.orchestrator.preflight"),
        patch("kindle_cap.orchestrator.activate_kindle"),
        patch("kindle_cap.orchestrator.build_pdf"),
    ):
        run(config, auto_stop=True, before_capture=before_capture)


def test_background_capture_shoots_as_soon_as_each_page_settles(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """決め打ちの 1 秒待ちをやめても、全ページを順に 1 回ずつ保存し、末尾で止まる.

    - 画面はキーの約 0.14 秒後に、途中の画面を挟んで切り替わる
    - 3 回目のキーは届かない (ツールバーが出ていた)。送り直して続ける
    - 末尾の次では評価ビューが出る。撮影直前フックがそれを閉じたら、閉じた後の画面で
      判断する (評価ビューをページとして保存しない)
    """
    monkeypatch.setattr(orchestrator, "_VERIFY_FIRST", 0)  # 遅れた描画の確認は別のテストで見る
    monkeypatch.setattr(orchestrator, "_VERIFY_EVERY", 0)
    n_pages = 12
    screen = FakeScreen("p0")
    recorder = Recorder()
    pos = 0
    key_times: list[float] = []

    def press(direction: Direction) -> None:
        nonlocal pos
        key_times.append(screen.now)
        if len(key_times) == 3:
            return  # 届かない
        if pos < n_pages - 1:
            pos += 1
            screen.show_at(screen.now + 0.10, f"transition-{pos}")
            screen.show_at(screen.now + 0.14, f"p{pos}")
        else:
            screen.show_at(screen.now + 0.10, "rating-view")

    def before_capture() -> bool:
        if screen.current() != "rating-view":
            return False
        screen.sleep(0.5)  # 閉じる操作と描画待ち
        screen.show_at(screen.now, f"p{pos}")
        return True

    _run_with_fakes(monkeypatch, screen, recorder, press, _config(tmp_path), before_capture)

    assert recorder.saved == {f"page_{i + 1:03d}.png": f"p{i}" for i in range(n_pages)}
    # ふつうにめくれたページでは、次のキーまで 0.5 秒かからない (上限の 1 秒は待たない)
    gaps = [b - a for a, b in pairwise(key_times)]
    normal = gaps[3 : n_pages - 1]  # 取りこぼし (3 回目) の前後と、末尾の確認を除く
    assert normal and max(normal) < 0.5, gaps
    # 取りこぼしたキーの後は、上限まで待ってから送り直している
    assert gaps[2] >= 1.0


def test_background_capture_notices_a_late_redraw_and_waits_longer_afterwards(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """粗い画像が先に出て、少し遅れて鮮明になる本 (固定レイアウトなど) で、粗い方を保存しない.

    各冊の最初の数枚は、撮った後も上限まで画面を見続ける。遅れて変わったら最後の画面に
    差し替え、以後は落ち着きを待つ時間を延ばす。"""
    n_pages = 5
    screen = FakeScreen("p0")
    recorder = Recorder()
    pos = 0

    def press(direction: Direction) -> None:
        nonlocal pos
        if pos < n_pages - 1:
            pos += 1
            screen.show_at(screen.now + 0.10, f"p{pos}-lowres")
            screen.show_at(screen.now + 0.50, f"p{pos}")  # 0.4 秒遅れて鮮明になる

    caplog.set_level(logging.WARNING, logger="kindle_cap")
    _run_with_fakes(monkeypatch, screen, recorder, press, _config(tmp_path))

    assert recorder.saved == {f"page_{i + 1:03d}.png": f"p{i}" for i in range(n_pages)}
    late = [r for r in caplog.records if "遅れて" in r.getMessage()]
    assert len(late) == 1, "1 回気付いたら待ち方を延ばすので、以後のページでは起きない"
