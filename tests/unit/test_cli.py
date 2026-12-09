import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import typer
from typer.testing import CliRunner

from kindle_cap.cli import capture, rebuild_pdf
from kindle_cap.config import Direction
from kindle_cap.keys import KeystrokeError
from kindle_cap.pdf import PdfBuildError
from kindle_cap.window import KindleActivationError, WindowGeometryError


@pytest.fixture(autouse=True)
def _reset_kindle_cap_logger() -> Iterator[None]:
    """各テスト後に `kindle_cap` ロガーをリセット（テスト間漏れ防止）。

    `_setup_logging` は handler を attach するため、複数テストで呼ばれると
    handler が累積し、FileHandler はファイルハンドルを開いたままになる。"""
    yield
    logger = logging.getLogger("kindle_cap")
    for handler in logger.handlers[:]:
        handler.close()
        logger.removeHandler(handler)
    logger.setLevel(logging.NOTSET)


runner = CliRunner()


def _make_app(func: Callable[..., None]) -> typer.Typer:
    app = typer.Typer()
    app.command()(func)
    return app


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_with_all_flags(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "test-book",
            "--direction",
            "rtl",
            "--out",
            str(tmp_path),
            "--foreground",
        ],
    )
    assert result.exit_code == 0, result.output
    config_arg = mock_run.call_args.args[0]
    assert config_arg.name == "test-book"
    assert config_arg.background is False
    assert config_arg.pages == 3000  # --max-pages 既定
    assert config_arg.direction.value == "rtl"
    assert config_arg.out == tmp_path
    assert config_arg.wait == 1.0
    assert config_arg.keep_png is True


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_prompts_when_name_missing(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--direction",
            "rtl",
            "--out",
            str(tmp_path),
        ],
        input="prompted-name\n",
    )
    assert result.exit_code == 0, result.output
    config_arg = mock_run.call_args.args[0]
    assert config_arg.name == "prompted-name"


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_dry_run_passed_through(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "ltr",
            "--out",
            str(tmp_path),
            "--dry-run",
        ],
    )
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.kwargs.get("dry_run") is True


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_no_keep_png(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "ltr",
            "--out",
            str(tmp_path),
            "--no-keep-png",
        ],
    )
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.args[0].keep_png is False


@patch("kindle_cap.cli.build_pdf")
def test_rebuild_pdf_writes_to_parent_with_dir_name(
    mock_build: MagicMock,
    tmp_path: Path,
) -> None:
    book = tmp_path / "my-book"
    book.mkdir()
    (book / "page_001.png").write_bytes(b"a")
    (book / "page_002.png").write_bytes(b"b")

    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(book)])

    assert result.exit_code == 0, result.output
    pngs_arg, out_arg = mock_build.call_args.args
    assert out_arg == tmp_path / "my-book.pdf"
    assert [p.name for p in pngs_arg] == ["page_001.png", "page_002.png"]


def test_rebuild_pdf_missing_dir_exits_nonzero(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist"
    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(missing)])
    assert result.exit_code != 0


# ---------------------------------------------------------------------------
# PdfBuildError (ディスク容量不足) のハンドリング
# ---------------------------------------------------------------------------


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_pdf_build_error_exits_nonzero_with_message(
    mock_run: MagicMock, tmp_path: Path
) -> None:
    """PDF 生成が ENOSPC で失敗したら exit 1 + 説明的メッセージを stderr に出す."""
    mock_run.side_effect = PdfBuildError("ディスク容量不足で PDF を作成できませんでした。")
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path)],
    )
    assert result.exit_code != 0
    assert "ディスク容量不足" in result.output


@patch("kindle_cap.cli.build_pdf")
def test_rebuild_pdf_build_error_exits_nonzero_with_message(
    mock_build: MagicMock, tmp_path: Path
) -> None:
    """rebuild_pdf でも ENOSPC は exit 1 + 説明的メッセージ."""
    mock_build.side_effect = PdfBuildError("ディスク容量不足で PDF を作成できませんでした。")
    book = tmp_path / "my-book"
    book.mkdir()
    (book / "page_001.png").write_bytes(b"a")

    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(book)])

    assert result.exit_code != 0
    assert "ディスク容量不足" in result.output


# ---------------------------------------------------------------------------
# --auto-direction フラグと排他バリデーション
# ---------------------------------------------------------------------------


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_auto_direction_routes_to_run_with_flag(
    mock_run: MagicMock,
    tmp_path: Path,
) -> None:
    """--auto-direction 単体指定で auto_direction=True、direction は None"""
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--auto-direction", "--out", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.kwargs.get("auto_direction") is True
    assert mock_run.call_args.args[0].direction is None


