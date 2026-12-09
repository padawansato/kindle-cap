"""Typer-based CLI entry points for kindle_cap."""

import hashlib
import logging
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from time import sleep
from typing import Any

import typer

from .batch import run_all, select_books
from .capture import capture_rect
from .config import GRAY_LEVEL_BITS, CaptureConfig, Direction
from .keys import KeystrokeError
from .orchestrator import run as orchestrator_run
from .pdf import PdfBuildError, build_pdf
from .preflight import PreflightError
from .window import KindleActivationError, WindowGeometryError

logger = logging.getLogger(__name__)

# `page_{n:03d}.png` で生成された PNG を **数値順** に並べるためのキー。
# 書籍が 1000 ページを超えると 3 桁と 4 桁が混在し、辞書順 sort では
# `page_1000.png` が `page_101.png` より先に来てしまうため数値で比較する。
_PAGE_NUM_RE = re.compile(r"page_(\d+)\.png$")
_LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def _page_num(p: Path) -> int:
    m = _PAGE_NUM_RE.match(p.name)
    return int(m.group(1)) if m else 0


def _setup_logging(*, verbose: bool, quiet: bool, log_file: Path | None) -> None:
    """`kindle_cap` ロガーに StreamHandler (stderr) と optional FileHandler を attach。

    `logging.basicConfig` は root logger を触るため避け、`kindle_cap` 名前空間
    のみ操作する。既存ハンドラはクリアしてから設定 (同一プロセス内での再呼出に対応)。"""
    if verbose and quiet:
        raise typer.BadParameter(
            "--verbose と --quiet は同時指定できません",
            param_hint="--verbose / --quiet",
        )
    level = logging.DEBUG if verbose else (logging.WARNING if quiet else logging.INFO)

    logger = logging.getLogger("kindle_cap")
    logger.setLevel(level)
    for handler in logger.handlers[:]:
        handler.close()
        logger.removeHandler(handler)

    formatter = logging.Formatter(_LOG_FORMAT)
    stream_handler = logging.StreamHandler(sys.stderr)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    if log_file is not None:
        file_handler = logging.FileHandler(log_file)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)


