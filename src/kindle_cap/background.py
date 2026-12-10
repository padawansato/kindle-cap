"""フォーカスを奪わない撮影バックエンド (issue #84).

`screencapture -R` と `System Events key code` は Kindle が前面にないと使えない。
代わりに窓 ID 指定の `CGWindowListCreateImage` と、pid 宛ての `CGEventPostToPid` を
使うと、Kindle を他の窓の裏に置いたまま撮影とページ送りができる。

実測 (2026-10-11, Kindle 7.68 / macOS 26):
- 他の窓で覆われていても窓の内容は Retina 2x で正しく取れる
- hide (Cmd+H) / minimize すると窓が offscreen になり `CGWindowListCreateImage` は None
- ライブラリ画面の AXPress は前面でないと「選択モード」になるので、本を開く工程は
  前面で行い、撮影ループだけ裏に回す

ページ送りの後は決め打ちで待たず、窓の画素のダイジェストを見て「前のページから変わり、
しばらく変化が無い」ところで撮る (`wait_for_new_frame`)。PNG への書き出しは時間が
かかるので、撮る (`grab_frame`) のと書く (`write_frame`) のを分け、書く方は呼び出し側が
別スレッドに回せるようにしてある。
"""

from __future__ import annotations

import hashlib
import logging
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import objc
import Quartz
from Foundation import NSURL
from PIL import Image

from .capture import _flatten_alpha
from .config import Direction
from .keys import _key_code_for

logger = logging.getLogger(__name__)

_PROCESS_NAME = "Kindle"
_WINDOW_NAME = "Kindle"


class KindleNotRunningError(RuntimeError):
    """Kindle.app のプロセスが見つからない。"""


@dataclass(frozen=True)
class KindleWindow:
    window_id: int
    x: int
    y: int
    width: int
    height: int
    onscreen: bool


def kindle_pid() -> int:
    try:
        out = subprocess.check_output(["pgrep", "-x", _PROCESS_NAME], text=True)
    except subprocess.CalledProcessError as e:
        raise KindleNotRunningError("Amazon Kindle が起動していません") from e
    return int(out.split()[0])


def kindle_window() -> KindleWindow | None:
    """Kindle のメイン窓 (ライブラリとリーダーは同じ窓)。無ければ None。"""
    pid = kindle_pid()
    # 全窓の一覧は 1,000 件を超える辞書の配列。for を途中で抜けると、PyObjC が作った列挙子が
    # autorelease されたまま配列を掴み続ける。CLI には pool を空にする run loop が無いので、
    # ここで pool を切らないと呼ぶたびに一覧 1 枚ぶん (実測 約 0.7MB) が残る (#168)
    with objc.autorelease_pool():
        infos = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID
        )
        for info in infos:
            if info.get("kCGWindowOwnerPID") != pid or info.get("kCGWindowName") != _WINDOW_NAME:
                continue
            b = info["kCGWindowBounds"]
            return KindleWindow(
                window_id=int(info["kCGWindowNumber"]),
                x=int(b["X"]),
                y=int(b["Y"]),
                width=int(b["Width"]),
                height=int(b["Height"]),
                onscreen=bool(info.get("kCGWindowIsOnscreen", False)),
            )
    return None


def _crop_top_px(image_height: int, window_height: int, points: int) -> int:
    """論理ポイントの crop_top を画像ピクセルに換算する (Retina 2x なら 2 倍)。"""
    if points <= 0:
        return 0
    return round(points * image_height / window_height)


@dataclass(frozen=True)
class Frame:
    """ある瞬間の Kindle の窓。`digest` は画素そのもののダイジェストで、PNG に書く前に
    前後の画面を比べられる."""

    image: Any  # CGImage
    digest: str
    window_height: int  # crop_top (論理ポイント) を画素に換算するための窓の高さ


# 窓の探索 (pgrep と全窓の列挙) は 1 回 10ms 以上かかるので、短い間は使い回す
_WINDOW_CACHE_SEC = 2.0
_window_cache: tuple[KindleWindow, float] | None = None


def _cached_window() -> KindleWindow | None:
    global _window_cache
    now = time.monotonic()
    if _window_cache is not None and now - _window_cache[1] < _WINDOW_CACHE_SEC:
        return _window_cache[0]
    win = kindle_window()
    _window_cache = None if win is None else (win, now)
    return win


