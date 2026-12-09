"""Orchestrate the capture loop, dry-run, and PDF assembly."""

import contextlib
import dataclasses
import hashlib
import logging
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep

from .background import (
    Frame,
    capture_kindle_window,
    grab_frame,
    post_next_page,
    wait_for_new_frame,
    write_frame,
)
from .capture import capture_rect, crop_top
from .config import CaptureConfig, Geometry
from .keys import send_next_page
from .pdf import build_pdf
from .preflight import detect_direction, preflight
from .window import activate_kindle, get_window_geometry

logger = logging.getLogger(__name__)


def _window_geometry(config: CaptureConfig) -> Geometry:
    """Kindle ウィンドウ frame を取り、config.crop_top ぶん上端を削って返す (issue #69)."""
    return crop_top(get_window_geometry(), config.crop_top)


_OFFSCREEN_POLL_SEC = 2.0


def _capture_background(config: CaptureConfig, png_path: Path) -> None:
    """窓 ID 指定で撮る。窓が offscreen (hide / minimize / 別 Space) の間は失敗にせず待つ."""
    warned = False
    while not capture_kindle_window(png_path, crop_top=config.crop_top):
        if not warned:
            logger.warning(
                "Kindle の窓が画面上にありません (隠した / 最小化した / 別のデスクトップ)。"
                "表示されるまで待ちます"
            )
            warned = True
        sleep(_OFFSCREEN_POLL_SEC)
    if warned:
        logger.info("Kindle の窓が戻ったので再開します")


def _capture_page(
    config: CaptureConfig, png_path: Path, before_capture: Callable[[], object] | None
) -> None:
    if config.background:
        if before_capture is not None:
            before_capture()
        _capture_background(config, png_path)
        return
    activate_kindle()
    if before_capture is not None:
        before_capture()
    capture_rect(_window_geometry(config), png_path)


def _next_page(config: CaptureConfig) -> None:
    assert config.direction is not None
    if config.background:
        post_next_page(config.direction)
    else:
        send_next_page(config.direction)


def _recheck_same_page(
    config: CaptureConfig,
    png_path: Path,
    before_capture: Callable[[], object] | None,
    last_hash: str,
) -> str:
    """前ページと同じ画面を撮ったとき、本当に終端かを確かめ、撮り直した画面のハッシュを返す.

    同じ画面が 1 回続いただけでは終端と限らない:
    1. 描画の遅れ: キーは効いたがまだ前の画面だった → wait ぶん待って撮り直す
    2. キーの取りこぼし: Kindle 7.71 はツールバーが出ている間ページ送りキーが効かない
       (実測) → 次ページキーを送り直して撮り直す (ツールバーは before_capture が隠す)

    1 で変わっていればキーは送り直さないので、ページは飛ばない。
    """
    sleep(config.wait)
    _capture_page(config, png_path, before_capture)
    current = _image_hash(png_path)
    if current != last_hash:
        logger.info("描画が遅れていました。撮り直した画面で続けます")
        return current
    logger.info("画面が変わらないので次ページキーを送り直します")
    _next_page(config)
    sleep(config.wait)
    _capture_page(config, png_path, before_capture)
    return _image_hash(png_path)


def run(
    config: CaptureConfig,
    dry_run: bool = False,
    auto_stop: bool = False,
    auto_direction: bool = False,
    before_capture: Callable[[], object] | None = None,
) -> None:
    """`before_capture` は各ページの撮影直前 (activate 後) に呼ぶフック。
    kindle-cap-all がリーダーに被さるシート (サンプル末尾の「著者をフォロー」等) を
    閉じるのに使う。シートやツールバーを片付けて画面を変えたときは真を返す
    (背面撮影は、片付いた後の画面を撮り直す)。"""
    preflight()
    config.out.mkdir(parents=True, exist_ok=True)

    if dry_run:
        _run_dry(config)
        return

    if config.background:
        # 開始時に 1 回だけ前面に出す (hide されていれば解除される)。以後は奪わない。
        # activate 直後の再描画中に撮らないよう wait ぶん落ち着かせる
        activate_kindle()
        sleep(config.wait)

    if auto_direction:
        out_dir = config.out / config.name
        out_dir.mkdir(parents=True, exist_ok=True)
        _purge_old_pages(out_dir)

        resolved_direction, initial_pngs = detect_direction(
            out_dir=out_dir,
            geom_provider=lambda: _window_geometry(config),
            activator=(lambda: None) if config.background else activate_kindle,
            capturer=(
                (lambda _geom, path: _capture_background(config, path))
                if config.background
                else capture_rect
            ),
            sender=post_next_page if config.background else send_next_page,
            sleeper=sleep,
            wait=config.wait,
        )
        resolved_config = dataclasses.replace(config, direction=resolved_direction)

        seed_hashes = [_image_hash(p) for p in initial_pngs]
        _capture_book(
            resolved_config,
            auto_stop=auto_stop,
            start_index=len(initial_pngs) + 1,
            seed_hashes=seed_hashes,
            before_capture=before_capture,
        )
        return

    if config.direction is None:
        raise ValueError("direction を指定してください（または auto_direction=True を使用）")
    if config.background and auto_stop:
        _capture_book_fast(config, before_capture=before_capture)
        return
    _capture_book(config, auto_stop=auto_stop, before_capture=before_capture)


