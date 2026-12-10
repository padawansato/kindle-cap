"""背面撮影が Kindle の窓を探す処理のテスト.

macOS が返す窓の一覧 (CGWindowListCopyWindowInfo) だけを、本物の NSArray で差し替える。
"""

from __future__ import annotations

from typing import Any

import objc
import pytest
from Foundation import NSMutableArray

from kindle_cap import background
from kindle_cap.background import KindleWindow

_KINDLE_PID = 4242


def _window_info(pid: int, name: str, number: int) -> dict[str, Any]:
    return {
        "kCGWindowOwnerPID": pid,
        "kCGWindowName": name,
        "kCGWindowNumber": number,
        "kCGWindowBounds": {"X": 10.0, "Y": 20.0, "Width": 800.0, "Height": 600.0},
        "kCGWindowIsOnscreen": True,
    }


def test_kindle_window_frees_the_window_list_after_stopping_at_the_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """窓の一覧は 1,000 件を超えることがある。Kindle の窓を見つけた所で読むのをやめても、
    一覧を掴んだままにしない。掴んだままだと 1 ページ撮るたびに一覧 1 枚ぶんが残り、
    数時間の連続撮影でプロセスが数 GB に膨らむ (#168)。
    """
    served: list[Any] = []  # 渡した一覧への弱参照 (解放されると None を返す)

    def fake_window_list(*_args: Any) -> Any:
        infos = NSMutableArray.alloc().init()
        infos.addObject_(_window_info(1, "Dock", 1))
        infos.addObject_(_window_info(_KINDLE_PID, "Kindle", 77))
        infos.addObject_(_window_info(2, "Finder", 2))
        served.append(objc.WeakRef(infos))
        return infos

    monkeypatch.setattr(background.Quartz, "CGWindowListCopyWindowInfo", fake_window_list)

    # 2 件目で見つかって、3 件目は読まずに返る
    monkeypatch.setattr(background, "kindle_pid", lambda: _KINDLE_PID)
    assert background.kindle_window() == KindleWindow(
        window_id=77, x=10, y=20, width=800, height=600, onscreen=True
    )
    assert served[0]() is None, "見つけた所で読むのをやめたあと、窓の一覧が解放されていない"

    # Kindle の窓が無ければ最後まで読んで None
    monkeypatch.setattr(background, "kindle_pid", lambda: 999)
    assert background.kindle_window() is None
    assert served[1]() is None
