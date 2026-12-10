"""kindle-cap-all (ライブラリ全書籍の一括キャプチャ) のテスト.

Kindle.app の AX ツリーに触る部分は差し替え可能な callable にしてあるので、
ここでは AX の生文字列の解釈・先頭移動の判断・一括ループの進行を偽物で検証する。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from kindle_cap.batch import BookResult, run_all, select_books
from kindle_cap.config import Direction
from kindle_cap.library import Book, parse_book, safe_name
from kindle_cap.reader import (
    KEY_LEFT,
    KEY_RIGHT,
    Status,
    goto_slack,
    parse_status,
    restore_position,
    rewind_to_start,
)

# ---------------------------------------------------------------------------
# AX の生文字列 → Book
# ---------------------------------------------------------------------------


def test_parse_book_reads_title_author_tags_and_download_state() -> None:
    """ライブラリのボタン description / value は実機で観測した形そのまま。"""
    b = parse_book(
        "仮説思考―ＢＣＧ流　問題発見・解決の発想法 内田和成の思考, 内田 和成, NEW, ",
        "本がダウンロードされました。読書は1パーセント完了しています",
    )
    assert (b.title, b.author, b.tags) == (
        "仮説思考―ＢＣＧ流　問題発見・解決の発想法 内田和成の思考",
        "内田 和成",
        ("NEW",),
    )
    assert b.downloaded is True and b.progress_pct == 1

    sample = parse_book(
        "ひらいて（新潮文庫）, 綿矢 りさ, サンプル, ", "本はダウンロードされていません"
    )
    assert sample.is_sample and not sample.downloaded and sample.progress_pct is None

    pdf = parse_book(
        "oreilly-リーダブルコード, Dustin Boswell、Trevor Foucher　著、角 征典　訳, PDF, ",
        "本がダウンロードされました。",
    )
    assert pdf.is_pdf and pdf.author == "Dustin Boswell、Trevor Foucher　著、角 征典　訳"

    plain = parse_book("変な地図, 雨穴, ", None)
    assert plain.tags == () and not plain.is_sample and not plain.is_pdf

    western = parse_book(
        "The Technological Republic (English Edition), Karp, Alexander C.; Zamiska, Nicholas W., Prime Reading, ",
        None,
    )
    assert western.title == "The Technological Republic (English Edition)"
    assert western.author == "Karp, Alexander C.; Zamiska, Nicholas W."
    assert western.tags == ("Prime Reading",)


def test_safe_name_is_a_valid_single_path_component() -> None:
    assert safe_name("達人に学ぶDB設計 徹底指南書") == "達人に学ぶDB設計 徹底指南書"
    assert "/" not in safe_name("AI/ML 入門: 基礎/応用")
    assert safe_name("  ..  ") not in ("", ".", "..")
    assert len(safe_name("あ" * 300)) <= 80


# ---------------------------------------------------------------------------
# リーダー: ステータス文と先頭移動
# ---------------------------------------------------------------------------


def test_parse_status_extracts_total_and_current_page() -> None:
    assert parse_status("323ページ中の3ページ目 · 章を読み終えるまで:1分 · 1% · はじめに") == (
        323,
        3,
    )
    assert parse_status("444ページ中の207ページ目") == (444, 207)
    assert parse_status("位置No. 24/30 · 82%") == (30, 24)  # 小説などは位置番号表示
    assert parse_status(None) is None
    assert parse_status("表紙") is None
    # Kindle 7.71: 現在ページの数字だけになった (総ページ数は不明 = 0)
    assert parse_status("8") == (0, 8)
    assert parse_status("343") == (0, 343)
    assert parse_status("15%") is None  # 数字だけの文でなければ位置ではない
    assert parse_status("") is None


@dataclass
class FakeReader:
    """ページ送りキーで位置が動く偽の本。表紙 (index 0) はステータス文を持たない。"""

    n_pages: int
    next_key: int  # 「次のページ」に対応するキー (RTL なら右、LTR なら左)
    pos: int
    status_on_cover: bool = False
    unnumbered_front: int = 1  # 先頭から何画面ぶん番号が無いか (表紙・扉・目次)
    dropped: frozenset[int] = frozenset()  # 効かないキー押下 (何回目か、1 始まり)
    marker: int | None = None  # 位置移動の戻り先の印 (Kindle 7.71)。どの画面でも同じ番号が並ぶ
    presses: list[int] = field(default_factory=list)

    def press(self, key: int) -> None:
        self.presses.append(key)
        if len(self.presses) in self.dropped:
            return
        step = 1 if key == self.next_key else -1
        self.pos = min(self.n_pages - 1, max(0, self.pos + step))

    def page_hash(self) -> str:
        return f"page-{self.pos}"

    def read_status(self) -> tuple[int, int] | None:
        if self.pos == 0 and not self.status_on_cover:
            return None
        return (self.n_pages, self.pos + 1)

    def read_positions(self) -> list[int]:
        """ステータスに並ぶ番号。現在位置 (表紙には無い) と、あれば戻り先の印。画面上の
        左から右の順に並ぶので、どちらが現在位置かは並び順では分からない (実測)。"""
        numbered = self.status_on_cover or self.pos >= self.unnumbered_front
        current = [self.pos + 1] if numbered else []
        return sorted(current + ([self.marker] if self.marker is not None else []))


@pytest.mark.parametrize(
    ("next_key", "start", "expected"),
    [
        (KEY_RIGHT, 150, Direction.RTL),  # 右綴じ、途中から
        (KEY_LEFT, 150, Direction.LTR),  # 左綴じ、途中から
        (KEY_LEFT, 0, Direction.LTR),  # 左綴じ、表紙から (左 = 次 なので進んでしまう側)
        (KEY_RIGHT, 299, Direction.RTL),  # 右綴じ、末尾から
        (KEY_RIGHT, 0, Direction.RTL),  # 右綴じ、表紙から
    ],
)
def test_rewind_to_start_reaches_cover_and_reports_direction(
    next_key: int, start: int, expected: Direction
) -> None:
    book = FakeReader(n_pages=300, next_key=next_key, pos=start)
    direction = rewind_to_start(
        press=book.press,
        page_hash=book.page_hash,
        read_positions=book.read_positions,
        sleeper=lambda _: None,
        wait=0.0,
    )
    assert (book.pos, direction) == (0, expected)
    # 位置が分かる本では全ページを往復しない (番号の変化で前後を判断する)。
    # 端の確認 (2 回続けて画面が変わらない) と、向きを確かめる数歩を含む
    assert len(book.presses) <= start + 12


@pytest.mark.parametrize(
    ("next_key", "start", "status_on_cover", "dropped", "marker", "expected"),
    [
        # 途中で 1 回キーが効かない (ツールバーが出ていた)。そこを端と決めない
        (KEY_RIGHT, 150, False, frozenset({20}), None, Direction.RTL),
        (KEY_LEFT, 150, False, frozenset({20}), None, Direction.LTR),
        # 総ページ数が分からないまま端に居る: 1 歩動いて番号が増える側が「次」
        (KEY_RIGHT, 0, True, frozenset(), None, Direction.RTL),
        (KEY_LEFT, 299, False, frozenset(), None, Direction.LTR),
        # 戻り先の印が残っている: 動かない番号は位置ではない。表紙では印しか見えない
        (KEY_LEFT, 150, False, frozenset(), 5, Direction.LTR),
        (KEY_LEFT, 0, False, frozenset(), 280, Direction.LTR),
        (KEY_RIGHT, 0, False, frozenset(), 280, Direction.RTL),
    ],
)
def test_rewind_to_start_judges_direction_from_how_the_page_number_moves(
    next_key: int,
    start: int,
    status_on_cover: bool,
    dropped: frozenset[int],
    marker: int | None,
    expected: Direction,
) -> None:
    """Kindle 7.71 (実測): ステータスは現在ページの数字だけで総ページ数が無く、位置移動の
    後は戻り先の番号も並んで本を閉じても残る。ツールバーが出ている間はページ送りキーが
    効かない。そこで、キーを押して画面が変わったときに「消えた番号 → 現れた番号」を
    実際の移動として向きを決め、画面が 1 回変わらないだけでは端と決めない。"""
    book = FakeReader(
        n_pages=300,
        next_key=next_key,
        pos=start,
        status_on_cover=status_on_cover,
        dropped=dropped,
        marker=marker,
    )
    direction = rewind_to_start(
        press=book.press,
        page_hash=book.page_hash,
        read_positions=book.read_positions,
        sleeper=lambda _: None,
        wait=0.0,
    )
    assert (book.pos, direction) == (0, expected)


def test_rewind_to_start_keeps_probing_through_long_unnumbered_front_matter() -> None:
    """表紙の後に番号の無い画面 (扉・目次など) が 8 枚以上続く本を表紙から開いたとき、
    番号が出るところまで調べて向きを決める。早く諦めると、左キーが「次」の本では
    本の末尾まで行ってから戻ることになる (実測: 先頭戻しに 9 分)。"""
    book = FakeReader(n_pages=300, next_key=KEY_LEFT, pos=0, unnumbered_front=12)
    direction = rewind_to_start(
        press=book.press,
        page_hash=book.page_hash,
        read_positions=book.read_positions,
        sleeper=lambda _: None,
        wait=0.0,
    )
    assert (book.pos, direction) == (0, Direction.LTR)
    assert len(book.presses) < 40  # 本の末尾 (300 画面) までは行かない


def test_rewind_to_start_gives_up_when_screen_never_settles() -> None:
    """アニメーションや再描画で画面が変わり続けるとき、無限に押し続けない。"""
    counter = iter(range(10**6))
    with pytest.raises(RuntimeError, match="先頭"):
        rewind_to_start(
            press=lambda _key: None,
            page_hash=lambda: f"frame-{next(counter)}",
            read_positions=lambda: [6],
            sleeper=lambda _: None,
            wait=0.0,
            max_presses=20,
        )


def test_restore_position_returns_to_saved_page_only_when_it_is_worth_it() -> None:
    """撮影前の位置を記録 → 先頭へ → 元の位置へ戻す。位置が読めない (表紙) / 先頭だった
    なら移動ダイアログを開かない。移動先が食い違えば False (撮影結果は捨てない)。"""
    book = FakeReader(n_pages=183, next_key=KEY_RIGHT, pos=99)
    gotos: list[int] = []

    def goto(n: int) -> None:
        gotos.append(n)
        book.pos = n - 1

    saved = book.read_status()
    rewind_to_start(
        press=book.press,
        page_hash=book.page_hash,
        read_positions=book.read_positions,
        sleeper=lambda _: None,
        wait=0.0,
    )
    assert book.pos == 0
    assert restore_position(saved, goto=goto, read_positions=book.read_positions) is True
    assert (gotos, book.read_status()) == ([100], (183, 100))

    gotos.clear()
    assert restore_position(None, goto=goto, read_positions=book.read_positions) is False  # 表紙
    assert restore_position((183, 1), goto=goto, read_positions=book.read_positions) is False
    assert gotos == []

    # 移動したが別の位置に着いた → 警告扱いで False
    assert restore_position((183, 50), goto=lambda n: None, read_positions=lambda: [120]) is False

    # Kindle 7.71 (実測): ページ 8 を指定すると、そのページを含む画面 (表示は 6) に着き、
    # 移動前の位置 (337) が戻り先の印として並ぶ。目的の画面に着いているので成功
    assert restore_position((0, 8), goto=lambda n: None, read_positions=lambda: [337, 6]) is True
    # 並んだ番号がどれも目的の手前に無ければ失敗
    assert restore_position((0, 8), goto=lambda n: None, read_positions=lambda: [337, 9]) is False

    # 位置番号の本は 1 画面で番号が数十進む (実測: 全 10117 を 310 枚、324 を指定して
    # 表示は 290)。許容幅をその本の 1 画面ぶんから決めれば成功、ページ番号用の既定の幅では足りない
    landed = lambda: [10117, 290]  # noqa: E731
    slack = goto_slack([10117], 310)
    assert restore_position((0, 324), goto=lambda n: None, read_positions=landed, slack=slack)
    assert restore_position((0, 324), goto=lambda n: None, read_positions=landed) is False
    # 1 画面より大きく外れていれば、幅を広げても失敗のまま
    assert not restore_position(
        (0, 324), goto=lambda n: None, read_positions=lambda: [10117, 150], slack=slack
    )
    # ページ番号の本 (見開きで 2 ずつ進む) は既定に近い幅のまま。末尾の番号が読めなければ既定
    assert goto_slack([337], 178) == 4
    assert goto_slack([], 178) == 3

    # 移動ダイアログが例外を投げても呼び出し側には伝えない
    def broken(n: int) -> None:
        raise RuntimeError("「次の位置No.に移動」が見つかりません")

    assert restore_position((183, 50), goto=broken, read_positions=book.read_positions) is False


# ---------------------------------------------------------------------------
# 一括ループ
# ---------------------------------------------------------------------------


def _book(title: str, *tags: str, downloaded: bool = True) -> Book:
    return parse_book(
        f"{title}, 著者, {''.join(t + ', ' for t in tags)}",
        "本がダウンロードされました。" if downloaded else "本はダウンロードされていません",
    )


def test_select_books_skips_existing_samples_pdfs_and_applies_filter(tmp_path: Path) -> None:
    (tmp_path / "既存の本.pdf").write_bytes(b"%PDF")
    books = [
        _book("既存の本"),
        _book("サンプル本", "サンプル"),
        _book("自前PDF", "PDF"),
        _book("新しい本", "NEW"),
        _book("別の本"),
    ]
    selected = select_books(books, out=tmp_path, include_pdf=False, only=None)
    assert [(b.title, reason) for b, _, reason in selected] == [
        ("既存の本", "既存 PDF あり"),
        ("サンプル本", "サンプル"),
        ("自前PDF", "PDF"),
        ("新しい本", None),
        ("別の本", None),
    ]
    only = select_books(books, out=tmp_path, include_pdf=True, only="本")
    assert [b.title for b, _, reason in only if reason is None] == ["新しい本", "別の本"]


def test_run_all_continues_after_a_failure_and_always_closes_the_book(tmp_path: Path) -> None:
    books = [_book("壊れる本"), _book("うまくいく本")]
    log: list[str] = []

    def open_book(b: Book) -> None:
        log.append(f"open:{b.title}")

    def close_book() -> None:
        log.append("close")

    def capture_book(b: Book, name: str) -> None:
        log.append(f"capture:{name}")
        if b.title == "壊れる本":
            raise RuntimeError("撮影に失敗")

    results = run_all(
        books,
        out=tmp_path,
        include_pdf=False,
        only=None,
        limit=None,
        open_book=open_book,
        close_book=close_book,
        capture_book=capture_book,
    )
    assert [(r.book.title, r.status) for r in results] == [
        ("壊れる本", "failed"),
        ("うまくいく本", "captured"),
    ]
    assert results[0].error == "撮影に失敗"
    assert log == [
        "open:壊れる本",
        "capture:壊れる本",
        "close",
        "open:うまくいく本",
        "capture:うまくいく本",
        "close",
    ]
    assert isinstance(results[0], BookResult)


def test_run_all_restores_reading_position_before_closing_even_if_capture_fails(
    tmp_path: Path,
) -> None:
    """open → 位置記録 → 撮影 → 位置復元 → close の順。撮影が失敗しても戻し、
    復元が失敗しても撮影結果は captured のまま。"""
    books = [_book("撮れない本"), _book("戻せない本"), _book("普通の本")]
    log: list[str] = []
    current: dict[str, str] = {}

    def open_book(b: Book) -> None:
        current["title"] = b.title
        log.append(f"open:{b.title}")

    def capture_book(b: Book, name: str) -> None:
        log.append("capture")
        if b.title == "撮れない本":
            raise RuntimeError("撮影に失敗")

    def save_position() -> Status | None:
        log.append("save")
        return (100, 42)

    def restore(saved: Status | None) -> None:
        log.append(f"restore:{saved}")
        if current["title"] == "戻せない本":
            raise RuntimeError("移動ダイアログが開かない")

    results = run_all(
        books,
        out=tmp_path,
        include_pdf=False,
        only=None,
        limit=None,
        open_book=open_book,
        close_book=lambda: log.append("close"),
        capture_book=capture_book,
        save_position=save_position,
        restore_position=restore,
    )
    assert [r.status for r in results] == ["failed", "captured", "captured"]
    per_book = ["save", "capture", "restore:(100, 42)", "close"]
    assert log == [
        "open:撮れない本",
        *per_book,
        "open:戻せない本",
        *per_book,
        "open:普通の本",
        *per_book,
    ]


def test_run_all_stops_when_kindle_stays_in_reader(tmp_path: Path) -> None:
    """close_book が失敗して Kindle がリーダーに残ったら、次の本の前に閉じ直し、
    それでも戻れなければ残りを「ライブラリに見つかりません」で連鎖失敗させずに中断する
    (issue #127: 実際に 300 冊超が 1 秒で全滅した)。"""
    books = [_book("閉じられない本"), _book("次の本"), _book("その次の本")]
    log: list[str] = []
    state = {"reader": False}

    def open_book(b: Book) -> None:
        state["reader"] = True
        log.append(f"open:{b.title}")

    def close_book() -> None:
        log.append("close")
        raise RuntimeError("「本を閉じる」ボタンが見つかりません")

    results = run_all(
        books,
        out=tmp_path,
        include_pdf=False,
        only=None,
        limit=None,
        open_book=open_book,
        close_book=close_book,
        capture_book=lambda b, name: log.append("capture"),
        in_reader=lambda: state["reader"],
    )
    assert [(r.book.title, r.status) for r in results] == [("閉じられない本", "failed")]
    # 閉じ直しは 1 回だけ。次の本は open されない
    assert log == ["open:閉じられない本", "capture", "close", "close"]


def test_run_all_stops_after_consecutive_open_failures(tmp_path: Path) -> None:
    """open_book の失敗が 3 冊続いたらライブラリ側の異常とみなして中断する (issue #131:
    シートが被さって in_reader をすり抜け、残り全冊が 1 秒ずつ連鎖失敗した)。
    撮れた本を挟めば数え直す。"""
    titles = [
        "開かない1",
        "開かない2",
        "撮れる本",
        "開かない3",
        "開かない4",
        "開かない5",
        "届かない本",
    ]
    books = [_book(t) for t in titles]
    opened: list[str] = []

    def open_book(b: Book) -> None:
        opened.append(b.title)
        if b.title != "撮れる本":
            raise LookupError(f"ライブラリに見つかりません: {b.title}")

    results = run_all(
        books,
        out=tmp_path,
        include_pdf=False,
        only=None,
        limit=None,
        open_book=open_book,
        close_book=lambda: None,
        capture_book=lambda b, name: None,
    )
    assert opened == titles[:-1]
    assert [r.status for r in results] == [
        "failed",
        "failed",
        "captured",
        "failed",
        "failed",
        "failed",
    ]


def test_run_all_recovers_when_a_retry_close_returns_to_library(tmp_path: Path) -> None:
    books = [_book("一度目は閉じない本"), _book("次の本")]
    log: list[str] = []
    state = {"reader": False, "close_calls": 0}

    def open_book(b: Book) -> None:
        state["reader"] = True
        log.append(f"open:{b.title}")

    def close_book() -> None:
        state["close_calls"] += 1
        log.append("close")
        if state["close_calls"] == 1:
            raise RuntimeError("「本を閉じる」ボタンが見つかりません")
        state["reader"] = False

    results = run_all(
        books,
        out=tmp_path,
        include_pdf=False,
        only=None,
        limit=None,
        open_book=open_book,
        close_book=close_book,
        capture_book=lambda b, name: log.append("capture"),
        in_reader=lambda: state["reader"],
    )
    assert [(r.book.title, r.status) for r in results] == [
        ("一度目は閉じない本", "failed"),
        ("次の本", "captured"),
    ]
    assert log == [
        "open:一度目は閉じない本",
        "capture",
        "close",
        "close",
        "open:次の本",
        "capture",
        "close",
    ]


# ---------------------------------------------------------------------------
# dismiss_sheet (issue #86): 読書位置の同期シートは Escape で、書籍情報シートは AXPress で閉じる
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("buttons", "expect_escape", "expect_pressed", "expect_result"),
    [
        # 同期シート: ハンドル「閉じる」+「最新の位置に移動」。AXPress は効かず Escape で消える
        (["閉じる", "最新の位置に移動"], True, [], True),
        (["閉じる", "位置182に戻る"], True, [], True),
        # 書籍情報シート (サンプル): 従来どおり「閉じる」を AXPress
        (["閉じる", "シェア"], False, ["閉じる"], True),
        # ヒントのポップアップ (「勉強に役立つ機能 … OK」、issue #127): 出ている間はキー送りが
        # 効かずページが止まる。「OK」を AXPress
        (["OK"], False, ["OK"], True),
        ([], False, [], False),
    ],
)
def test_dismiss_sheet_uses_escape_for_sync_sheet_and_press_for_info_sheet(
    monkeypatch: pytest.MonkeyPatch,
    buttons: list[str],
    expect_escape: bool,
    expect_pressed: list[str],
    expect_result: bool,
) -> None:
    from kindle_cap import library

    class FakeEl:
        def __init__(self, desc: str) -> None:
            self.desc = desc

    def fake_find(app: object, role: str, pred: object) -> list[FakeEl]:
        assert role == "AXButton"
        return [FakeEl(d) for d in buttons if pred(d)]  # type: ignore[operator]

    pressed: list[str] = []
    keys: list[int] = []

    def fake_perform(el: FakeEl, action: str) -> None:
        pressed.append(el.desc)
        buttons.remove(el.desc)  # 押すとシートが閉じて、ボタンも消える

    monkeypatch.setattr(library.ax, "find", fake_find)
    monkeypatch.setattr(library.ax, "description", lambda el: el.desc)
    monkeypatch.setattr(library.ax, "perform", fake_perform)
    monkeypatch.setattr(library, "post_key", lambda code: keys.append(code))
    monkeypatch.setattr(library.time, "sleep", lambda s: None)

    assert library.dismiss_sheet(object()) is expect_result
    assert (keys == [53]) is expect_escape
    assert pressed == expect_pressed


