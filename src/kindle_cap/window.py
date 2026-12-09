"""Activate the Kindle app and read its window geometry via AppleScript."""

import logging
import subprocess
import time

from .config import Geometry

logger = logging.getLogger(__name__)

_ACTIVATE_SCRIPT = 'tell application "Amazon Kindle" to activate'

_GEOMETRY_SCRIPT = """tell application "System Events" to tell process "Kindle"
  set w to window 1
  set pos to position of w
  set sz to size of w
  return ((item 1 of pos) as string) & linefeed & ((item 2 of pos) as string) & linefeed & ((item 1 of sz) as string) & linefeed & ((item 2 of sz) as string)
end tell"""


class WindowGeometryError(RuntimeError):
    """`get_window_geometry` 失敗（osascript exit 非 0 / stdout 解析失敗）。"""


class KindleActivationError(RuntimeError):
    """`activate_kindle` 失敗（osascript exit 非 0）。"""


def _parse_geometry_output(stdout: str) -> Geometry:
    if stdout.strip() == "":
        raise WindowGeometryError(f"unexpected geometry output: {stdout!r}")
    parts = stdout.strip().split("\n")
    if len(parts) != 4:
        raise WindowGeometryError(f"unexpected geometry output: {stdout!r}")
    try:
        x, y, w, h = (int(p.strip()) for p in parts)
    except ValueError as e:
        raise WindowGeometryError(f"could not parse geometry output: {stdout!r}") from e
    return Geometry(x=x, y=y, width=w, height=h)


def _stderr_text(stderr: str | None) -> str:
    return (stderr or "").strip() or "(no stderr)"


def activate_kindle() -> None:
    logger.debug("activating Amazon Kindle via osascript")
    try:
        subprocess.run(
            ["osascript", "-e", _ACTIVATE_SCRIPT],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as e:
        text = _stderr_text(e.stderr)
        logger.error("Kindle activation failed (exit %d): %s", e.returncode, text)
        raise KindleActivationError(
            f"osascript activate failed (exit {e.returncode}): {text}"
        ) from e


# System Events が応答しなかったとき、やり直すまでの待ち
_RETRY_DELAY_SEC = 1.0


def get_window_geometry() -> Geometry:
    """Kindle の窓の位置と大きさを System Events から得る.

    長時間の一括撮影中、Kindle は動いているのに System Events が 1 回だけ
    「アプリケーションは実行されていません (-600)」を返すことがある (実測)。その 1 回で
    本 1 冊を失敗にしないよう、少し待って 1 回だけやり直す。"""
    logger.debug("running osascript geometry probe")
    for attempt in (1, 2):
        try:
            result = subprocess.run(
                ["osascript", "-e", _GEOMETRY_SCRIPT],
                check=True,
                capture_output=True,
                text=True,
            )
        except subprocess.CalledProcessError as e:
            text = _stderr_text(e.stderr)
            if attempt == 1:
                logger.warning(
                    "geometry osascript failed (exit %d): %s。やり直します", e.returncode, text
                )
                time.sleep(_RETRY_DELAY_SEC)
                continue
            logger.error("geometry osascript failed (exit %d): %s", e.returncode, text)
            raise WindowGeometryError(
                f"osascript geometry probe failed (exit {e.returncode}): {text}"
            ) from e
        logger.debug("geometry stdout: %r", result.stdout)
        return _parse_geometry_output(result.stdout)
    raise AssertionError("unreachable")