def _grab_image() -> tuple[Any, KindleWindow] | None:
    """Kindle の窓を前面に出さずに撮る。窓が無い / offscreen なら None."""
    global _window_cache
    for attempt in (1, 2):
        win = _cached_window()
        if win is None:
            logger.debug("Kindle の窓が見つかりません")
            return None
        image = Quartz.CGWindowListCreateImage(
            Quartz.CGRectNull,
            Quartz.kCGWindowListOptionIncludingWindow,
            win.window_id,
            Quartz.kCGWindowImageBoundsIgnoreFraming | Quartz.kCGWindowImageBestResolution,
        )
        if image is not None:
            return image, win
        # 覚えていた窓 ID が古い (窓が作り直された) かもしれないので、探し直して 1 回だけやり直す
        _window_cache = None
        if attempt == 2:
            logger.debug("CGWindowListCreateImage が None (onscreen=%s)", win.onscreen)
    return None


def grab_frame() -> Frame | None:
    """Kindle の窓を撮って、画素のダイジェストを付けて返す。撮れなければ None."""
    grabbed = _grab_image()
    if grabbed is None:
        return None
    image, win = grabbed
    pixels = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(image))
    # sha256 は Apple Silicon ではハードウェア支援が効き、窓 1 枚 (約 22MB) で約 10ms (実測)。
    # NSData はバッファとしてそのまま渡す。bytes(pixels) にすると、PyObjC (12.2.2 で確認) が
    # NSData への参照を 1 つ残して解放されなくなり、取得のたびに画素 1 枚ぶんが残る (#172)
    digest = hashlib.sha256(pixels).hexdigest()
    return Frame(image=image, digest=digest, window_height=win.height)


def write_frame(frame: Frame, out_path: Path, *, crop_top: int = 0) -> None:
    """撮った窓を PNG に書く。

    `crop_top` は `kindle-cap --crop-top` と同じ論理ポイント指定。窓の内容にはタイトルバーが
    含まれるので、固定型書籍で信号機ボタンが写り込む場合に使う (issue #69)。
    """
    dest = Quartz.CGImageDestinationCreateWithURL(
        NSURL.fileURLWithPath_(str(out_path)), "public.png", 1, None
    )
    Quartz.CGImageDestinationAddImage(dest, frame.image, None)
    if not Quartz.CGImageDestinationFinalize(dest):
        raise OSError(f"PNG の書き出しに失敗: {out_path}")
    px = _crop_top_px(Quartz.CGImageGetHeight(frame.image), frame.window_height, crop_top)
    if px:
        img = Image.open(out_path)
        img.crop((0, px, img.width, img.height)).save(out_path)
    _flatten_alpha(out_path)


def capture_kindle_window(out_path: Path, *, crop_top: int = 0) -> bool:
    """Kindle 窓を前面に出さずに PNG へ撮る。窓が offscreen なら False (撮らない)。"""
    grabbed = _grab_image()
    if grabbed is None:
        return False
    image, win = grabbed
    try:
        write_frame(
            Frame(image=image, digest="", window_height=win.height), out_path, crop_top=crop_top
        )
    except OSError as e:
        logger.error("%s", e)
        return False
    return True


def wait_for_new_frame(
    last_digest: str | None,
    *,
    timeout: float,
    hold: float,
    grab: Callable[[], Frame | None] = grab_frame,
    clock: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], None] = time.sleep,
    poll: float = 0.02,
) -> Frame | None:
    """ページ送りの後、画面が `last_digest` から変わって落ち着くまで待ち、その画面を返す.

    「落ち着く」は、同じ画面が `hold` 秒続くこと。ページの切り替え途中の画面や、粗い画像が
    先に出て後から鮮明になる途中を撮らないため。`last_digest` が None (1 枚目など) なら
    落ち着くのだけを待つ。

    `timeout` 秒たっても条件を満たさなければ、その時点の画面を返す。ダイジェストが
    `last_digest` のままなら、ページが変わらなかった (終端か、キーが届かなかった) ということ。
    窓が撮れない (隠した・最小化した) ときは None を返すので、呼び出し側で待つ。
    """
    start = clock()
    candidate = grab()
    if candidate is None:
        return None
    since = clock()
    while True:
        now = clock()
        changed = last_digest is None or candidate.digest != last_digest
        if changed and now - since >= hold:
            return candidate
        if now - start >= timeout:
            return candidate
        sleeper(poll)
        frame = grab()
        if frame is None:
            return None
        if frame.digest != candidate.digest:
            candidate = frame
            since = clock()


def post_key(code: int, *, pid: int | None = None) -> None:
    """Kindle の pid 宛てにキーの down/up を送る。Kindle が前面でなくても届く。"""
    target = kindle_pid() if pid is None else pid
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
        Quartz.CGEventPostToPid(target, event)


def post_next_page(direction: Direction) -> None:
    code = _key_code_for(direction)
    logger.debug("posting key code %d to Kindle (direction=%s)", code, direction.value)
    post_key(code)