def test_capture_direction_and_auto_direction_conflict_exits_nonzero(
    tmp_path: Path,
) -> None:
    """--direction と --auto-direction の同時指定はエラー"""
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "rtl",
            "--auto-direction",
            "--out",
            str(tmp_path),
        ],
    )
    assert result.exit_code != 0
    assert "同時指定" in result.output


def test_capture_neither_direction_nor_auto_direction_exits_nonzero(
    tmp_path: Path,
) -> None:
    """--direction も --auto-direction も未指定はエラー"""
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--out", str(tmp_path)],
    )
    assert result.exit_code != 0
    assert "いずれか" in result.output


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_existing_direction_still_works(
    mock_run: MagicMock,
    tmp_path: Path,
) -> None:
    """後方互換: --direction rtl 単体で従来通り動く"""
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.args[0].direction is Direction.RTL
    assert mock_run.call_args.kwargs.get("auto_direction") is False


# ---------------------------------------------------------------------------
# ページ上限は指定不要（終端検出が常時 on、--max-pages は保険）
# ---------------------------------------------------------------------------


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_without_max_pages_uses_ceiling_and_auto_stop(
    mock_run: MagicMock, tmp_path: Path
) -> None:
    """--pages 相当の指定なしで撮れる。上限は既定 3000、終端検出は常時 on"""
    app = _make_app(capture)
    result = runner.invoke(app, ["--name", "x", "--auto-direction", "--out", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.args[0].pages == 3000
    assert mock_run.call_args.args[0].background is True  # 既定は背面撮影 (issue #84)
    assert mock_run.call_args.kwargs.get("auto_stop") is True
    assert mock_run.call_args.kwargs.get("auto_direction") is True

    result = runner.invoke(
        app, ["--name", "x", "--direction", "rtl", "--max-pages", "30", "--out", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.args[0].pages == 30
    assert mock_run.call_args.kwargs.get("auto_stop") is True


@pytest.mark.parametrize("legacy_flag", [["--pages", "100"], ["--auto-stop"]])
@patch("kindle_cap.cli.orchestrator_run")
def test_capture_rejects_removed_flags(
    mock_run: MagicMock, legacy_flag: list[str], tmp_path: Path
) -> None:
    """v0.8.0 で廃止した --pages / --auto-stop は黙って無視せずエラーにする"""
    app = _make_app(capture)
    result = runner.invoke(
        app, ["--name", "x", "--direction", "rtl", "--out", str(tmp_path), *legacy_flag]
    )
    assert result.exit_code != 0
    mock_run.assert_not_called()


# ---------------------------------------------------------------------------
# --pdf-jpeg-quality
# ---------------------------------------------------------------------------


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_pdf_jpeg_quality_default_is_none(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.args[0].pdf_jpeg_quality is None


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_pdf_jpeg_quality_passes_through(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "rtl",
            "--out",
            str(tmp_path),
            "--pdf-jpeg-quality",
            "80",
        ],
    )
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.args[0].pdf_jpeg_quality == 80


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_pdf_jpeg_quality_out_of_range_exits_nonzero(
    mock_run: MagicMock, tmp_path: Path
) -> None:
    """範囲外 (0 / 101) は CaptureConfig の validation で BadParameter になり exit 非 0."""
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "rtl",
            "--out",
            str(tmp_path),
            "--pdf-jpeg-quality",
            "0",
        ],
    )
    assert result.exit_code != 0
    assert not mock_run.called


@patch("kindle_cap.cli.build_pdf")
def test_rebuild_pdf_pdf_jpeg_quality_passes_through(mock_build: MagicMock, tmp_path: Path) -> None:
    book = tmp_path / "my-book"
    book.mkdir()
    (book / "page_001.png").write_bytes(b"a")
    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(book), "--pdf-jpeg-quality", "70"])
    assert result.exit_code == 0, result.output
    assert mock_build.call_args.kwargs.get("jpeg_quality") == 70


@patch("kindle_cap.cli.build_pdf")
def test_rebuild_pdf_pdf_jpeg_quality_default_is_none(
    mock_build: MagicMock, tmp_path: Path
) -> None:
    book = tmp_path / "my-book"
    book.mkdir()
    (book / "page_001.png").write_bytes(b"a")
    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(book)])
    assert result.exit_code == 0, result.output
    assert mock_build.call_args.kwargs.get("jpeg_quality") is None


# ---------------------------------------------------------------------------
# rebuild_pdf: ページ番号の数値順ソート (1000+ ページ書籍の回帰防止)
# ---------------------------------------------------------------------------