def test_dismiss_sheet_presses_again_until_the_sheet_is_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """出た直後のシートは、1 回目の「閉じる」が効かないことがある (本の末尾の評価ビューで実測)。
    閉じたものとして進むと、先頭戻しが「最後のページ」と「評価ビュー」を行き来して終わらない
    (#174)。消えたかを確かめて押し直し、消えなくても決めた回数で切り上げる。
    """
    from kindle_cap import library

    presses_to_close = 2
    pressed: list[str] = []

    def fake_find(app: object, role: str, pred: object) -> list[str]:
        shown = ["閉じる", "おすすめ"] if len(pressed) < presses_to_close else []
        return [d for d in shown if pred(d)]  # type: ignore[operator]

    monkeypatch.setattr(library.ax, "find", fake_find)
    monkeypatch.setattr(library.ax, "perform", lambda el, action: pressed.append(el))
    monkeypatch.setattr(library.time, "sleep", lambda s: None)

    assert library.dismiss_sheet(object()) is True
    assert pressed == ["閉じる", "閉じる"]  # 2 回目で消えたので、そこでやめる

    presses_to_close = 99  # 何回押しても消えない: 押し続けない
    pressed.clear()
    assert library.dismiss_sheet(object()) is True
    assert pressed == ["閉じる"] * 3