def capture(
    direction: Direction | None = typer.Option(
        None,
        "--direction",
        help="rtl=右綴じ、ltr=左綴じ（--auto-direction を使う場合は不要）",
        case_sensitive=False,
    ),
    auto_direction: bool = typer.Option(
        False,
        "--auto-direction",
        help="表紙起点で direction を試写判定（rtl/ltr の手動指定が不要）",
    ),
    name: str = typer.Option(
        None,
        "--name",
        help="書籍名（出力ディレクトリ名）。未指定時はプロンプトで聞きます",
    ),
    wait: float = typer.Option(
        1.0,
        "--wait",
        help=(
            "ページ送りの後、画面が変わるのを待つ上限秒。背面撮影 (既定) は画面が変わって"
            "落ち着いたらすぐ撮るので、ふつうは上限まで待たない。--foreground では毎ページこの秒数待つ"
        ),
    ),
    out: Path = typer.Option(Path("output"), "--out", help="出力先ディレクトリ"),
    keep_png: bool = typer.Option(
        True,
        "--keep-png/--no-keep-png",
        help="中間 PNG を保持",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="1 枚だけ撮影し PDF は作らない",
    ),
    max_pages: int = typer.Option(
        3000,
        "--max-pages",
        help=(
            "1 冊あたりの撮影上限 (保険)。末尾は連続する 2 ページが同一になったことで"
            "自動検出して停止するので、通常は指定不要"
        ),
    ),
    pdf_jpeg_quality: int | None = typer.Option(
        None,
        "--pdf-jpeg-quality",
        help=(
            "PDF 埋め込み画像を JPEG quality N (1-100) で再圧縮。"
            "未指定時は lossless PNG 埋め込み (~10x サイズ)。"
            "テキスト書籍は 80 程度推奨"
        ),
    ),
    pdf_gray_levels: int | None = typer.Option(
        None,
        "--pdf-gray-levels",
        help=(
            "色のないページ (文字だけのページ) を N 階調のグレー PNG で PDF に埋め込む "
            "(2/4/16/256)。16 なら JPEG quality 80 の約半分のサイズで、文字の輪郭も崩れない。"
            "色のあるページは --pdf-jpeg-quality の指定に従う"
        ),
    ),
    progress: bool = typer.Option(
        False,
        "--progress/--no-progress",
        help=(
            "--pdf-jpeg-quality 指定時の JPEG 変換ループ進捗を tqdm で stderr に"
            "表示 (1000+ ページ書籍向け、issue #53)"
        ),
    ),
    crop_top: int = typer.Option(
        0,
        "--crop-top",
        help=(
            "撮影矩形の上端から削る量 (論理ポイント)。System Events のウィンドウ frame は"
            "タイトルバー (信号機ボタン) を含むため、固定型書籍で写り込む場合に指定。"
            "まず --dry-run で値を確認 (issue #69)"
        ),
    ),
    background: bool = typer.Option(
        True,
        "--background/--foreground",
        help=(
            "--background (既定): Kindle を前面に出さず、他の窓の裏に置いたまま撮る。"
            "Mac を使いながら回せるが、Kindle の窓を隠す・最小化する・別のデスクトップに"
            "移すと撮れないので表示されるまで待つ。--foreground は従来の前面撮影 (issue #84)"
        ),
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="DEBUG レベルログを有効化（osascript の cmd/stdout/stderr が見える）",
    ),
    quiet: bool = typer.Option(
        False,
        "--quiet",
        "-q",
        help="WARNING 以上のみ出力（進捗ログを抑制）",
    ),
    log_file: Path | None = typer.Option(
        None,
        "--log-file",
        help="指定時はログをファイルにも記録（長時間ジョブの保険）",
    ),
) -> None:
    _setup_logging(verbose=verbose, quiet=quiet, log_file=log_file)
    if direction is not None and auto_direction:
        raise typer.BadParameter(
            "--direction と --auto-direction は同時指定できません",
            param_hint="--direction / --auto-direction",
        )
    if direction is None and not auto_direction:
        raise typer.BadParameter(
            "--direction または --auto-direction のいずれかを指定してください",
            param_hint="--direction / --auto-direction",
        )

    if name is None:
        name = typer.prompt("書籍名 (出力ディレクトリ名)")

    try:
        config = CaptureConfig(
            name=name,
            pages=max_pages,
            direction=direction,
            wait=wait,
            out=out,
            keep_png=keep_png,
            pdf_jpeg_quality=pdf_jpeg_quality,
            pdf_gray_levels=pdf_gray_levels,
            progress=progress,
            crop_top=crop_top,
            background=background,
        )
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e

    try:
        orchestrator_run(
            config,
            dry_run=dry_run,
            auto_stop=True,
            auto_direction=auto_direction,
            before_capture=_sheet_dismisser(),
        )
    except (
        PreflightError,
        PdfBuildError,
        WindowGeometryError,
        KindleActivationError,
        KeystrokeError,
        ValueError,  # crop_top >= ウィンドウ高さ など、実機で初めて分かる設定不整合 (issue #69)
    ) as e:
        logger.error("%s", e)
        raise typer.Exit(code=1) from e


def _sheet_dismisser() -> Callable[[], bool]:
    """各ページの撮影直前に、リーダーに被さるシート (読書位置の同期など) を閉じる hook.

    シートを閉じて画面を変えたら True を返す (背面撮影は閉じた後の画面を撮り直す)。
    AX (PyObjC) は初回呼び出し時に遅延初期化する。アクセシビリティ権限が無いなどで
    使えなければ一度だけ警告して以後は何もしない (撮影自体は続ける) (issue #86)。
    """
    from . import ax, library

    state: dict[str, Any] = {"app": None, "disabled": False}

    def hook() -> bool:
        if state["disabled"]:
            return False
        try:
            if state["app"] is None:
                state["app"] = ax.app_element()
            return library.dismiss_sheet(state["app"])
        except ax.KindleAXError as e:
            logger.warning("シートの自動クローズを無効化します: %s", e)
            state["disabled"] = True
            return False

    return hook