@patch("kindle_cap.cli.build_pdf")
def test_rebuild_pdf_orders_pngs_numerically_with_4digit_files(
    mock_build: MagicMock, tmp_path: Path
) -> None:
    """3 桁/4 桁混在の書籍 (>=1000 ページ) でも PNG が数値順に並ぶ。

    実際の bug: lex 順 sort だと page_1000.png が page_101.png より前に
    挿入され、PDF のページ順序が破綻していた。
    """
    book = tmp_path / "huge-book"
    book.mkdir()
    page_nums = [1, 9, 10, 100, 999, 1000, 1099, 1100, 1453]
    for n in page_nums:
        (book / f"page_{n:03d}.png").write_bytes(b"")

    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(book)])

    assert result.exit_code == 0, result.output
    pngs_arg = mock_build.call_args.args[0]
    received = [p.name for p in pngs_arg]
    expected = [f"page_{n:03d}.png" for n in page_nums]
    assert received == expected, (
        f"PNG が数値順に並んでいない:\n  expected: {expected}\n  got:      {received}"
    )


@patch("kindle_cap.cli.build_pdf")
def test_rebuild_pdf_orders_pngs_numerically_3digit_only(
    mock_build: MagicMock, tmp_path: Path
) -> None:
    """1000 ページ未満 (3 桁のみ) の書籍は数値順 == lex 順で従来通り."""
    book = tmp_path / "small-book"
    book.mkdir()
    for n in [1, 2, 50, 100, 999]:
        (book / f"page_{n:03d}.png").write_bytes(b"")

    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(book)])

    assert result.exit_code == 0, result.output
    pngs_arg = mock_build.call_args.args[0]
    assert [p.name for p in pngs_arg] == [
        "page_001.png",
        "page_002.png",
        "page_050.png",
        "page_100.png",
        "page_999.png",
    ]


# ---------------------------------------------------------------------------
# logging 設定: --verbose / --quiet / --log-file (issue #62)
# ---------------------------------------------------------------------------


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_default_log_level_is_info(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    assert logging.getLogger("kindle_cap").level == logging.INFO


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_verbose_sets_debug_level(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "rtl",
            "--out",
            str(tmp_path),
            "--verbose",
        ],
    )
    assert result.exit_code == 0, result.output
    assert logging.getLogger("kindle_cap").level == logging.DEBUG


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_verbose_short_flag(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path), "-v"],
    )
    assert result.exit_code == 0, result.output
    assert logging.getLogger("kindle_cap").level == logging.DEBUG


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_quiet_sets_warning_level(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "rtl",
            "--out",
            str(tmp_path),
            "--quiet",
        ],
    )
    assert result.exit_code == 0, result.output
    assert logging.getLogger("kindle_cap").level == logging.WARNING


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_quiet_short_flag(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path), "-q"],
    )
    assert result.exit_code == 0, result.output
    assert logging.getLogger("kindle_cap").level == logging.WARNING


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_verbose_and_quiet_conflict_exits_nonzero(
    mock_run: MagicMock, tmp_path: Path
) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "rtl",
            "--out",
            str(tmp_path),
            "--verbose",
            "--quiet",
        ],
    )
    assert result.exit_code != 0
    assert "同時指定" in result.output


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_log_file_adds_file_handler(mock_run: MagicMock, tmp_path: Path) -> None:
    log_path = tmp_path / "kc.log"
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "rtl",
            "--out",
            str(tmp_path),
            "--log-file",
            str(log_path),
        ],
    )
    assert result.exit_code == 0, result.output
    logger = logging.getLogger("kindle_cap")
    file_handlers = [h for h in logger.handlers if isinstance(h, logging.FileHandler)]
    assert any(Path(h.baseFilename) == log_path for h in file_handlers)


@patch("kindle_cap.cli.build_pdf")
def test_rebuild_pdf_verbose_sets_debug_level(mock_build: MagicMock, tmp_path: Path) -> None:
    book = tmp_path / "bk"
    book.mkdir()
    (book / "page_001.png").write_bytes(b"a")
    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(book), "--verbose"])
    assert result.exit_code == 0, result.output
    assert logging.getLogger("kindle_cap").level == logging.DEBUG


@patch("kindle_cap.cli.build_pdf")
def test_rebuild_pdf_quiet_sets_warning_level(mock_build: MagicMock, tmp_path: Path) -> None:
    book = tmp_path / "bk"
    book.mkdir()
    (book / "page_001.png").write_bytes(b"a")
    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(book), "--quiet"])
    assert result.exit_code == 0, result.output
    assert logging.getLogger("kindle_cap").level == logging.WARNING


@patch("kindle_cap.cli.build_pdf")
def test_rebuild_pdf_verbose_and_quiet_conflict_exits_nonzero(
    mock_build: MagicMock, tmp_path: Path
) -> None:
    book = tmp_path / "bk"
    book.mkdir()
    (book / "page_001.png").write_bytes(b"a")
    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(book), "--verbose", "--quiet"])
    assert result.exit_code != 0
    assert "同時指定" in result.output


