"""YomiTokuEngine の live_ocr 不要なユニットテスト.

`tests/integration/test_book_ocr_yomitoku.py` から、yomitoku バイナリを呼ばずに
完結するテストを移動 (issue #22)。

chunked execution テスト (issue #36) は `subprocess.run` を mock して
yomitoku が出力するであろう .md ファイルをシミュレートし、subprocess 呼び出し
回数とページ統合結果を検証する。
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from book_ocr.engines.yomitoku import YomiTokuEngine

# yomitoku の JSON 出力の最小形。`_collect_json_entries` は存在確認しかしないので
# 中身は問わないが、スキーマの形は残しておく。
_MINIMAL_PAGE_JSON = {"paragraphs": [], "tables": [], "words": [], "figures": []}


def _is_worker_call(cmd: list[str]) -> bool:
    """md レンダ worker の起動かどうか (`<python> md_render_worker.py <manifest>`)。"""
    return len(cmd) >= 2 and cmd[1].endswith("md_render_worker.py")


def _ocr_call_count(mock_run: MagicMock) -> int:
    """subprocess.run のうち yomitoku CLI 呼び出しだけを数える。

    1 チャンクにつき OCR と md レンダ worker の 2 プロセスが走るので、
    チャンク分割の検証では OCR 側だけを数える必要がある。
    """
    return sum(1 for call in mock_run.call_args_list if not _is_worker_call(call.args[0]))


def _fake_yomitoku_subprocess(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    """yomitoku CLI と md レンダ worker の両方を模倣する。

    - yomitoku CLI: 入力 PNG ごとに `input_<stem>_p1.json` を output_dir に書き出す
    - md レンダ worker: manifest を読み、ページごとの markdown を stdout に JSON で返す
    """
    if _is_worker_call(cmd):
        manifest = json.loads(Path(cmd[2]).read_text(encoding="utf-8"))
        payload = {
            "pages": [
                {"n": p["n"], "markdown": f"OCR of {Path(p['png']).name}"}
                for p in manifest["pages"]
            ]
        }
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout=json.dumps(payload, ensure_ascii=False), stderr=""
        )

    input_dir = Path(cmd[1])
    out_idx = cmd.index("-o")
    output_dir = Path(cmd[out_idx + 1])
    output_dir.mkdir(parents=True, exist_ok=True)
    for png in sorted(input_dir.iterdir()):
        if png.suffix == ".png":
            out_json = output_dir / f"input_{png.stem}_p1.json"
            out_json.write_text(json.dumps(_MINIMAL_PAGE_JSON), encoding="utf-8")
    return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")


def _make_pngs(tmp_path: Path, count: int) -> list[Path]:
    """`page_001.png` 〜 `page_NNN.png` を空ファイルで作成して返す。"""
    pngs: list[Path] = []
    for i in range(1, count + 1):
        p = tmp_path / f"page_{i:03d}.png"
        p.touch()
        pngs.append(p)
    return pngs


def _fake_binary(tmp_path: Path) -> Path:
    """exists() を満たすダミー yomitoku バイナリ。"""
    bin_path = tmp_path / "fake-yomitoku"
    bin_path.touch()
    return bin_path


def test_engine_satisfies_protocol_via_duck_typing() -> None:
    """Protocol 適合は静的型 (mypy) で担保。実行時は名と run_batch の存在で確認."""
    engine = YomiTokuEngine()
    assert hasattr(engine, "name")
    assert isinstance(engine.name, str)
    assert callable(engine.run_batch)


def test_run_batch_empty_returns_empty_list() -> None:
    """空入力では subprocess を呼ばずに空リストを返す."""
    engine = YomiTokuEngine()
    assert engine.run_batch([]) == []


def test_resolve_binary_raises_when_missing(tmp_path: Path) -> None:
    bad_path = tmp_path / "does-not-exist"
    engine = YomiTokuEngine(yomitoku_bin=bad_path)
    with pytest.raises(FileNotFoundError, match="does not exist"):
        engine.run_batch([Path("/tmp/page_001.png")])


# ---------------------------------------------------------------------------
# chunked execution (issue #36)
# ---------------------------------------------------------------------------


@patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_fake_yomitoku_subprocess)
def test_chunk_size_none_uses_single_subprocess_call(mock_run: MagicMock, tmp_path: Path) -> None:
    """default (chunk_size=None) では従来通り 1 回の subprocess.run。"""
    pngs = _make_pngs(tmp_path, 5)
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path))

    pages = engine.run_batch(pngs)

    assert _ocr_call_count(mock_run) == 1
    assert len(pages) == 5
    assert [p.page_number for p in pages] == [1, 2, 3, 4, 5]


@patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_fake_yomitoku_subprocess)
def test_chunk_size_larger_than_pngs_uses_single_subprocess_call(
    mock_run: MagicMock, tmp_path: Path
) -> None:
    """chunk_size >= len(pngs) は分割不要なので 1 回の呼び出し。"""
    pngs = _make_pngs(tmp_path, 3)
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=10)

    pages = engine.run_batch(pngs)

    assert _ocr_call_count(mock_run) == 1
    assert len(pages) == 3


@patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_fake_yomitoku_subprocess)
def test_chunk_size_splits_into_multiple_subprocess_calls(
    mock_run: MagicMock, tmp_path: Path
) -> None:
    """5 ページ + chunk_size=2 → 3 回の subprocess.run (2+2+1)。"""
    pngs = _make_pngs(tmp_path, 5)
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=2)

    pages = engine.run_batch(pngs)

    assert _ocr_call_count(mock_run) == 3
    assert len(pages) == 5
    assert [p.page_number for p in pages] == [1, 2, 3, 4, 5]


@patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_fake_yomitoku_subprocess)
def test_chunk_size_exact_multiple_of_pngs(mock_run: MagicMock, tmp_path: Path) -> None:
    """6 ページ + chunk_size=3 → 2 回の subprocess.run (3+3)。"""
    pngs = _make_pngs(tmp_path, 6)
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=3)

    pages = engine.run_batch(pngs)

    assert _ocr_call_count(mock_run) == 2
    assert [p.page_number for p in pages] == [1, 2, 3, 4, 5, 6]


@patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_fake_yomitoku_subprocess)
def test_chunk_size_uses_separate_tempdirs_per_chunk(mock_run: MagicMock, tmp_path: Path) -> None:
    """各チャンクで別 tempdir を使う (前チャンクの状態に影響されない)。"""
    pngs = _make_pngs(tmp_path, 4)
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=2)

    engine.run_batch(pngs)

    # 各 OCR call の input_dir が異なる tempdir 配下であること
    input_dirs: set[str] = set()
    for call in mock_run.call_args_list:
        cmd: list[str] = call.args[0]
        if _is_worker_call(cmd):
            continue
        input_dirs.add(cmd[1])
    assert len(input_dirs) == 2  # チャンク数と一致


def test_chunk_size_zero_rejected_at_construction(tmp_path: Path) -> None:
    """chunk_size=0 や負値は受け付けない (silent split bug 防止)。"""
    with pytest.raises(ValueError, match="chunk_size"):
        YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=0)


def test_chunk_size_negative_rejected_at_construction(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="chunk_size"):
        YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=-1)


@patch("book_ocr.engines.yomitoku.subprocess.run")
def test_chunked_execution_propagates_first_chunk_failure(
    mock_run: MagicMock, tmp_path: Path
) -> None:
    """1 回目のチャンクが timeout したら RuntimeError を raise (途中チャンクも例外)。"""
    pngs = _make_pngs(tmp_path, 5)

    def first_call_times_out(cmd: list[str], **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired(cmd, timeout=1.0)

    mock_run.side_effect = first_call_times_out
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=2, timeout_sec=1.0)

    with pytest.raises(RuntimeError, match="timeout"):
        engine.run_batch(pngs)


def _make_failure_after_n_calls(n: int) -> Callable[..., subprocess.CompletedProcess[str]]:
    """最初の n 回の OCR 呼び出しは成功、(n+1) 回目で TimeoutExpired を raise する side_effect。

    md レンダ worker の呼び出しは数えず常に成功させる (チャンク境界の検証が目的なので)。
    """
    counter = {"n": 0}

    def side_effect(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if not _is_worker_call(cmd):
            counter["n"] += 1
            if counter["n"] > n:
                raise subprocess.TimeoutExpired(cmd, timeout=1.0)
        return _fake_yomitoku_subprocess(cmd, **kwargs)

    return side_effect


@patch("book_ocr.engines.yomitoku.subprocess.run")
def test_chunked_execution_propagates_mid_chunk_failure(
    mock_run: MagicMock, tmp_path: Path
) -> None:
    """1 回目のチャンクは成功、2 回目で timeout → 全体として RuntimeError。

    部分結果の保存 (partial recovery) は別 issue (#41 等)。本 PR では fail-fast 方針。
    """
    pngs = _make_pngs(tmp_path, 5)
    mock_run.side_effect = _make_failure_after_n_calls(1)
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=2, timeout_sec=1.0)

    with pytest.raises(RuntimeError, match="timeout"):
        engine.run_batch(pngs)
    assert _ocr_call_count(mock_run) == 2  # 1 success + 1 fail


# ---------------------------------------------------------------------------
# tqdm progress display (issue #38)
# ---------------------------------------------------------------------------


@patch("book_ocr.engines.yomitoku.tqdm")
@patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_fake_yomitoku_subprocess)
def test_tqdm_called_when_progress_true_and_chunked(
    mock_run: MagicMock, mock_tqdm: MagicMock, tmp_path: Path
) -> None:
    """chunk 数 >= 2 かつ progress=True で tqdm を呼ぶ。"""
    mock_tqdm.side_effect = lambda chunks, **kwargs: list(chunks)
    pngs = _make_pngs(tmp_path, 5)
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=2, progress=True)

    engine.run_batch(pngs)

    assert mock_tqdm.call_count == 1


@patch("book_ocr.engines.yomitoku.tqdm")
@patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_fake_yomitoku_subprocess)
def test_tqdm_not_called_when_progress_false(
    mock_run: MagicMock, mock_tqdm: MagicMock, tmp_path: Path
) -> None:
    """progress=False のとき tqdm を呼ばない。"""
    pngs = _make_pngs(tmp_path, 5)
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=2, progress=False)

    engine.run_batch(pngs)

    assert mock_tqdm.call_count == 0


@patch("book_ocr.engines.yomitoku.tqdm")
@patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_fake_yomitoku_subprocess)
def test_tqdm_not_called_when_only_one_chunk(
    mock_run: MagicMock, mock_tqdm: MagicMock, tmp_path: Path
) -> None:
    """chunk 数 == 1 のとき tqdm を呼ばない (進捗バーが意味を持たない)。"""
    pngs = _make_pngs(tmp_path, 3)
    # chunk_size 未指定 → 1 chunk
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), progress=True)

    engine.run_batch(pngs)

    assert mock_tqdm.call_count == 0


@patch("book_ocr.engines.yomitoku.tqdm")
@patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_fake_yomitoku_subprocess)
def test_tqdm_disable_kwarg_when_stderr_not_tty(
    mock_run: MagicMock, mock_tqdm: MagicMock, tmp_path: Path
) -> None:
    """非 tty 環境では tqdm 呼び出し時に disable=True が渡される。"""
    mock_tqdm.side_effect = lambda chunks, **kwargs: list(chunks)
    pngs = _make_pngs(tmp_path, 4)
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), chunk_size=2, progress=True)

    engine.run_batch(pngs)

    # pytest 環境では sys.stderr.isatty() == False のため disable=True
    kwargs = mock_tqdm.call_args.kwargs
    assert kwargs["disable"] is True


# ---------------------------------------------------------------------------
# 既存 JSON から md だけ描き直す (--skip-existing の JSON 対応)
# ---------------------------------------------------------------------------


def test_render_from_json_renders_markdown_without_running_ocr(tmp_path: Path) -> None:
    """JSON が正準 (issue #70) なので、JSON があるページは OCR せず md レンダ worker だけ回す。
    md の生成前に中断された本 (JSON 300 枚・md 0 枚) を --skip-existing で続きから
    回した時に全ページを再 OCR していた (OS自作入門で 1 時間の無駄) のを防ぐ"""
    pngs = _make_pngs(tmp_path, 2)
    pages_dir = tmp_path / "pages"
    pages_dir.mkdir()
    entries = []
    for n, png in enumerate(pngs, start=1):
        json_path = pages_dir / f"page_{n:03d}.json"
        json_path.write_text(json.dumps(_MINIMAL_PAGE_JSON), encoding="utf-8")
        entries.append((n, png, json_path))
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path), json_out_dir=pages_dir)
    manifests: list[dict[str, Any]] = []  # manifest は tempdir にあり、終了後は消えるので中で控える

    def _capture(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if _is_worker_call(cmd):
            manifests.append(json.loads(Path(cmd[2]).read_text(encoding="utf-8")))
        return _fake_yomitoku_subprocess(cmd, **kwargs)

    with patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_capture) as mock_run:
        pages = engine.render_from_json(entries)

    assert _ocr_call_count(mock_run) == 0  # yomitoku CLI は呼ばない
    assert len(manifests) == 1
    manifest = manifests[0]
    assert [Path(p["json"]) for p in manifest["pages"]] == [e[2] for e in entries]
    assert manifest["page_order"] == "auto"
    assert [(p.page_number, p.markdown, p.json_path) for p in pages] == [
        (1, "OCR of page_001.png", entries[0][2]),
        (2, "OCR of page_002.png", entries[1][2]),
    ]


def test_ocr_subprocess_gets_a_gpu_memory_soft_limit_unless_the_user_set_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """yomitoku (PyTorch の MPS) は、既定だと GPU メモリを推奨上限の 1.4 倍まで回収しない。
    24GB の Mac ではこれが本体メモリを超え、OCR の子プロセスが 23GB まで膨らんで内蔵ディスクに
    20GB のスワップを作った (実測)。OCR の子プロセスには、回収を始める目安を環境変数で渡す。
    ユーザーが自分で設定していれば、そちらを優先する。"""
    envs: list[dict[str, str] | None] = []

    def _run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if not _is_worker_call(cmd):
            envs.append(kwargs.get("env"))
        return _fake_yomitoku_subprocess(cmd, **kwargs)

    pngs = _make_pngs(tmp_path, 1)
    engine = YomiTokuEngine(yomitoku_bin=_fake_binary(tmp_path))

    monkeypatch.delenv("PYTORCH_MPS_LOW_WATERMARK_RATIO", raising=False)
    monkeypatch.setenv("BOOK_OCR_TEST_OTHER_VAR", "kept")
    with patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_run):
        engine.run_batch(pngs)
    assert envs[-1] is not None
    assert envs[-1]["PYTORCH_MPS_LOW_WATERMARK_RATIO"] == "0.4"
    assert envs[-1]["BOOK_OCR_TEST_OTHER_VAR"] == "kept"  # PATH など、他の環境変数は引き継ぐ

    monkeypatch.setenv("PYTORCH_MPS_LOW_WATERMARK_RATIO", "0.9")
    with patch("book_ocr.engines.yomitoku.subprocess.run", side_effect=_run):
        engine.run_batch(pngs)
    assert envs[-1] is not None
    assert envs[-1]["PYTORCH_MPS_LOW_WATERMARK_RATIO"] == "0.9"