def rebuild_pdf(
    directory: Path = typer.Argument(
        ...,
        exists=True,
        file_okay=False,
        dir_okay=True,
        readable=True,
        help="page_*.png を含むディレクトリ",
    ),
    pdf_jpeg_quality: int | None = typer.Option(
        None,
        "--pdf-jpeg-quality",
        help=(
            "PDF 埋め込み画像を JPEG quality N (1-100) で再圧縮。未指定時は lossless PNG 埋め込み"
        ),
    ),
    pdf_gray_levels: int | None = typer.Option(
        None,
        "--pdf-gray-levels",
        help=(
            "色のないページ (文字だけのページ) を N 階調のグレー PNG で PDF に埋め込む "
            "(2/4/16/256)。16 なら JPEG quality 80 の約半分のサイズで、文字の輪郭も崩れない。"
            "色のあるページは --pdf-jpeg-quality の指定に従う"
        ),
    ),
    progress: bool = typer.Option(
        False,
        "--progress/--no-progress",
        help=(
            "--pdf-jpeg-quality 指定時の JPEG 変換ループ進捗を tqdm で stderr に"
            "表示 (1000+ ページ書籍向け、issue #53)"
        ),
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="DEBUG レベルログを有効化",
    ),
    quiet: bool = typer.Option(
        False,
        "--quiet",
        "-q",
        help="WARNING 以上のみ出力",
    ),
    log_file: Path | None = typer.Option(
        None,
        "--log-file",
        help="指定時はログをファイルにも記録",
    ),
) -> None:
    _setup_logging(verbose=verbose, quiet=quiet, log_file=log_file)
    pngs = sorted(directory.glob("page_*.png"), key=_page_num)
    if not pngs:
        typer.echo(f"[エラー] {directory} に page_*.png が見つかりません", err=True)
        raise typer.Exit(code=1)
    out_path = directory.parent / f"{directory.name}.pdf"
    try:
        build_pdf(
            pngs,
            out_path,
            jpeg_quality=pdf_jpeg_quality,
            gray_levels=pdf_gray_levels,
            progress=progress,
        )
    except (PdfBuildError, ValueError) as e:
        logger.error("%s", e)
        raise typer.Exit(code=1) from e
    logger.info("PDF を作成しました: %s", out_path)


