import logging
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from kindle_cap.config import CaptureConfig, Direction, Geometry
from kindle_cap.orchestrator import _capture_book, _image_hash, run
from kindle_cap.preflight import PreflightError
from kindle_cap.window import WindowGeometryError

_GEOM = Geometry(x=0, y=0, width=100, height=100)


def _config(tmp_path: Path, **overrides: Any) -> CaptureConfig:
    base: dict[str, Any] = dict(
        name="bk",
        pages=3,
        direction=Direction.RTL,
        wait=0.0,
        out=tmp_path,
        keep_png=True,
        background=False,  # 既存テストは前面撮影の経路を見る。background は専用テストで
    )
    base.update(overrides)
    return CaptureConfig(**base)


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_three_pages_calls_each_step_correctly(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    mock_geom.return_value = _GEOM
    run(_config(tmp_path, pages=3))
    assert mock_pre.call_count == 1
    assert mock_act.call_count == 3
    assert mock_geom.call_count == 3
    assert mock_cap.call_count == 3
    assert mock_send.call_count == 2  # 最終ページ後は送らない
    mock_pdf.assert_called_once()


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_dry_run_takes_one_shot_and_skips_pdf(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    mock_geom.return_value = _GEOM
    run(_config(tmp_path), dry_run=True)
    assert mock_cap.call_count == 1
    assert mock_send.call_count == 0
    mock_pdf.assert_not_called()


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_dry_run_writes_to_dry_run_png(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    mock_geom.return_value = _GEOM
    run(_config(tmp_path), dry_run=True)
    out_path = mock_cap.call_args[0][1]
    assert out_path.name == "dry_run.png"


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_keyboard_interrupt_keeps_partial_and_skips_pdf(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    mock_geom.return_value = _GEOM
    mock_cap.side_effect = [None, KeyboardInterrupt(), None]
    run(_config(tmp_path, pages=5))
    mock_pdf.assert_not_called()


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_deletes_existing_pngs_before_capture(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    mock_geom.return_value = _GEOM
    out_dir = tmp_path / "bk"
    out_dir.mkdir()
    stale = out_dir / "page_999.png"
    stale.write_bytes(b"old")
    run(_config(tmp_path, pages=2, name="bk"))
    assert not stale.exists()


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_no_keep_png_removes_pngs_after_pdf(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    mock_geom.return_value = _GEOM

    def touch(geom: Geometry, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")

    mock_cap.side_effect = touch
    run(_config(tmp_path, pages=2, keep_png=False))
    assert not (tmp_path / "bk" / "page_001.png").exists()
    assert not (tmp_path / "bk" / "page_002.png").exists()


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_writes_pdf_to_out_root(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    mock_geom.return_value = _GEOM
    run(_config(tmp_path, name="hello", pages=2))
    pdf_path = mock_pdf.call_args[0][1]
    assert pdf_path == tmp_path / "hello.pdf"


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_prints_progress_for_each_page(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """長尺キャプチャの UX として、各ページごとに進捗ログを出すこと"""
    mock_geom.return_value = _GEOM
    caplog.set_level(logging.INFO, logger="kindle_cap")
    run(_config(tmp_path, pages=3))
    assert "1/3" in caplog.text
    assert "2/3" in caplog.text
    assert "3/3" in caplog.text


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_progress_reflects_actual_page_count(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """N ページ指定なら 'N/N' まで含まれること（最終ページの進捗が抜けないこと）"""
    mock_geom.return_value = _GEOM
    caplog.set_level(logging.INFO, logger="kindle_cap")
    run(_config(tmp_path, pages=10))
    assert "10/10" in caplog.text


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_dry_run_does_not_print_progress_count(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """dry-run はループしないので 1/N 形式の進捗は出ない"""
    mock_geom.return_value = _GEOM
    caplog.set_level(logging.INFO, logger="kindle_cap")
    run(_config(tmp_path, pages=1), dry_run=True)
    assert "1/1" not in caplog.text


# ---------------------------------------------------------------------------
# auto-stop: 連続する重複ページで終端検出
# ---------------------------------------------------------------------------


def _capture_factory_with_termination(unique_pages: int) -> Any:
    """unique_pages 枚目までは別内容、それ以降は最後の内容を繰り返す側"""
    counter = {"n": 0}

    def _capture(geom: Geometry, path: Path) -> None:
        counter["n"] += 1
        path.parent.mkdir(parents=True, exist_ok=True)
        if counter["n"] <= unique_pages:
            path.write_bytes(f"page-{counter['n']}".encode())
        else:
            path.write_bytes(f"page-{unique_pages}".encode())

    return _capture


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_auto_stop_halts_on_duplicate_consecutive_pages(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """3 ユニークページの後に同一ページ繰り返し → auto-stop で 3 ページのみ取る"""
    mock_geom.return_value = _GEOM
    mock_cap.side_effect = _capture_factory_with_termination(unique_pages=3)
    run(_config(tmp_path, pages=20), auto_stop=True)
    pngs_arg = mock_pdf.call_args[0][0]
    assert len(pngs_arg) == 3


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_auto_stop_confirms_end_when_a_page_does_not_change_once(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """同じ画面が 1 回続いただけでは終端と決めない。Kindle 7.71 はツールバーが出ている間
    ページ送りキーが効かず (実測)、描画が遅れて前の画面を撮ることもある。待って撮り直し、
    それでも同じならキーを送り直して、なお同じときだけ終端とする。ページは飛ばさない。"""
    mock_geom.return_value = _GEOM
    n_pages = 6
    pos = 0
    sends = 0
    stale = False  # 直前のキーは効いたが、次の 1 枚にはまだ前の画面が写る

    def _send(direction: Direction) -> None:
        nonlocal pos, sends, stale
        sends += 1
        if sends == 2:  # キーが届かない (ツールバーが出ていた)
            return
        if sends == 4:  # キーは効いたが描画が遅い
            stale = True
        pos = min(pos + 1, n_pages - 1)

    def _capture(geom: Geometry, path: Path) -> None:
        nonlocal stale
        shown = pos - 1 if stale else pos
        stale = False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"page-{shown}".encode())

    mock_send.side_effect = _send
    mock_cap.side_effect = _capture
    run(_config(tmp_path, pages=50), auto_stop=True)

    pngs = mock_pdf.call_args[0][0]
    assert [p.read_bytes() for p in pngs] == [f"page-{i}".encode() for i in range(n_pages)]
    assert [p.name for p in pngs] == [f"page_{i:03d}.png" for i in range(1, n_pages + 1)]
    assert sorted(p.name for p in (tmp_path / "bk").glob("page_*.png")) == [p.name for p in pngs]


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_auto_stop_off_keeps_full_pages(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """auto_stop=False（デフォルト）なら、重複ページがあっても指定 N ページ全部撮る"""
    mock_geom.return_value = _GEOM
    mock_cap.side_effect = _capture_factory_with_termination(unique_pages=3)
    run(_config(tmp_path, pages=10), auto_stop=False)
    pngs_arg = mock_pdf.call_args[0][0]
    assert len(pngs_arg) == 10


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_auto_stop_removes_duplicate_png_from_disk(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """終端検出時に書いた重複 PNG ファイルは削除されること"""
    mock_geom.return_value = _GEOM
    mock_cap.side_effect = _capture_factory_with_termination(unique_pages=2)
    run(_config(tmp_path, pages=10), auto_stop=True)
    out_dir = tmp_path / "bk"
    pages = sorted(out_dir.glob("page_*.png"))
    assert len(pages) == 2  # ユニーク 2 枚だけ残る


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_auto_stop_with_all_unique_pages_takes_full_count(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """全ページがユニークなら、auto_stop でも N 枚撮る"""
    mock_geom.return_value = _GEOM
    counter = {"n": 0}

    def _all_unique(geom: Geometry, path: Path) -> None:
        counter["n"] += 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"unique-{counter['n']}".encode())

    mock_cap.side_effect = _all_unique
    run(_config(tmp_path, pages=5), auto_stop=True)
    assert mock_pdf.call_args[0][0].__len__() == 5


def test_image_hash_returns_md5_hex(tmp_path: Path) -> None:
    p = tmp_path / "f.bin"
    p.write_bytes(b"hello")
    assert _image_hash(p) == "5d41402abc4b2a76b9719d911017c592"


def test_image_hash_changes_on_byte_change(tmp_path: Path) -> None:
    p = tmp_path / "f.bin"
    p.write_bytes(b"hello")
    h1 = _image_hash(p)
    p.write_bytes(b"hello!")
    assert h1 != _image_hash(p)


# ---------------------------------------------------------------------------
# _capture_book: start_index / seed_hashes 拡張
# ---------------------------------------------------------------------------


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
def test_capture_book_with_start_index_skips_purge_and_resumes(
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """start_index=4 のとき page_001..003 は採用されたまま、page_004 から撮影。
    最初のループ反復で先に send_next_page を呼ぶ。"""
    mock_geom.return_value = _GEOM
    out_dir = tmp_path / "bk"
    out_dir.mkdir()
    for i in range(1, 4):
        (out_dir / f"page_{i:03d}.png").write_bytes(b"existing")
    mock_cap.side_effect = lambda g, p: p.write_bytes(b"new")
    _capture_book(_config(tmp_path, pages=5), auto_stop=False, start_index=4)
    # 撮影は page_004, page_005 の 2 回
    assert mock_cap.call_count == 2
    # send_next_page: page_004 撮る前 + page_004 → page_005 移動 = 2 回
    assert mock_send.call_count == 2
    # PDF には 5 枚渡される（試写 3 + 新規 2）
    assert mock_pdf.call_args[0][0].__len__() == 5


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
def test_capture_book_with_start_index_one_purges_old_pages(
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """通常の start_index=1 では既存 page_*.png を purge する（既存挙動）。"""
    mock_geom.return_value = _GEOM
    out_dir = tmp_path / "bk"
    out_dir.mkdir()
    stale = out_dir / "page_001.png"
    stale.write_bytes(b"stale")
    mock_cap.side_effect = lambda g, p: p.write_bytes(b"new")
    _capture_book(_config(tmp_path, pages=2), auto_stop=False, start_index=1)
    # purge されて mock_cap で書き直されている
    assert stale.read_bytes() == b"new"


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
def test_capture_book_with_seed_hashes_stops_immediately_when_first_page_matches(
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """seed_hashes の最後と本番初回ページのハッシュが一致すれば auto_stop が即停止。"""
    mock_geom.return_value = _GEOM
    out_dir = tmp_path / "bk"
    out_dir.mkdir()
    for i in range(1, 4):
        (out_dir / f"page_{i:03d}.png").write_bytes(f"page-{i}".encode())
    last_seed_hash = _image_hash(out_dir / "page_003.png")
    # page_004 を撮るとき page_003 と同一バイトを書く → 即停止
    mock_cap.side_effect = lambda g, p: p.write_bytes(b"page-3")
    _capture_book(
        _config(tmp_path, pages=10),
        auto_stop=True,
        start_index=4,
        seed_hashes=[
            _image_hash(out_dir / "page_001.png"),
            _image_hash(out_dir / "page_002.png"),
            last_seed_hash,
        ],
    )
    # page_004.png は重複検出で削除される
    assert not (out_dir / "page_004.png").exists()
    # PDF には試写 3 枚のみ
    assert mock_pdf.call_args[0][0].__len__() == 3


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
def test_capture_book_passes_existing_pages_to_pdf_when_start_index_gt_one(
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """page_001..start_index-1.png が PDF 入力に含まれる。"""
    mock_geom.return_value = _GEOM
    out_dir = tmp_path / "bk"
    out_dir.mkdir()
    for i in range(1, 4):
        (out_dir / f"page_{i:03d}.png").write_bytes(f"existing-{i}".encode())
    mock_cap.side_effect = lambda g, p: p.write_bytes(b"new")
    _capture_book(_config(tmp_path, pages=5), auto_stop=False, start_index=4)
    pdf_inputs = mock_pdf.call_args[0][0]
    assert [p.name for p in pdf_inputs] == [
        "page_001.png",
        "page_002.png",
        "page_003.png",
        "page_004.png",
        "page_005.png",
    ]


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
def test_capture_book_default_start_index_unchanged_behavior(
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """start_index 引数を渡さない既存呼び出しは挙動不変（page_001 から N 枚撮る）。"""
    mock_geom.return_value = _GEOM
    mock_cap.side_effect = lambda g, p: p.write_bytes(f"u-{p.name}".encode())
    _capture_book(_config(tmp_path, pages=3), auto_stop=False)
    assert mock_cap.call_count == 3
    assert mock_send.call_count == 2  # 最終ページ後は送らない
    assert mock_pdf.call_args[0][0].__len__() == 3


# ---------------------------------------------------------------------------
# run() に auto_direction 統合
# ---------------------------------------------------------------------------


def _make_detect_stub(direction: Direction, num_pngs: int) -> Any:
    """detect_direction の挙動を模倣: out_dir に試写 PNG を書き出してから返す。"""

    def _stub(*, out_dir: Path, **_kwargs: Any) -> tuple[Direction, list[Path]]:
        pngs = []
        for i in range(1, num_pngs + 1):
            p = out_dir / f"page_{i:03d}.png"
            p.write_bytes(f"probe-{i}".encode())
            pngs.append(p)
        return (direction, pngs)

    return _stub


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
@patch("kindle_cap.orchestrator.detect_direction")
def test_run_auto_direction_resolves_direction_via_detect(
    mock_detect: MagicMock,
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """auto_direction=True で detect_direction が呼ばれ、確定した direction で本撮影"""
    mock_geom.return_value = _GEOM
    mock_detect.side_effect = _make_detect_stub(Direction.LTR, 3)
    mock_cap.side_effect = lambda g, p: p.write_bytes(b"new")
    config = _config(tmp_path, pages=5, direction=None)
    run(config, auto_direction=True)
    assert mock_detect.called
    # send_next_page は LTR で呼ばれる（試写流用後の本番ループ送信のみ検査）
    assert all(c.args[0] is Direction.LTR for c in mock_send.call_args_list)


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
@patch("kindle_cap.orchestrator.detect_direction")
def test_run_auto_direction_reuses_probe_pngs_for_first_three_pages(
    mock_detect: MagicMock,
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """detect が 3 枚返したら、capture_rect は (pages - 3) 回しか呼ばれない"""
    mock_geom.return_value = _GEOM
    mock_detect.side_effect = _make_detect_stub(Direction.RTL, 3)
    mock_cap.side_effect = lambda g, p: p.write_bytes(b"new")
    config = _config(tmp_path, pages=5, direction=None)
    run(config, auto_direction=True)
    assert mock_cap.call_count == 2  # page_004 + page_005
    # PDF には 5 枚（試写 3 + 新規 2）
    assert mock_pdf.call_args[0][0].__len__() == 5


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
@patch("kindle_cap.orchestrator.detect_direction")
def test_run_auto_direction_with_fallback_starts_at_page_001(
    mock_detect: MagicMock,
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """detect が空リストを返した場合、_capture_book は通常通り start_index=1 から"""
    mock_geom.return_value = _GEOM
    mock_detect.return_value = (Direction.LTR, [])
    mock_cap.side_effect = lambda g, p: p.write_bytes(f"u-{p.name}".encode())
    config = _config(tmp_path, pages=3, direction=None)
    run(config, auto_direction=True)
    assert mock_cap.call_count == 3
    assert mock_pdf.call_args[0][0].__len__() == 3


@patch("kindle_cap.orchestrator.preflight")
@patch("kindle_cap.orchestrator.detect_direction")
def test_run_auto_direction_propagates_preflight_error(
    mock_detect: MagicMock,
    mock_pre: MagicMock,
    tmp_path: Path,
) -> None:
    """detect_direction が PreflightError を上げたら run も伝播"""
    mock_detect.side_effect = PreflightError("両方向ともページが進みません")
    config = _config(tmp_path, pages=5, direction=None)
    with pytest.raises(PreflightError):
        run(config, auto_direction=True)


@patch("kindle_cap.orchestrator.preflight")
def test_run_with_direction_none_and_auto_direction_false_raises(
    mock_pre: MagicMock,
    tmp_path: Path,
) -> None:
    """direction=None かつ auto_direction=False は ValueError"""
    config = _config(tmp_path, pages=5, direction=None)
    with pytest.raises(ValueError, match="direction"):
        run(config, auto_direction=False)


# ---------------------------------------------------------------------------
# 振る舞いベース: --auto-direction で表紙ページが page_001.png として残ること (issue #59)
# ---------------------------------------------------------------------------


def _detect_stub_with_cover(direction: Direction, num_pngs: int, cover_bytes: bytes) -> Any:
    """detect_direction の挙動を模倣: page_001=表紙、page_002..N が probe 後のページ。"""

    def _stub(*, out_dir: Path, **_kwargs: Any) -> tuple[Direction, list[Path]]:
        pngs = []
        cover = out_dir / "page_001.png"
        cover.write_bytes(cover_bytes)
        pngs.append(cover)
        for i in range(2, num_pngs + 1):
            p = out_dir / f"page_{i:03d}.png"
            p.write_bytes(f"probe-{i}".encode())
            pngs.append(p)
        return (direction, pngs)

    return _stub


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
@patch("kindle_cap.orchestrator.detect_direction")
def test_run_auto_direction_pdf_includes_cover_as_first_page(
    mock_detect: MagicMock,
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """auto_direction 成功時、PDF 入力の先頭は detect が撮った表紙 (page_001.png)"""
    mock_geom.return_value = _GEOM
    mock_detect.side_effect = _detect_stub_with_cover(Direction.RTL, 4, b"COVER")
    mock_cap.side_effect = lambda g, p: p.write_bytes(b"new")
    config = _config(tmp_path, pages=6, direction=None)
    run(config, auto_direction=True)
    pdf_inputs = mock_pdf.call_args[0][0]
    assert pdf_inputs[0].name == "page_001.png"
    assert pdf_inputs[0].read_bytes() == b"COVER"


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
@patch("kindle_cap.orchestrator.detect_direction")
def test_run_auto_direction_fallback_pdf_includes_cover_as_first_page(
    mock_detect: MagicMock,
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """auto_direction fallback (probe 無反応) でも表紙が PDF の先頭に含まれる"""
    mock_geom.return_value = _GEOM
    # detect が [cover, verify] の 2 枚を返す（fallback パス）
    mock_detect.side_effect = _detect_stub_with_cover(Direction.LTR, 2, b"COVER")
    mock_cap.side_effect = lambda g, p: p.write_bytes(b"new")
    config = _config(tmp_path, pages=4, direction=None)
    run(config, auto_direction=True)
    pdf_inputs = mock_pdf.call_args[0][0]
    assert pdf_inputs[0].name == "page_001.png"
    assert pdf_inputs[0].read_bytes() == b"COVER"


@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
@patch("kindle_cap.orchestrator.detect_direction")
def test_run_dry_run_with_auto_direction_skips_detect(
    mock_detect: MagicMock,
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    tmp_path: Path,
) -> None:
    """dry_run=True のとき auto_direction を渡しても detect_direction は呼ばれない"""
    mock_geom.return_value = _GEOM
    config = _config(tmp_path, pages=1, direction=None)
    run(config, dry_run=True, auto_direction=True)
    assert not mock_detect.called
    assert mock_cap.call_count == 1  # _run_dry の 1 枚撮影のみ


# ---------------------------------------------------------------------------
# _capture_book ループ内の例外時 context ロギング (issue #62)
# ---------------------------------------------------------------------------


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_logs_page_context_on_geometry_failure(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """get_window_geometry が 3 ページ目で失敗したとき、page 3/5 + 撮影済み 2 ページが log に残る"""
    mock_geom.side_effect = [
        _GEOM,
        _GEOM,
        WindowGeometryError("osascript geometry probe failed (exit 1): isn't running"),
    ]
    caplog.set_level(logging.ERROR, logger="kindle_cap")
    with pytest.raises(WindowGeometryError):
        run(_config(tmp_path, pages=5))
    assert "page 3/5" in caplog.text
    assert "captured so far: 2" in caplog.text


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_propagates_geometry_error_after_logging(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """ループ内例外は logger に context 出してから raise される (PDF は作らない)"""
    mock_geom.side_effect = [_GEOM, WindowGeometryError("boom")]
    with pytest.raises(WindowGeometryError, match="boom"):
        run(_config(tmp_path, pages=5))
    mock_pdf.assert_not_called()


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_keyboard_interrupt_path_does_not_trigger_failure_log(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """KeyboardInterrupt は既存のループ外 except でハンドリングされ、
    page capture failed の error ログは出ない (Ctrl-C は失敗ではない)"""
    mock_geom.return_value = _GEOM
    mock_cap.side_effect = [None, KeyboardInterrupt(), None]
    caplog.set_level(logging.ERROR, logger="kindle_cap")
    run(_config(tmp_path, pages=5))
    assert "capture failed" not in caplog.text
    mock_pdf.assert_not_called()


# ---------------------------------------------------------------------------
# crop_top: 撮影矩形の上端を削って capture_rect に渡す (issue #69)
# ---------------------------------------------------------------------------

_CROPPED = Geometry(x=0, y=28, width=100, height=72)


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_crop_top_shrinks_geometry_passed_to_capture(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    mock_geom.return_value = _GEOM
    run(_config(tmp_path, pages=2, crop_top=28))
    assert [c.args[0] for c in mock_cap.call_args_list] == [_CROPPED, _CROPPED]


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_crop_top_zero_passes_geometry_unchanged(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    mock_geom.return_value = _GEOM
    run(_config(tmp_path, pages=1))
    assert mock_cap.call_args.args[0] == _GEOM


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_dry_run_applies_crop_top(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """--dry-run で位置確認する 1 枚にも crop が効いていないと確認の意味がない."""
    mock_geom.return_value = _GEOM
    run(_config(tmp_path, crop_top=28), dry_run=True)
    assert mock_cap.call_args.args[0] == _CROPPED


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
@patch("kindle_cap.orchestrator.detect_direction")
def test_run_auto_direction_geom_provider_applies_crop_top(
    mock_detect: MagicMock,
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """試写 (detect_direction) に渡す geom_provider も crop 済みでないと表紙だけ枠が残る."""
    mock_geom.return_value = _GEOM
    mock_detect.side_effect = _make_detect_stub(Direction.LTR, 3)
    mock_cap.side_effect = lambda g, p: p.write_bytes(b"new")
    run(_config(tmp_path, pages=4, direction=None, crop_top=28), auto_direction=True)
    geom_provider = mock_detect.call_args.kwargs["geom_provider"]
    assert geom_provider() == _CROPPED


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_crop_top_larger_than_window_raises_value_error(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
) -> None:
    """ウィンドウ高さ以上の crop は撮影前に ValueError で止まり、capture_rect は呼ばれない."""
    mock_geom.return_value = _GEOM  # height=100
    with pytest.raises(ValueError, match="crop_top"):
        run(_config(tmp_path, pages=1, crop_top=100))
    assert not mock_cap.called


@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_warns_when_ceiling_reached_without_detecting_end(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_pdf: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """上限で切れたのか終端で止まったのかを後から区別できるよう、上限到達時だけ警告する"""
    mock_geom.return_value = _GEOM
    counter = {"n": 0}

    def _all_unique(geom: Geometry, path: Path) -> None:
        counter["n"] += 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"unique-{counter['n']}".encode())

    mock_cap.side_effect = _all_unique
    with caplog.at_level(logging.WARNING, logger="kindle_cap"):
        run(_config(tmp_path, pages=5), auto_stop=True)
    assert any("上限 5" in r.getMessage() and "未検出" in r.getMessage() for r in caplog.records)
    mock_pdf.assert_called_once()  # 警告しても PDF は作る

    caplog.clear()
    mock_cap.side_effect = _capture_factory_with_termination(unique_pages=3)
    with caplog.at_level(logging.WARNING, logger="kindle_cap"):
        run(_config(tmp_path, pages=5), auto_stop=True)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


# ---------------------------------------------------------------------------
# background モード (issue #84): フォーカスを奪わず、窓 ID 指定で撮る
# ---------------------------------------------------------------------------


@patch("kindle_cap.orchestrator.sleep")
@patch("kindle_cap.orchestrator.build_pdf")
@patch("kindle_cap.orchestrator.post_next_page")
@patch("kindle_cap.orchestrator.capture_kindle_window")
@patch("kindle_cap.orchestrator.send_next_page")
@patch("kindle_cap.orchestrator.capture_rect")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_background_never_activates_per_page_and_waits_while_offscreen(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_cap: MagicMock,
    mock_send: MagicMock,
    mock_capwin: MagicMock,
    mock_post: MagicMock,
    mock_pdf: MagicMock,
    mock_sleep: MagicMock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """background では activate は開始時の 1 回だけ、撮影は窓 ID 指定、キーは pid 宛て。
    窓が offscreen (hide / 別 Space) の間は失敗せず待ち、戻ったら続きから撮る"""
    mock_geom.return_value = _GEOM
    calls = {"n": 0}

    def _capture(path: Path, *, crop_top: int) -> bool:
        calls["n"] += 1
        if calls["n"] in (2, 3):  # 2 ページ目を撮ろうとした時に 2 回 offscreen
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"page-{calls['n']}".encode())
        return True

    mock_capwin.side_effect = _capture
    with caplog.at_level(logging.WARNING, logger="kindle_cap"):
        run(_config(tmp_path, pages=3, background=True, crop_top=28), auto_stop=False)

    assert mock_act.call_count == 1  # 毎ページの activate をしない
    mock_cap.assert_not_called()
    mock_send.assert_not_called()
    assert mock_post.call_count == 2
    assert mock_post.call_args.args[0] is Direction.RTL
    assert all(c.kwargs == {"crop_top": 28} for c in mock_capwin.call_args_list)
    assert len(mock_pdf.call_args[0][0]) == 3
    offscreen_warnings = [r for r in caplog.records if "画面上にありません" in r.getMessage()]
    assert len(offscreen_warnings) == 1  # 待っている間、毎回は騒がない
    assert mock_sleep.call_count >= 2  # offscreen 待ちの sleep


@patch("kindle_cap.orchestrator.post_next_page")
@patch("kindle_cap.orchestrator.capture_kindle_window")
@patch("kindle_cap.orchestrator.get_window_geometry")
@patch("kindle_cap.orchestrator.activate_kindle")
@patch("kindle_cap.orchestrator.preflight")
def test_run_background_dry_run_captures_window_without_activate(
    mock_pre: MagicMock,
    mock_act: MagicMock,
    mock_geom: MagicMock,
    mock_capwin: MagicMock,
    mock_post: MagicMock,
    tmp_path: Path,
) -> None:
    mock_capwin.return_value = True
    run(_config(tmp_path, background=True), dry_run=True)
    mock_act.assert_not_called()
    mock_capwin.assert_called_once_with(tmp_path / "dry_run.png", crop_top=0)
    mock_post.assert_not_called()