@patch("kindle_cap.cli.build_pdf")
def test_rebuild_pdf_log_file_adds_file_handler(mock_build: MagicMock, tmp_path: Path) -> None:
    log_path = tmp_path / "kc.log"
    book = tmp_path / "bk"
    book.mkdir()
    (book / "page_001.png").write_bytes(b"a")
    app = _make_app(rebuild_pdf)
    result = runner.invoke(app, [str(book), "--log-file", str(log_path)])
    assert result.exit_code == 0, result.output
    logger = logging.getLogger("kindle_cap")
    file_handlers = [h for h in logger.handlers if isinstance(h, logging.FileHandler)]
    assert any(Path(h.baseFilename) == log_path for h in file_handlers)


# ---------------------------------------------------------------------------
# 新規 custom exception のハンドリング (issue #62)
# ---------------------------------------------------------------------------


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_window_geometry_error_exits_nonzero(mock_run: MagicMock, tmp_path: Path) -> None:
    """WindowGeometryError は exit 1 + メッセージを stderr に出して終わる (traceback ではない)"""
    mock_run.side_effect = WindowGeometryError(
        "osascript geometry probe failed (exit 1): isn't running"
    )
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path)],
    )
    assert result.exit_code != 0
    assert "isn't running" in result.output


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_kindle_activation_error_exits_nonzero(mock_run: MagicMock, tmp_path: Path) -> None:
    mock_run.side_effect = KindleActivationError("osascript activate failed (exit 1): some error")
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path)],
    )
    assert result.exit_code != 0
    assert "activate failed" in result.output


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_keystroke_error_exits_nonzero(mock_run: MagicMock, tmp_path: Path) -> None:
    mock_run.side_effect = KeystrokeError("osascript keystroke failed (exit 1): some error")
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path)],
    )
    assert result.exit_code != 0
    assert "keystroke failed" in result.output


# ---------------------------------------------------------------------------
# --crop-top (issue #69)
# ---------------------------------------------------------------------------


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_crop_top_default_is_zero(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path)],
    )
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.args[0].crop_top == 0


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_crop_top_passes_through(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "rtl",
            "--out",
            str(tmp_path),
            "--crop-top",
            "28",
        ],
    )
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.args[0].crop_top == 28


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_crop_top_negative_exits_nonzero(mock_run: MagicMock, tmp_path: Path) -> None:
    app = _make_app(capture)
    result = runner.invoke(
        app,
        [
            "--name",
            "x",
            "--direction",
            "rtl",
            "--out",
            str(tmp_path),
            "--crop-top",
            "-1",
        ],
    )
    assert result.exit_code != 0
    assert not mock_run.called


@patch("kindle_cap.cli.orchestrator_run")
def test_capture_value_error_from_orchestrator_exits_one(
    mock_run: MagicMock, tmp_path: Path
) -> None:
    """crop_top がウィンドウ高さ以上のとき orchestrator が ValueError を投げる。traceback ではなく exit 1."""
    mock_run.side_effect = ValueError("crop_top must be smaller than window height")
    app = _make_app(capture)
    result = runner.invoke(
        app,
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path)],
    )
    assert result.exit_code == 1
    assert not isinstance(result.exception, ValueError)


# ---------------------------------------------------------------------------
# --pdf-gray-levels
# ---------------------------------------------------------------------------


@patch("kindle_cap.cli.build_pdf")
@patch("kindle_cap.cli.orchestrator_run")
def test_pdf_gray_levels_reaches_capture_config_and_rebuild(
    mock_run: MagicMock, mock_build: MagicMock, tmp_path: Path
) -> None:
    """撮影 (kindle-cap) と PDF の作り直し (kindle-cap-pdf) の両方で指定できる。
    撮影済みの本も、PNG から作り直せば小さくできる。"""
    result = runner.invoke(
        _make_app(capture),
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path), "--pdf-gray-levels", "16"],
    )
    assert result.exit_code == 0, result.output
    assert mock_run.call_args.args[0].pdf_gray_levels == 16

    book = tmp_path / "my-book"
    book.mkdir()
    (book / "page_001.png").write_bytes(b"a")
    result = runner.invoke(_make_app(rebuild_pdf), [str(book), "--pdf-gray-levels", "16"])
    assert result.exit_code == 0, result.output
    assert mock_build.call_args.kwargs.get("gray_levels") == 16

    # PNG が持てない階調は、撮影を始める前に弾く
    mock_run.reset_mock()
    result = runner.invoke(
        _make_app(capture),
        ["--name", "x", "--direction", "rtl", "--out", str(tmp_path), "--pdf-gray-levels", "3"],
    )
    assert result.exit_code != 0
    assert not mock_run.called