def capture_all(
    out: Path = typer.Option(Path("output"), "--out", help="出力先ディレクトリ"),
    wait: float = typer.Option(
        1.0,
        "--wait",
        help=(
            "ページ送りの後、画面が変わるのを待つ上限秒。背面撮影 (既定) は画面が変わって"
            "落ち着いたらすぐ撮るので、ふつうは上限まで待たない。--foreground では毎ページこの秒数待つ"
        ),
    ),
    list_only: bool = typer.Option(
        False, "--list", help="ライブラリの書籍を列挙して終了 (撮影しない)"
    ),
    only: str | None = typer.Option(None, "--only", help="タイトルの部分一致で対象を絞る"),
    limit: int | None = typer.Option(
        None, "--limit", help="撮影する冊数の上限 (スキップは数えない)"
    ),
    include_pdf: bool = typer.Option(
        False, "--include-pdf", help="Send to Kindle した PDF も撮影する (既定は飛ばす)"
    ),
    max_pages: int = typer.Option(
        3000, "--max-pages", help="1 冊あたりの撮影上限。末尾は同一ページ連続で自動検出する"
    ),
    pdf_jpeg_quality: int | None = typer.Option(
        None,
        "--pdf-jpeg-quality",
        help="PDF 埋め込み画像を JPEG quality N (1-100) で再圧縮。テキスト書籍は 80 程度推奨",
    ),
    pdf_gray_levels: int | None = typer.Option(
        None,
        "--pdf-gray-levels",
        help=(
            "色のないページ (文字だけのページ) を N 階調のグレー PNG で PDF に埋め込む "
            "(2/4/16/256)。16 なら JPEG quality 80 の約半分のサイズで、文字の輪郭も崩れない。"
            "色のあるページは --pdf-jpeg-quality の指定に従う"
        ),
    ),
    progress: bool = typer.Option(
        False, "--progress/--no-progress", help="JPEG 変換ループの進捗を表示"
    ),
    crop_top: int = typer.Option(
        0, "--crop-top", help="撮影矩形の上端から削る量 (論理ポイント、issue #69)"
    ),
    background: bool = typer.Option(
        True,
        "--background/--foreground",
        help=(
            "--background (既定): 撮影ループ中は Kindle を前面に出さない。本を開く・閉じる・"
            "先頭に戻す工程だけ一瞬前面に出る。--foreground は従来どおり (issue #84)"
        ),
    ),
    restore_position: bool = typer.Option(
        True,
        "--restore-position/--no-restore-position",
        help=(
            "--restore-position (既定): 本を開いた直後の読書位置を記録し、撮影後に"
            "「次の位置No.に移動」で元の位置へ戻してから閉じる。位置が読めない (表紙) "
            "本は先頭のまま"
        ),
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="DEBUG レベルログを有効化"),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="WARNING 以上のみ出力"),
    log_file: Path | None = typer.Option(
        None, "--log-file", help="指定時はログをファイルにも記録（長時間ジョブの保険）"
    ),
) -> None:
    """Kindle.app のライブラリにある書籍を順に開き、先頭に戻して全ページ撮影 → PDF にする.

    本を手で選んで 1 ページ目を開く準備は不要。既に `<out>/<書籍名>.pdf` がある本は
    飛ばすので、中断しても再実行で続きから進む。撮影した本の読書位置は、既定で
    撮影前の位置に戻す (`--no-restore-position` なら末尾に移ったまま)。
    サンプル本は書籍情報シートが割り込むなど挙動が違うので対象外。
    """
    _setup_logging(verbose=verbose, quiet=quiet, log_file=log_file)
    # 1 冊ごとの CaptureConfig で弾くと、本を開いて先頭に戻した後の失敗が全冊ぶん続く
    if pdf_gray_levels is not None and pdf_gray_levels not in GRAY_LEVEL_BITS:
        raise typer.BadParameter(
            f"--pdf-gray-levels は {sorted(GRAY_LEVEL_BITS)} のどれかにしてください"
        )
    # PyObjC (アクセシビリティ API) はこのコマンドでしか使わないので遅延 import
    from . import ax, library
    from .background import post_key, wait_for_new_frame
    from .reader import Status, goto_slack, parse_status, rewind_to_start
    from .reader import restore_position as restore_reading_position
    from .window import get_window_geometry

    try:
        app = ax.app_element()
    except ax.KindleAXError as e:
        logger.error("%s", e)
        raise typer.Exit(code=1) from e
    library.bring_to_front(app)
    sleep(0.2)

    def geometry() -> tuple[int, int, int, int]:
        g = get_window_geometry()
        return (g.x, g.y, g.width, g.height)

    if library.in_reader(app):
        logger.info("リーダーが開いているのでライブラリに戻します")
        library.close_book(app, geometry=geometry())

    books = library.list_books(app)
    if list_only:
        for book, name, reason in select_books(books, out=out, include_pdf=include_pdf, only=only):
            state = (
                f"{book.progress_pct}%"
                if book.progress_pct is not None
                else ("DL済" if book.downloaded else "未DL")
            )
            mark = f"  → skip ({reason})" if reason else ""
            typer.echo(f"{state:>4} | {book.title} | {book.author} | {' '.join(book.tags)}{mark}")
            if name != book.title:
                typer.echo(f"       出力名: {name}")
        typer.echo(f"{len(books)} 冊")
        return

    def read_statuses() -> list[Status]:
        """chrome を出して、ステータスに並んでいる位置をすべて読む.

        Kindle 7.71 では位置移動の後、移動前の位置も「戻り先の印」として並ぶ。画面上の
        左から右の順に並び、どれが現在位置かは 1 回の読み取りでは分からない (実測)。"""
        g = geometry()
        library.dismiss_sheet(app)

        def shown() -> list[Status]:
            texts = [ax.description(el) for el in ax.find(app, "AXStaticText", lambda d: True)]
            return [st for t in texts if (st := parse_status(t)) is not None]

        statuses: list[Status] = []
        for _ in range(3):
            ax.sweep_mouse(*g)
            statuses = shown()
            if statuses:
                break
            if library.chrome_visible(app):
                # chrome は出ているのにステータス文が無い = 表紙など番号の無いページ。
                # 掃き直しても出ないので、描画待ちを 1 回だけ挟んで切り上げる
                sleep(0.3)
                statuses = shown()
                break
        # Escape は Kindle の pid 宛てに送る (前面のアプリ宛てだと、ユーザーが別のアプリに
        # 切り替えた瞬間にそちらへ届く)。消えるまで確かめる
        library.hide_chrome(app)
        ax.park_mouse(*g)
        sleep(0.4)
        return statuses

    def read_positions() -> list[int]:
        return [current for _total, current in read_statuses()]

    def read_status() -> Status | None:
        """現在位置。番号が 2 種類以上並んでいると (戻り先の印) どれが現在位置か
        決められないので None."""
        statuses = read_statuses()
        if len({current for _total, current in statuses}) == 1:
            return statuses[0]
        if statuses:
            logger.info(
                "ステータスに番号が複数並んでいて (%s) 現在位置を特定できません",
                [current for _total, current in statuses],
            )
        return None

    def page_hash() -> str:
        library.dismiss_sheet(app)
        # chrome が出ている間はページ送りキーが効かない (Kindle 7.71)。画面の比較にも写り込む
        library.hide_chrome(app)
        with tempfile.TemporaryDirectory() as td:
            png = Path(td) / "probe.png"
            capture_rect(get_window_geometry(), png)
            return hashlib.md5(png.read_bytes()).hexdigest()

    # 直前に撮った本で、位置移動の着地を目的の画面とみなす許容幅 (撮影できなければ既定)
    default_slack = goto_slack([], 0)
    restore_slack = default_slack

    # 先頭戻しの画面比較 (背面撮影)。キーを送った後は、決め打ちで待つ代わりに画面が変わって
    # 落ち着くのを待つ。1 押下あたり約 1.2 秒 (osascript のキー送信 + 待ち 0.5 秒 +
    # screencapture) かかっていたのを縮める
    rewind_wait = max(0.4, wait * 0.5)
    rewind_state: dict[str, Any] = {"last": None, "pressed": False}

    def fast_press(key: int) -> None:
        post_key(key)
        rewind_state["pressed"] = True

    def fast_page_hash() -> str:
        library.dismiss_sheet(app)
        library.hide_chrome(app)
        frame = wait_for_new_frame(
            rewind_state["last"] if rewind_state["pressed"] else None,
            timeout=rewind_wait,
            hold=0.1,
        )
        if frame is None:
            raise RuntimeError("Kindle の窓が画面上にありません (隠した / 最小化した)")
        rewind_state["last"] = frame.digest
        rewind_state["pressed"] = False
        return frame.digest

    def capture_book(book: library.Book, name: str) -> None:
        nonlocal restore_slack
        restore_slack = default_slack
        library.bring_to_front(app)
        library.dismiss_sheet(app)
        rewind_state.update(last=None, pressed=False)
        direction = rewind_to_start(
            press=fast_press if background else ax.key_code,
            page_hash=fast_page_hash if background else page_hash,
            read_positions=read_positions,
            sleeper=(lambda _seconds: None) if background else sleep,
            wait=rewind_wait,
        )
        logger.info("先頭に戻しました (direction=%s)", direction.value)
        library.dismiss_sheet(app)
        ax.park_mouse(*geometry())
        config = CaptureConfig(
            name=name,
            pages=max_pages,
            direction=direction,
            wait=wait,
            out=out,
            keep_png=True,
            pdf_jpeg_quality=pdf_jpeg_quality,
            pdf_gray_levels=pdf_gray_levels,
            progress=progress,
            crop_top=crop_top,
            background=background,
        )

        def before_capture() -> bool:
            """シートやツールバーを片付ける。片付けて画面を変えたら True (撮り直してもらう)."""
            changed = False
            # サンプル末尾などで被さるシートを閉じる。閉じた直後は chrome が出るので隠す。
            # background では osascript の key code (前面アプリに届く) とマウス移動を避け、
            # pid 宛ての Escape だけ送る
            if library.dismiss_sheet(app):
                if background:
                    post_key(ax._KEY_ESCAPE)
                else:
                    ax.press_escape()
                    ax.park_mouse(*geometry())
                sleep(0.5)
                changed = True
            # ユーザーのマウスが窓の上端を通ると chrome が出て居座る。写り込むうえ、
            # Kindle 7.71 では次ページキーが効かなくなるので、毎ページ確かめて隠す
            if library.hide_chrome(app):
                logger.info("ツールバーが出ていたので隠しました")
                changed = True
            return changed

        orchestrator_run(config, auto_stop=True, before_capture=before_capture)
        n_pages = len(list((out / name).glob("page_*.png")))
        if n_pages < 2:
            (out / f"{name}.pdf").unlink(missing_ok=True)
            raise RuntimeError(
                f"{n_pages} ページしか撮れていません (ページ送りが効いていない可能性)。PDF は削除しました"
            )
        # 末尾まで撮れたかを後から確かめる手がかり (総ページ数は Kindle 7.71 では読めない)
        end_positions = front(read_positions)
        logger.info("撮影終了時の位置: %s (%d 枚)", end_positions, n_pages)
        restore_slack = goto_slack(end_positions, n_pages)

    def front[T](read: Callable[[], T]) -> T:
        # ステータスの読み取り (マウスを窓の上端へ動かして chrome を出す) は、Kindle の窓が
        # 前面に無いと届かない。背面撮影の後はユーザーの別アプリが前面にいることがある (issue #84)
        library.bring_to_front(app)
        return read()

    def save_position() -> Status | None:
        saved = front(read_status)
        logger.info("撮影前の読書位置: %s", saved)
        return saved

    def restore(saved: Status | None) -> None:
        restore_reading_position(
            saved,
            goto=lambda n: library.goto_location(app, n, geometry=geometry()),
            read_positions=lambda: front(read_positions),
            slack=restore_slack,
        )

    results = run_all(
        books,
        out=out,
        include_pdf=include_pdf,
        only=only,
        limit=limit,
        open_book=lambda b: library.open_book(app, b),
        close_book=lambda: library.close_book(app, geometry=geometry()),
        capture_book=capture_book,
        save_position=save_position if restore_position else None,
        restore_position=restore if restore_position else None,
        in_reader=lambda: library.in_reader(app),
    )
    captured = [r for r in results if r.status == "captured"]
    failed = [r for r in results if r.status == "failed"]
    skipped = [r for r in results if r.status == "skipped"]
    logger.info("完了: 撮影 %d / スキップ %d / 失敗 %d", len(captured), len(skipped), len(failed))
    for r in failed:
        logger.error("失敗: %s: %s", r.book.title, r.error)
    if failed:
        raise typer.Exit(code=1)


def run_capture() -> None:
    typer.run(capture)


def run_capture_all() -> None:
    typer.run(capture_all)


def run_rebuild_pdf() -> None:
    typer.run(rebuild_pdf)