# ---------------------------------------------------------------------------
# ライブラリ下部の「続きを読む」バー (Kindle 7.71): 書籍として数えず、スクロールの足場にしない
# ---------------------------------------------------------------------------


def test_library_ignores_continue_reading_bar_when_listing_and_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kindle 7.71 でライブラリ下部に付いたバーは `"タイトル, 8%まで読んでいます, 著者"` という
    AXButton で、書籍ボタンと同じく description に ", " を含むが、value を持たず
    AXScrollDownByPage も効かない (実測)。これを末尾の書籍ボタンと取り違えると、
    スクロールが進まず 1 画面目だけで列挙が終わる (374 冊のライブラリが 29 冊になった)。"""
    from kindle_cap import library

    @dataclass
    class FakeEl:
        desc: str
        value: str | None

    page = 3
    shelf = [FakeEl(f"本{i}, 著者{i}, ", "本がダウンロードされました。") for i in range(7)]
    bar = FakeEl("本2, 8%まで読んでいます, 著者2", None)
    top = 0
    reader_open = False
    pressed: list[str] = []

    def fake_find(app: object, role: str, pred: object) -> list[FakeEl]:
        if reader_open or role != "AXButton":
            return []
        return [el for el in [*shelf[top : top + page], bar] if pred(el.desc)]  # type: ignore[operator]

    def fake_perform(el: FakeEl, action: str) -> None:
        nonlocal top, reader_open
        if action == "AXPress":
            pressed.append(el.desc)
            reader_open = True
        elif el is bar:
            return  # 実機でもエラーにならず、何も起きない
        elif action == "AXScrollDownByPage":
            top = min(top + page, len(shelf) - page)
        elif action == "AXScrollUpByPage":
            top = max(top - page, 0)

    monkeypatch.setattr(library.ax, "find", fake_find)
    monkeypatch.setattr(library.ax, "description", lambda el: el.desc)
    monkeypatch.setattr(library.ax, "value", lambda el: el.value)
    monkeypatch.setattr(library.ax, "perform", fake_perform)
    monkeypatch.setattr(library.ax, "frame", lambda el: None)
    monkeypatch.setattr(library.ax, "window_frame", lambda app: None)
    monkeypatch.setattr(library.ax, "activate", lambda: None)
    monkeypatch.setattr(library.ax, "is_frontmost", lambda app: True)
    monkeypatch.setattr(library.time, "sleep", lambda s: None)

    books = library.list_books(object())
    assert [b.title for b in books] == [f"本{i}" for i in range(7)]

    # 2 画面目以降にある本も、スクロールして見つけて開ける
    library.open_book(object(), books[6], sleeper=lambda s: None)
    assert pressed == ["本6, 著者6, "]


# ---------------------------------------------------------------------------
# Kindle 7.71: 書籍ボタンの押下が「選択」になったら解除して押し直す / ツールバーを隠す
# ---------------------------------------------------------------------------


def test_open_book_retries_when_press_selects_instead_of_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """書籍ボタンの AXPress が、開く代わりに選択モード (「Cancel」「Actions」、7.71 では
    英語ラベル) になることがある (実測)。そのまま待つと未ダウンロードの本は 600 秒
    ダウンロードを待ち続けるので、選択を解除して押し直す。"""
    from kindle_cap import library

    @dataclass
    class FakeEl:
        desc: str
        value: str | None = None

    book_el = FakeEl("本A, 著者A, ", "本がダウンロードされました。")
    state = "library"  # library → selecting → library → reader
    presses: list[str] = []

    def fake_find(app: object, role: str, pred: object) -> list[FakeEl]:
        if role != "AXButton" or state == "reader":
            return []
        visible = [book_el]
        if state == "selecting":
            visible = [FakeEl("Cancel"), FakeEl("Actions"), book_el]
        return [el for el in visible if pred(el.desc)]  # type: ignore[operator]

    def fake_perform(el: FakeEl, action: str) -> None:
        nonlocal state
        if action != "AXPress":
            return
        presses.append(el.desc)
        if el.desc == "Cancel":
            state = "library"
        elif el is book_el:
            # 1 回目の押下は選択になり、解除後の 2 回目で開く
            state = "selecting" if presses.count(book_el.desc) == 1 else "reader"

    monkeypatch.setattr(library.ax, "find", fake_find)
    monkeypatch.setattr(library.ax, "description", lambda el: el.desc)
    monkeypatch.setattr(library.ax, "value", lambda el: el.value)
    monkeypatch.setattr(library.ax, "perform", fake_perform)
    monkeypatch.setattr(library.ax, "frame", lambda el: None)
    monkeypatch.setattr(library.ax, "window_frame", lambda app: None)
    monkeypatch.setattr(library.ax, "activate", lambda: None)
    monkeypatch.setattr(library.ax, "is_frontmost", lambda app: True)
    monkeypatch.setattr(library.time, "sleep", lambda s: None)

    library.open_book(object(), parse_book(book_el.desc, book_el.value), sleeper=lambda s: None)

    assert state == "reader"
    assert presses == ["本A, 著者A, ", "Cancel", "本A, 著者A, "]


def test_hide_chrome_sends_escape_until_toolbar_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Kindle 7.71 はツールバーが出ている間ページ送りキーが効かない (実測)。ツールバーは
    マウスが窓の上端を通ると出て自然には消えない。Escape で隠れるが、本の末尾の評価ビューが
    出ているときは 1 回目の Escape がそちらを閉じるので、消えるまで送る。"""
    from kindle_cap import library

    class FakeEl:
        desc = "本を閉じる"

    escapes_needed = 2
    keys: list[int] = []

    def fake_find(app: object, role: str, pred: object) -> list[FakeEl]:
        visible = len(keys) < escapes_needed
        return [FakeEl()] if visible and pred("本を閉じる") else []  # type: ignore[operator]

    monkeypatch.setattr(library.ax, "find", fake_find)
    monkeypatch.setattr(library, "post_key", lambda code: keys.append(code))
    monkeypatch.setattr(library.time, "sleep", lambda s: None)

    assert library.hide_chrome(object()) is True
    assert keys == [53, 53]
    # もう出ていなければ何も送らない (撮影ループで毎ページ呼ぶ)
    assert library.hide_chrome(object()) is False
    assert keys == [53, 53]