def _image_hash(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def _capture_book(
    config: CaptureConfig,
    *,
    auto_stop: bool,
    start_index: int = 1,
    seed_hashes: list[str] | None = None,
    before_capture: Callable[[], object] | None = None,
) -> None:
    """preflight 抜きの単一書籍撮影。direction は確定済みで呼ばれる前提。

    start_index > 1 の場合は試写流用モード:
        - out_dir の page_001..start_index-1.png を既存ページとして captured に含める
        - _purge_old_pages は呼ばない（試写を保護）
        - 最初の反復は先に send_next_page を送る（試写ループ末尾は矢印未送信のため）
    seed_hashes: auto_stop の last_hash 初期値として使うハッシュ列（試写ハッシュなど）。
    """
    assert config.direction is not None, "_capture_book requires resolved direction"
    out_dir = config.out / config.name
    out_dir.mkdir(parents=True, exist_ok=True)
    if start_index == 1:
        _purge_old_pages(out_dir)

    captured: list[Path] = []
    if start_index > 1:
        for i in range(1, start_index):
            captured.append(out_dir / f"page_{i:03d}.png")

    last_hash: str | None = seed_hashes[-1] if seed_hashes else None
    end_detected = False
    try:
        for i in range(start_index, config.pages + 1):
            # 試写流用時の最初の反復は、試写ループ末尾で矢印を送っていないため
            # 先にページを進めてから撮影する
            if i == start_index and start_index > 1:
                _next_page(config)
                sleep(config.wait)

            logger.info("[%d/%d] capturing page", i, config.pages)
            png_path = out_dir / f"page_{i:03d}.png"
            try:
                _capture_page(config, png_path, before_capture)
            except Exception:
                logger.exception(
                    "page %d/%d capture failed (captured so far: %d, out_dir=%s)",
                    i,
                    config.pages,
                    len(captured),
                    out_dir,
                )
                raise

            if auto_stop:
                current_hash = _image_hash(png_path)
                if last_hash is not None and current_hash == last_hash:
                    current_hash = _recheck_same_page(config, png_path, before_capture, last_hash)
                if current_hash == last_hash:
                    png_path.unlink(missing_ok=True)
                    logger.info("終端を検出（前ページと同一）。%d ページで停止", len(captured))
                    end_detected = True
                    break
                last_hash = current_hash

            captured.append(png_path)
            if i < config.pages:
                _next_page(config)
                sleep(config.wait)
    except KeyboardInterrupt:
        logger.warning(
            "中断しました。%d/%d ページまで撮影済み。PNG は保持し、PDF は作成しません。",
            len(captured),
            config.pages,
        )
        return

    _finish_book(config, out_dir, captured, auto_stop=auto_stop, end_detected=end_detected)


def _finish_book(
    config: CaptureConfig,
    out_dir: Path,
    captured: list[Path],
    *,
    auto_stop: bool,
    end_detected: bool,
) -> None:
    """撮り終えたページから PDF を組み立てる (撮影ループの後始末)."""
    if not captured:
        logger.warning("撮影 0 ページ。%s の PDF はスキップ", config.name)
        return

    if auto_stop and not end_detected:
        # 終端で止まったのか上限で切れたのかを後から区別できるようにする
        logger.warning(
            "上限 %d ページに達したため停止。書籍末尾は未検出です（--max-pages を増やして再実行）",
            config.pages,
        )

    pdf_path = config.out / f"{config.name}.pdf"
    build_pdf(
        captured,
        pdf_path,
        jpeg_quality=config.pdf_jpeg_quality,
        gray_levels=config.pdf_gray_levels,
        progress=config.progress,
    )

    if not config.keep_png:
        for p in captured:
            p.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            out_dir.rmdir()

    logger.info("完了: %s", pdf_path)


# ---------------------------------------------------------------------------
# 背面撮影: 画面が変わって落ち着いたら、すぐ撮る
#
# ページ送りの後に決め打ちで wait 秒待つと、1 枚 1.5 秒のうち 1 秒が待ち時間になる (実測)。
# 窓の画素のダイジェストを見て、前のページから変わり、しばらく変化が無いところで撮る。
# wait は「変わるのを待つ上限」になり、上限まで変わらなければ終端かキーの取りこぼしとみなす。
# ---------------------------------------------------------------------------

# 画面が変わった後、この秒数だけ変化が無ければ描画が落ち着いたとみなす (本ごとの初期値)
_HOLD_SEC = 0.15
# 粗い画像が先に出て後から鮮明になる本があるかもしれないので、各冊の最初の _VERIFY_FIRST 枚と、
# 以後 _VERIFY_EVERY 枚に 1 枚は、撮った後も従来どおり wait 秒たつまで画面を見続ける。
# 遅れて変わったら最後の画面に差し替え、その本では落ち着きを待つ時間を延ばす
_VERIFY_FIRST = 5
_VERIFY_EVERY = 5
_VERIFY_POLL_SEC = 0.05
# PNG への書き出し (圧縮と保存) は別スレッドに回す。撮る方が速いときに溜めすぎない
_WRITE_WORKERS = 3
_MAX_PENDING_WRITES = 8


class _FrameWriter:
    """撮った画面を別スレッドで PNG に書く."""

    def __init__(self, crop_top: int) -> None:
        self._crop_top = crop_top
        self._pool = ThreadPoolExecutor(max_workers=_WRITE_WORKERS)
        self._pending: deque[Future[None]] = deque()

    def submit(self, frame: Frame, path: Path) -> None:
        while len(self._pending) >= _MAX_PENDING_WRITES:
            self._pending.popleft().result()
        self._pending.append(self._pool.submit(write_frame, frame, path, crop_top=self._crop_top))

    def close(self) -> None:
        """書き終わるのを待つ。書き出しの失敗はここで例外になる."""
        try:
            while self._pending:
                self._pending.popleft().result()
        finally:
            self._pool.shutdown(wait=True)


def _settled_frame(config: CaptureConfig, last_digest: str | None, hold: float) -> Frame:
    """画面が `last_digest` から変わって落ち着くのを待つ (上限 wait 秒)。

    窓が offscreen (hide / minimize / 別 Space) の間は失敗にせず待つ。"""
    warned = False
    while True:
        frame = wait_for_new_frame(
            last_digest,
            timeout=config.wait,
            hold=hold,
            grab=grab_frame,
            clock=monotonic,
            sleeper=sleep,
        )
        if frame is not None:
            if warned:
                logger.info("Kindle の窓が戻ったので再開します")
            return frame
        if not warned:
            logger.warning(
                "Kindle の窓が画面上にありません (隠した / 最小化した / 別のデスクトップ)。"
                "表示されるまで待ちます"
            )
            warned = True
        sleep(_OFFSCREEN_POLL_SEC)


def _page_frame(
    config: CaptureConfig,
    last_digest: str | None,
    hold: float,
    before_capture: Callable[[], object] | None,
) -> Frame:
    """次のページの画面。撮影直前フックがシートやツールバーを片付けたら、片付いた後の
    画面を取り直す (末尾の次に出る評価ビューなどを、ページとして保存しないため)."""
    frame = _settled_frame(config, last_digest, hold)
    if before_capture is not None and before_capture():
        frame = _settled_frame(config, None, hold)
    return frame


def _should_verify(page_index: int) -> bool:
    if page_index - 1 <= _VERIFY_FIRST:
        return True
    return _VERIFY_EVERY > 0 and page_index % _VERIFY_EVERY == 0


def _late_redraw(
    frame: Frame, key_time: float, config: CaptureConfig
) -> tuple[Frame, float] | None:
    """キーを送ってから wait 秒たつまで画面を見続ける.

    `frame` を撮った後で画面が変わっていたら、(最後の画面, 撮ってから変わるまでの秒数) を返す。"""
    settled_at = monotonic()
    latest = frame
    changed_at: float | None = None
    while monotonic() - key_time < config.wait:
        sleep(_VERIFY_POLL_SEC)
        current = grab_frame()
        if current is not None and current.digest != latest.digest:
            latest = current
            changed_at = monotonic()
    if changed_at is None:
        return None
    return latest, changed_at - settled_at


def _capture_book_fast(
    config: CaptureConfig, *, before_capture: Callable[[], object] | None = None
) -> None:
    """背面撮影で 1 冊を末尾まで撮る。direction は確定済みで呼ばれる前提."""
    assert config.direction is not None, "_capture_book_fast requires resolved direction"
    out_dir = config.out / config.name
    out_dir.mkdir(parents=True, exist_ok=True)
    _purge_old_pages(out_dir)

    captured: list[Path] = []
    last: str | None = None
    hold = _HOLD_SEC
    key_time: float | None = None
    end_detected = False
    late_redraws = 0
    started = monotonic()
    writer = _FrameWriter(config.crop_top)
    try:
        try:
            for i in range(1, config.pages + 1):
                logger.info("[%d/%d] capturing page", i, config.pages)
                frame = _page_frame(config, last, hold, before_capture)
                if last is not None and frame.digest == last:
                    # 上限まで待っても変わらない: 終端か、キーが届かなかった (Kindle 7.71 は
                    # ツールバーが出ている間ページ送りが効かない)。送り直して確かめる
                    logger.info("画面が変わらないので次ページキーを送り直します")
                    post_next_page(config.direction)
                    key_time = monotonic()
                    frame = _page_frame(config, last, hold, before_capture)
                    if frame.digest == last:
                        logger.info("終端を検出（前ページと同一）。%d ページで停止", len(captured))
                        end_detected = True
                        break

                if key_time is not None and _should_verify(i):
                    late = _late_redraw(frame, key_time, config)
                    if late is not None:
                        frame, delay = late
                        # 変化と変化の間隔 (= 待った時間 + その後に変わるまで) より長く待つ
                        hold = min(config.wait, max(hold, (hold + delay) * 1.5 + 0.05))
                        late_redraws += 1
                        logger.warning(
                            "%d 枚目は撮った %.2f 秒後に画面が遅れて変わりました。最後の画面を保存し、"
                            "以後は %.2f 秒変化が無いのを待ってから撮ります",
                            i,
                            delay,
                            hold,
                        )

                png_path = out_dir / f"page_{i:03d}.png"
                writer.submit(frame, png_path)
                captured.append(png_path)
                last = frame.digest
                if i < config.pages:
                    post_next_page(config.direction)
                    key_time = monotonic()
        finally:
            writer.close()
    except KeyboardInterrupt:
        logger.warning(
            "中断しました。%d/%d ページまで撮影済み。PNG は保持し、PDF は作成しません。",
            len(captured),
            config.pages,
        )
        return

    elapsed = monotonic() - started
    logger.info(
        "撮影 %d 枚 / %.0f 秒 (1 枚あたり %.2f 秒、遅れて変わったページ %d 枚、落ち着きの待ち %.2f 秒)",
        len(captured),
        elapsed,
        elapsed / max(1, len(captured)),
        late_redraws,
        hold,
    )
    _finish_book(config, out_dir, captured, auto_stop=True, end_detected=end_detected)


def _run_dry(config: CaptureConfig) -> None:
    dry_path = config.out / "dry_run.png"
    if config.background:
        _capture_background(config, dry_path)
        logger.info("saved: %s", dry_path)
        return
    activate_kindle()
    geom = _window_geometry(config)
    capture_rect(geom, dry_path)
    logger.info("window geometry: x=%d y=%d w=%d h=%d", geom.x, geom.y, geom.width, geom.height)
    logger.info("saved: %s", dry_path)


def _purge_old_pages(out_dir: Path) -> None:
    for p in out_dir.glob("page_*.png"):
        p.unlink()