# ---------------------------------------------------------------------------
# ダウンロード中に一覧が並び替わっても本を見失わない
# ---------------------------------------------------------------------------


def test_open_book_keeps_looking_when_the_library_reorders_during_download(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未ダウンロードの本を押すとダウンロードが始まり、終わる頃に一覧の中で位置が変わる
    ことがある。先頭から順にスクロールして探している最中に動かれると、その 1 回は
    どの画面にも見つからない (実測: 一覧の 100 冊目あたりから「ライブラリに見つかりません」
    で失敗。直後の本は同じ条件で開けた)。1 回見つからないだけで失敗にせず、探し直す。"""
    from kindle_cap import library

    @dataclass
    class FakeEl:
        desc: str
        value: str | None

    page = 3
    not_yet = "本はダウンロードされていません"
    done = "本がダウンロードされました。"
    target = FakeEl("目当ての本, 著者, ", not_yet)
    others = [FakeEl(f"本{i}, 著者{i}, ", done) for i in range(8)]
    shelf = [*others[:5], target, *others[5:]]  # 目当ての本は 2 画面目
    top = 0
    scans = 0  # 先頭へ戻して探し始めた回数
    downloading_since: int | None = None
    reader_open = False
    presses: list[str] = []

    def fake_find(app: object, role: str, pred: object) -> list[FakeEl]:
        if reader_open or role != "AXButton":
            return []
        return [el for el in shelf[top : top + page] if pred(el.desc)]  # type: ignore[operator]

    def fake_perform(el: FakeEl, action: str) -> None:
        nonlocal top, scans, downloading_since, reader_open
        if action == "AXPress":
            presses.append(el.desc)
            if el is target and target.value == not_yet:
                downloading_since = scans
            elif el is target:
                reader_open = True
        elif action == "AXScrollDownByPage":
            top = min(top + page, max(0, len(shelf) - page))
        elif action == "AXScrollUpByPage":
            if top == 0:
                scans += 1
                if downloading_since is not None and target.value == not_yet:
                    since = scans - downloading_since
                    if since == 2 and target in shelf:
                        shelf.remove(target)  # この 1 回の探索の間は移動中でどこにも居ない
                    elif since >= 3:
                        target.value = done
                        shelf.insert(0, target)  # 一覧の先頭へ移って落ち着いた
            top = max(top - page, 0)

    monkeypatch.setattr(library.ax, "find", fake_find)
    monkeypatch.setattr(library.ax, "description", lambda el: el.desc)
    monkeypatch.setattr(library.ax, "value", lambda el: el.value)
    monkeypatch.setattr(library.ax, "perform", fake_perform)
    monkeypatch.setattr(library.ax, "frame", lambda el: None)
    monkeypatch.setattr(library.ax, "window_frame", lambda app: None)
    monkeypatch.setattr(library.ax, "activate", lambda: None)
    monkeypatch.setattr(library.ax, "is_frontmost", lambda app: True)
    monkeypatch.setattr(library.time, "sleep", lambda s: None)

    library.open_book(object(), parse_book(target.desc, not_yet), sleeper=lambda s: None)

    assert reader_open
    assert presses == ["目当ての本, 著者, ", "目当ての本, 著者, "]  # DL 開始と、開く押下


# ---------------------------------------------------------------------------
# Kindle を前面に出せない間は、失敗を重ねずに待つ
# ---------------------------------------------------------------------------


def test_open_book_waits_while_kindle_cannot_come_to_front(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """macOS の警告ダイアログなどが前面に居座ると、activate しても Kindle は前面に出ない。
    その状態で書籍ボタンを押すと必ず選択モードになり、3 冊続けて失敗して一括撮影が
    中断していた (実測: 深夜にシステムのダイアログが出て停止)。前面に出せるまで待ち、
    出せたらそのまま続ける。"""
    import logging

    from kindle_cap import library

    @dataclass
    class FakeEl:
        desc: str
        value: str | None = None

    book_el = FakeEl("本A, 著者A, ", "本がダウンロードされました。")
    front_answers = iter([False, False, True])  # 3 回目の確認で前面に出られた
    front_checks = 0
    waits: list[float] = []
    reader_open = False
    events: list[str] = []

    def fake_is_frontmost(app: object) -> bool:
        nonlocal front_checks
        front_checks += 1
        answer = next(front_answers, True)
        events.append(f"front={answer}")
        return answer

    def fake_find(app: object, role: str, pred: object) -> list[FakeEl]:
        if role != "AXButton" or reader_open:
            return []
        return [book_el] if pred(book_el.desc) else []  # type: ignore[operator]

    def fake_perform(el: FakeEl, action: str) -> None:
        nonlocal reader_open
        if action == "AXPress":
            events.append("press")
            reader_open = True

    monkeypatch.setattr(library.ax, "find", fake_find)
    monkeypatch.setattr(library.ax, "description", lambda el: el.desc)
    monkeypatch.setattr(library.ax, "value", lambda el: el.value)
    monkeypatch.setattr(library.ax, "perform", fake_perform)
    monkeypatch.setattr(library.ax, "frame", lambda el: None)
    monkeypatch.setattr(library.ax, "window_frame", lambda app: None)
    monkeypatch.setattr(library.ax, "activate", lambda: None)
    monkeypatch.setattr(library.ax, "is_frontmost", fake_is_frontmost)
    monkeypatch.setattr(library.time, "sleep", waits.append)

    caplog.set_level(logging.WARNING, logger="kindle_cap")
    library.open_book(object(), parse_book(book_el.desc, book_el.value), sleeper=lambda s: None)

    assert reader_open
    # 前面に出られるまでは押さない
    assert events == ["front=False", "front=False", "front=True", "press"]
    assert sum(1 for w in waits if w >= 5) == 2  # 出られなかった 2 回は、間を置いて確かめ直す
    assert sum("前面に出せません" in r.getMessage() for r in caplog.records) == 1  # 警告は 1 回


# ---------------------------------------------------------------------------
# ダウンロード待ちの間にリーダーが開いたら、そのまま進む
# ---------------------------------------------------------------------------


def test_open_book_notices_the_reader_opened_while_waiting_for_download(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一覧では未ダウンロードだった本が、1 回目の押下でそのまま開くことがある (一覧を
    読んだ後にダウンロードが済んでいた)。ダウンロードの完了を一覧で待ち続けると、リーダーが
    開いていて書籍ボタンが無いので「ライブラリに見つかりません」で失敗していた (実測)。
    一方、並び替えの最中は一覧が一瞬空に見えるだけなので、それをリーダーと取り違えない。"""
    from kindle_cap import library

    @dataclass
    class FakeEl:
        desc: str
        value: str | None

    not_yet = "本はダウンロードされていません"
    done = "本がダウンロードされました。"

    def run(*, opens_on_first_press: bool) -> tuple[bool, int]:
        target = FakeEl("目当ての本, 著者, ", not_yet)
        shelf = [FakeEl("本0, 著者0, ", done), target]
        reader_open = False
        presses = 0
        blanks_left = 1  # 並び替えの最中: ダウンロード待ちの最初の確認だけ、一覧が空に見える
        blank_next = False

        def fake_find(app: object, role: str, pred: object) -> list[FakeEl]:
            nonlocal blank_next
            if reader_open or role != "AXButton":
                return []
            if blank_next:
                blank_next = False
                return []
            return [el for el in shelf if pred(el.desc)]  # type: ignore[operator]

        def fake_perform(el: FakeEl, action: str) -> None:
            nonlocal reader_open, presses
            if action != "AXPress":
                return
            presses += 1
            if opens_on_first_press or target.value == done:
                reader_open = True
            else:
                target.value = done  # ダウンロードは待っている間に終わる

        def sleeper(sec: float) -> None:
            nonlocal blanks_left, blank_next
            if sec == 3.0 and presses == 1 and not reader_open and blanks_left:
                blanks_left -= 1
                blank_next = True

        monkeypatch.setattr(library.ax, "find", fake_find)
        monkeypatch.setattr(library.ax, "description", lambda el: el.desc)
        monkeypatch.setattr(library.ax, "value", lambda el: el.value)
        monkeypatch.setattr(library.ax, "perform", fake_perform)
        monkeypatch.setattr(library.ax, "frame", lambda el: None)
        monkeypatch.setattr(library.ax, "window_frame", lambda app: None)
        monkeypatch.setattr(library.ax, "activate", lambda: None)
        monkeypatch.setattr(library.ax, "is_frontmost", lambda app: True)
        monkeypatch.setattr(library.time, "sleep", lambda s: None)

        library.open_book(object(), parse_book(target.desc, not_yet), sleeper=sleeper)
        return reader_open, presses

    # 1 回目の押下でそのまま開いた: 一覧を探し続けず、押し直しもしない
    assert run(opens_on_first_press=True) == (True, 1)
    # ふつうの未ダウンロード: 一覧が一瞬空に見えても、ダウンロードの完了を見てからもう一度押す
    assert run(opens_on_first_press=False) == (True, 2)


def test_close_book_trusts_the_screen_when_the_press_reports_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """「本を閉じる」の AXPress は、Kindle の応答が遅いと本が閉じていても err=-25204 を返す
    (実測: 撮り終えた 2 冊が失敗と記録され、起動時の閉じ直しではバッチごと落ちた)。
    エラーが返ったら画面で確かめる: ライブラリに戻れていれば成功、リーダーのままなら押し直し、
    それでも閉じなければ AX のエラーを添えて失敗にする。"""
    from kindle_cap import library

    @dataclass
    class FakeEl:
        desc: str
        value: str | None = None

    def run(
        *, closes_on: int | None, errors: int, blank_lists: int = 0
    ) -> tuple[bool, int, str | None]:
        """closes_on 回目の押下で本が閉じる (None なら閉じない)。最初の errors 回の押下は
        エラーを返す。閉じた直後の blank_lists 回は、一覧がまだ空に見える。
        (閉じたか, 押下回数, 失敗の文言) を返す。"""
        close_button = FakeEl("本を閉じる")
        shelf = [FakeEl("本0, 著者0, ", "本がダウンロードされました。")]
        reader_open = True
        presses = 0

        def fake_find(app: object, role: str, pred: object) -> list[FakeEl]:
            nonlocal blank_lists
            if role != "AXButton":
                return []
            if reader_open:
                return [el for el in [close_button] if pred(el.desc)]  # type: ignore[operator]
            if pred is library._is_book_button and blank_lists:
                blank_lists -= 1
                return []
            return [el for el in shelf if pred(el.desc)]  # type: ignore[operator]

        def fake_perform(el: FakeEl, action: str) -> None:
            nonlocal reader_open, presses
            assert (el, action) == (close_button, "AXPress")
            presses += 1
            if presses == closes_on:
                reader_open = False
            if presses <= errors:
                raise library.ax.KindleAXError("AX action AXPress failed (err=-25204)")

        monkeypatch.setattr(library.ax, "find", fake_find)
        monkeypatch.setattr(library.ax, "value", lambda el: el.value)
        monkeypatch.setattr(library.ax, "perform", fake_perform)
        monkeypatch.setattr(library.ax, "activate", lambda: None)
        monkeypatch.setattr(library.ax, "is_frontmost", lambda app: True)
        monkeypatch.setattr(library.ax, "sweep_mouse", lambda *geometry: None)
        monkeypatch.setattr(library.ax, "park_mouse", lambda *geometry: None)
        monkeypatch.setattr(library.time, "sleep", lambda s: None)

        error = None
        try:
            library.close_book(object(), geometry=(0, 33, 1470, 923))
        except RuntimeError as e:
            error = str(e)
        return not reader_open, presses, error

    # 実測のケース: エラーが返ったが本は閉じている → 成功。押し直さない
    assert run(closes_on=1, errors=1) == (True, 1, None)
    # 閉じた直後で一覧がまだ空に見えても、失敗にも押し直しにもしない
    assert run(closes_on=1, errors=1, blank_lists=1) == (True, 1, None)
    # エラーが返って本当に閉じていない → 押し直して閉じる
    assert run(closes_on=2, errors=1) == (True, 2, None)
    # 何度押しても閉じない → 3 回で諦め、AX のエラーが分かる文言で失敗にする
    closed, presses, error = run(closes_on=None, errors=3)
    assert (closed, presses) == (False, 3)
    assert error is not None and "-25204" in error


def test_open_book_gives_up_early_when_the_download_never_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """サーバーに断られた本は、押してもボタンの値が「本はダウンロードされていません」のまま
    変わらず、画面にエラーも出ない (実測: Kindle のログに ErrorAccessDenied)。「済み」になるのを
    600 秒待っていたので、起動のたびに 1 冊 10 分を使っていた。正常な本は押下の 1 秒後に
    「ダウンロード中(N%)」になる (実測) ので、約 30 秒変わらなければ 1 回だけ押し直し、
    それでも変わらなければ見切る。始まったダウンロードは、遅くても押し直さずに待つ。"""
    from kindle_cap import library

    @dataclass
    class FakeEl:
        desc: str
        value: str

    not_yet = "本はダウンロードされていません"
    done = "本がダウンロードされました。"

    def run(
        *, starts_on_press: int | None, start_delay_polls: int = 0, polls_to_finish: int = 2
    ) -> tuple[bool, int, str | None]:
        """starts_on_press 回目の押下でダウンロードが始まる (None なら始まらない)。その押下から
        start_delay_polls 回の確認 (3 秒おき) の後に「ダウンロード中」になり、さらに
        polls_to_finish 回の確認で済む。(開いたか, 押下回数, 失敗の文言) を返す。"""
        target = FakeEl("目当ての本, 著者, ", not_yet)
        shelf = [FakeEl("本0, 著者0, ", done), target]
        reader_open = False
        presses = 0
        waits = 0
        start_in: int | None = None  # あと何回の確認で「ダウンロード中」になるか
        progress_polls = 0

        def fake_find(app: object, role: str, pred: object) -> list[FakeEl]:
            if reader_open or role != "AXButton":
                return []
            return [el for el in shelf if pred(el.desc)]  # type: ignore[operator]

        def fake_perform(el: FakeEl, action: str) -> None:
            nonlocal reader_open, presses, start_in
            if action != "AXPress":
                return
            presses += 1
            if target.value == done:
                reader_open = True
            elif presses == starts_on_press:
                start_in = start_delay_polls

        def sleeper(sec: float) -> None:
            nonlocal waits, start_in, progress_polls
            if sec != 3.0 or reader_open:
                return
            waits += 1
            if waits > 150:  # 7 分半ぶん。直す前は 600 秒の期限まで回り続ける
                pytest.fail("ダウンロードが始まらないのに待ち続けている")
            if target.value == not_yet and start_in is not None:
                if start_in == 0:
                    target.value = "ダウンロード中(0.0%)"
                else:
                    start_in -= 1
            elif target.value.startswith("ダウンロード中"):
                progress_polls += 1
                if progress_polls >= polls_to_finish:
                    target.value = done

        monkeypatch.setattr(library.ax, "find", fake_find)
        monkeypatch.setattr(library.ax, "description", lambda el: el.desc)
        monkeypatch.setattr(library.ax, "value", lambda el: el.value)
        monkeypatch.setattr(library.ax, "perform", fake_perform)
        monkeypatch.setattr(library.ax, "frame", lambda el: None)
        monkeypatch.setattr(library.ax, "window_frame", lambda app: None)
        monkeypatch.setattr(library.ax, "activate", lambda: None)
        monkeypatch.setattr(library.ax, "is_frontmost", lambda app: True)
        monkeypatch.setattr(library.time, "sleep", lambda s: None)

        error = None
        try:
            library.open_book(object(), parse_book(target.desc, not_yet), sleeper=sleeper)
        except Exception as e:
            error = str(e)
        return reader_open, presses, error

    # 断られた本: 1 回だけ押し直して見切る (開く押下はしない)。文言で確かめ方を伝える
    opened, presses, error = run(starts_on_press=None)
    assert (opened, presses) == (False, 2)
    assert error is not None and "ダウンロードが始まりません" in error
    # 1 回目の押下が効いていなかった: 押し直しで始まり、済んだら開く
    assert run(starts_on_press=2) == (True, 3, None)
    # 始まるのが遅い (27 秒後): 押し直さない
    assert run(starts_on_press=1, start_delay_polls=9) == (True, 2, None)
    # 始まったが遅い (3 分かかる): 押し直しも見切りもせず、済むまで待つ
    assert run(starts_on_press=1, polls_to_finish=60) == (True, 2, None)
