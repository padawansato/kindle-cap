"""Kindle.app のライブラリ画面から書籍を列挙し、本を開く / 閉じる.

ライブラリの各書籍は AXButton で、description が
`"タイトル, 著者, 既読|NEW|PDF|サンプル, "`、value が
`"本がダウンロードされました。読書はNパーセント完了しています"` /
`"本はダウンロードされていません"` (実測、Kindle 7.68)。
可視分しか AX に出ないので、ボタンに AXScrollDownByPage を perform して
スクロールしながら集める。
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from . import ax
from .background import post_key

logger = logging.getLogger(__name__)

# "巻" はシリーズ (複数巻をまとめた 1 ボタン)。漫画などが該当し、方針として対象外
_KNOWN_TAGS = frozenset(
    {"既読", "NEW", "PDF", "サンプル", "巻", "Prime Reading", "Kindle Unlimited"}
)
_PROGRESS_RE = re.compile(r"(\d+)パーセント")
_DOWNLOADED = "ダウンロードされました"
_NOT_DOWNLOADED = "本はダウンロードされていません"
# 押してから「未ダウンロード」のまま変わらないのを、3 秒おきに何回まで待つか (約 30 秒)。
# 正常な本は押下の 1 秒後に「ダウンロード中(0.0%)」になる (実測)。サーバーに断られた本は
# 画面にエラーが出ず、値も変わらない (実測: Kindle のログに ErrorAccessDenied、issue #162)
_DOWNLOAD_START_POLLS = 10
_CLOSE_BOOK = "本を閉じる"
# Kindle が前面でない時にライブラリの書籍ボタンを AXPress すると、開く代わりに
# 選択モード (「N件の選択されたアイテム」「キャンセル」「アクション」) になる (issue #84)。
# Kindle 7.71 ではボタンが英語 (「Cancel」「Actions」) で、前面に居ても選択になることがある
_CANCEL_SELECTION = frozenset({"キャンセル", "Cancel"})
_MAX_PRESS_ATTEMPTS = 3
# Kindle を前面に出せないとき、確かめ直す間隔 (秒) と、警告を出し直す間隔 (回。約 5 分ごと)
_FRONT_RETRY_SEC = 10.0
_FRONT_REMIND_EVERY = 30
# 一覧に本が見つからないとき、探し直す回数と間隔 (並び替えが落ち着くのを待つ)
_FIND_ATTEMPTS = 4
_FIND_RETRY_WAIT = 2.0
# 書籍情報シート (サンプルを開くと出る) や、本の末尾の評価ビューの閉じるボタン
_CLOSE_SHEET = "閉じる"
_DISMISS_TRIES = 3  # 「閉じる」を押し直す上限 (消えないシートを押し続けない)
# リーダー右上に出るヒントのポップアップ (「勉強に役立つ機能 … お試しください。」+「OK」)。
# 初めて開く本で出て、出ている間はキー送りがポップアップに食われページが止まる (issue #127)
_CLOSE_HINT = "OK"
# 読書位置の同期シート (本を開いた直後に出る。「最新の位置に移動」/「位置Nに戻る」)。
# ハンドルも「閉じる」と名乗るが AXPress は効かず、Escape で消える (issue #86)
_SYNC_SHEET_RE = re.compile(r"最新の位置に移動|位置\s*\d+に戻る")
_KEY_ESCAPE = 53
# リーダーの任意位置への移動 (chrome「その他のオプション」→「次の位置No.に移動:」→
# 「位置No.」欄 + 「移動」)。実測は位置番号の本のみ。固定ページの本では項目名が
# 違う可能性があるので「…に移動」で探す
_MORE_OPTIONS = "その他のオプション"
_CLOSE_MENU = "メニューを閉じる"
_GOTO_MENU_SUFFIX = "に移動"
_GOTO_CONFIRM = "移動"
_GOTO_CANCEL = "キャンセル"
_MAX_NAME_LEN = 80


@dataclass(frozen=True)
class Book:
    title: str
    author: str
    tags: tuple[str, ...]
    downloaded: bool
    progress_pct: int | None
    description: str  # AX の生文字列 (重複判定キー)

    @property
    def is_sample(self) -> bool:
        return "サンプル" in self.tags

    @property
    def is_pdf(self) -> bool:
        return "PDF" in self.tags

    @property
    def is_series(self) -> bool:
        return "巻" in self.tags


def parse_book(description: str, value: str | None) -> Book:
    """`"タイトル, 著者, タグ, "` + value → Book.

    末尾側から既知タグを剥がし、最初の ", " までをタイトル、残りを著者にする。
    欧米著者名は "Karp, Alexander C.; Zamiska, Nicholas W." のように ", " を含むが、
    日本語タイトルが ", " を含むことはまず無いのでこの切り方が最も外れにくい。"""
    parts = [p.strip() for p in description.split(", ")]
    while parts and parts[-1] == "":
        parts.pop()
    tags: list[str] = []
    while parts and parts[-1] in _KNOWN_TAGS:
        tags.insert(0, parts.pop())
    title = parts[0] if parts else ""
    author = ", ".join(parts[1:])
    v = value or ""
    m = _PROGRESS_RE.search(v)
    return Book(
        title=title,
        author=author,
        tags=tuple(tags),
        downloaded=_DOWNLOADED in v,
        progress_pct=int(m.group(1)) if m else None,
        description=description,
    )


def safe_name(title: str) -> str:
    """出力ディレクトリ名として使える 1 階層分の名前 (CaptureConfig.name の制約を満たす)."""
    name = title.replace("/", "／").replace("\x00", "").strip()
    name = name[:_MAX_NAME_LEN].rstrip()
    if name in ("", ".", ".."):
        name = "untitled"
    return name


def _is_book_button(desc: str) -> bool:
    return ", " in desc


def visible_books(app: ax.AXElement) -> list[ax.AXElement]:
    """いま AX に出ている書籍ボタン。

    Kindle 7.71 でライブラリ下部に付いた「続きを読む」バー
    (`"タイトル, 8%まで読んでいます, 著者"`) も description に ", " を含む AXButton だが、
    value を持たず AXScrollDownByPage も効かない。書籍ボタンはダウンロード中も含めて
    必ず value を持つ (実測) ので、value の有無で外す。"""
    return [b for b in ax.find(app, "AXButton", _is_book_button) if ax.value(b) is not None]


def scroll_to_top(app: ax.AXElement) -> None:
    prev: list[str] | None = None
    for _ in range(100):
        buttons = visible_books(app)
        names = [ax.description(b) for b in buttons]
        if not buttons or names == prev:
            return
        prev = names
        ax.perform(buttons[0], "AXScrollUpByPage")
        time.sleep(0.5)


def list_books(app: ax.AXElement) -> list[Book]:
    """ライブラリを上から下までスクロールして全書籍を集める (表示順)."""
    scroll_to_top(app)
    seen: dict[str, Book] = {}
    stale = 0
    for _ in range(500):
        buttons = visible_books(app)
        new = 0
        for b in buttons:
            desc = ax.description(b)
            if desc not in seen:
                seen[desc] = parse_book(desc, ax.value(b))
                new += 1
        if not buttons:
            break
        stale = 0 if new else stale + 1
        if stale >= 2:  # 2 回続けて新顔なし → 末尾
            break
        ax.perform(buttons[-1], "AXScrollDownByPage")
        time.sleep(0.5)
    logger.info("ライブラリ: %d 冊", len(seen))
    return list(seen.values())


def _same_book(desc: str, book: Book) -> bool:
    """description はダウンロード状態でタグが変わりうるので、タイトルと著者で突き合わせる."""
    other = parse_book(desc, None)
    return other.title == book.title and other.author == book.author


def _find_button(app: ax.AXElement, book: Book) -> ax.AXElement:
    """スクロールしながら目的の書籍ボタンを探す (可視分しか AX に出ないため)."""
    scroll_to_top(app)
    prev: list[str] | None = None
    for _ in range(500):
        buttons = visible_books(app)
        names = [ax.description(b) for b in buttons]
        for b, name in zip(buttons, names, strict=True):
            if _same_book(name, book):
                return b
        if not buttons or names == prev:
            break
        prev = names
        ax.perform(buttons[-1], "AXScrollDownByPage")
        time.sleep(0.5)
    raise LookupError(f"ライブラリに見つかりません: {book.title}")


def _find_button_patiently(
    app: ax.AXElement, book: Book, *, sleeper: Callable[[float], None] | None = None
) -> ax.AXElement:
    """`_find_button` で見つからなくても、少し待って数回探し直す.

    ダウンロードの開始・完了や本を閉じた直後は一覧が並び替わる。先頭から順にスクロール
    して探している最中に本が別の位置へ移ると、その 1 回はどの画面にも見つからない
    (実測: 一覧の 100 冊目あたりから起き始めた。探索に時間がかかる深い位置の本ほど当たりやすい)。"""
    wait = sleeper if sleeper is not None else time.sleep
    for attempt in range(1, _FIND_ATTEMPTS + 1):
        try:
            return _find_button(app, book)
        except LookupError:
            if attempt == _FIND_ATTEMPTS:
                raise
            logger.info(
                "一覧に見つかりません。並び替え中かもしれないので探し直します (%d 回目): %s",
                attempt,
                book.title,
            )
            wait(_FIND_RETRY_WAIT)
    raise AssertionError("unreachable")


def _visible_button(app: ax.AXElement, book: Book) -> ax.AXElement | None:
    """スクロールせずに、いま AX に出ているボタンから探す."""
    for b in visible_books(app):
        if _same_book(ax.description(b), book):
            return b
    return None


def _fully_inside_window(app: ax.AXElement, button: ax.AXElement) -> bool:
    win = ax.window_frame(app)
    f = ax.frame(button)
    if win is None or f is None:
        return True  # 判定できなければ押してみる
    wx, wy, ww, wh = win
    x, y, w, h = f
    return x >= wx and y >= wy and x + w <= wx + ww and y + h <= wy + wh


def bring_to_front(app: ax.AXElement) -> None:
    """Kindle を前面に出す。出せない間は、出せるようになるまで待つ.

    macOS の警告ダイアログなど別のアプリの窓が前面に居座ると、activate しても Kindle は
    前面に出ない。その状態では書籍ボタンの押下が必ず選択モードになり、マウスを掃いても
    ツールバーが出ないので、進めても失敗を重ねるだけになる (実測: 深夜にシステムの
    ダイアログが出て、本を開けない失敗が 3 冊続き一括撮影が中断した)。ダイアログが
    閉じられれば、そのまま続きから進む。"""
    attempts = 0
    while True:
        ax.activate()
        time.sleep(0.3)
        if ax.is_frontmost(app) is not False:  # AX で読めない (None) ときは止めない
            if attempts:
                logger.info("Kindle を前面に出せました。続けます")
            return
        if attempts % _FRONT_REMIND_EVERY == 0:
            logger.warning(
                "Kindle を前面に出せません。別のアプリのダイアログ (macOS の警告など) が"
                "前面に出ている可能性があります。閉じられるまで待ちます"
            )
        attempts += 1
        time.sleep(_FRONT_RETRY_SEC)


def _press_book(app: ax.AXElement, book: Book) -> ax.AXElement:
    """書籍ボタンを完全に画面内へ入れてから押す。画面端に半分だけ見えている
    ボタンは AX ツリーには出るが、押しても反応しない (実測)。
    `_find_button` はスクロール位置を先頭に戻すので、入れ直した後は可視分から探す。"""
    button = _find_button_patiently(app, book)
    for _ in range(3):
        logger.debug("button frame=%s window=%s", ax.frame(button), ax.window_frame(app))
        if _fully_inside_window(app, button):
            break
        ax.perform(button, "AXScrollToVisible")
        time.sleep(0.8)
        button = _visible_button(app, book) or button
    logger.debug("press: inside=%s", _fully_inside_window(app, button))
    # 背面撮影 (issue #84) 中にユーザーが別アプリを前面にしていると、AXPress が
    # 「開く」ではなく選択モードになる。押す直前に必ず前面に出す。それでも選択に
    # なったら (Kindle 7.71 で実測) 解除し、前面化を長めに待って押し直す
    for attempt in range(_MAX_PRESS_ATTEMPTS):
        bring_to_front(app)
        time.sleep(attempt)
        cancel_selection(app)
        ax.perform(button, "AXPress")
        time.sleep(0.5)
        if not cancel_selection(app):
            return button
        logger.warning(
            "書籍ボタンの押下が選択モードになりました。解除して押し直します (%d 回目)", attempt + 1
        )
        button = _visible_button(app, book) or button
    raise RuntimeError(f"書籍ボタンを押しても選択モードになります: {book.title}")


def cancel_selection(app: ax.AXElement) -> bool:
    """ライブラリが選択モードになっていれば「キャンセル」を押して戻す。戻したら True."""
    buttons = ax.find(app, "AXButton", _CANCEL_SELECTION.__contains__)
    if not buttons:
        return False
    logger.info("ライブラリの選択モードを解除します")
    ax.perform(buttons[0], "AXPress")
    time.sleep(0.5)
    return True


def in_reader(app: ax.AXElement) -> bool:
    """ライブラリの書籍ボタンが 1 つも無ければリーダー画面とみなす."""
    return not visible_books(app)


def _reader_opened(app: ax.AXElement, sleeper: Callable[[float], None]) -> bool:
    """書籍ボタンが 1 つも無い状態が続いていれば、リーダーが開いたとみなす.

    並び替えの最中は一覧が一瞬空に見えることがあるので、間を置いて 2 回確かめる。"""
    if not in_reader(app):
        return False
    sleeper(1.0)
    return in_reader(app)


def open_book(
    app: ax.AXElement,
    book: Book,
    *,
    download_timeout: float = 600.0,
    sleeper: Callable[[float], None] = time.sleep,
) -> None:
    """書籍ボタンを押して開く。未ダウンロードなら 1 回目の押下で DL が始まるので、
    「ダウンロードされました」になるまで待ってもう一度押す。

    押しても「未ダウンロード」のまま変わらない本は、1 回だけ押し直し、それでも始まらなければ
    見切る (Kindle がダウンロードを断っている。600 秒待っても変わらない、issue #162)。

    一覧を読んだ後にダウンロードが済んでいた本は、1 回目の押下でそのまま開く。その場合は
    リーダーに書籍ボタンが無く、一覧で完了を待っても見つからないので、待たずに進む (実測)。

    ライブラリの上にシートが残っていると押下もスクロールも効かないので、探す前に閉じる
    (issue #131)。"""
    dismiss_sheet(app)
    _press_book(app, book)
    if not book.downloaded:
        logger.info("ダウンロード待ち: %s", book.title)
        deadline = time.monotonic() + download_timeout
        opened = False
        idle_polls = 0  # 押してから「未ダウンロード」のまま変わらなかった確認の回数
        pressed_again = False
        while True:
            sleeper(3.0)
            if _reader_opened(app, sleeper):
                logger.info("ダウンロード待ちの間にリーダーが開きました: %s", book.title)
                opened = True
                break
            button = _find_button_patiently(app, book, sleeper=sleeper)
            state = ax.value(button) or ""
            if _DOWNLOADED in state:
                break
            idle_polls = idle_polls + 1 if _NOT_DOWNLOADED in state else 0
            if idle_polls >= _DOWNLOAD_START_POLLS:
                if pressed_again:
                    raise TimeoutError(
                        f"ダウンロードが始まりません: {book.title} "
                        "(Kindle がダウンロードを断っている可能性があります。"
                        "Kindle でこの本を開いて、表示を確かめてください)"
                    )
                logger.warning("ダウンロードが始まりません。もう一度押します: %s", book.title)
                _press_book(app, book)
                pressed_again = True
                idle_polls = 0
            if time.monotonic() > deadline:
                raise TimeoutError(
                    f"ダウンロードが {download_timeout:.0f} 秒で終わりません: {book.title}"
                )
        if not opened:
            _press_book(app, book)
    deadline = time.monotonic() + 60.0
    while not in_reader(app):
        logger.debug("リーダー待ち: visible_books=%d", len(visible_books(app)))
        if time.monotonic() > deadline:
            raise TimeoutError(f"リーダーが開きません: {book.title}")
        sleeper(1.0)
    sleeper(3.0)  # 描画待ち
    dismiss_sheet(app)


def dismiss_sheet(app: ax.AXElement) -> bool:
    """リーダーに被さるシートがあれば閉じる。閉じたら True.

    - 読書位置の同期シート (「最新の位置に移動」「位置Nに戻る」): 本を開いた直後に出て、
      ページ送りしても残りページ画像に写り込む。Kindle の pid 宛て Escape で消える
      (前面でなくてよい) (issue #86)
    - 書籍情報シート (「閉じる」「シェア」): サンプル本を開いたときに出る。出ている間は
      chrome (本を閉じる等) に届かない。「閉じる」を AXPress
    - ヒントのポップアップ (「勉強に役立つ機能」+「OK」): 初めて開く本で出る。出ている間は
      ページ送りが効かず、同じページを撮り続けて終端と誤認する。「OK」を AXPress (issue #127)
    """
    if ax.find(app, "AXButton", lambda d: _SYNC_SHEET_RE.search(d) is not None):
        logger.info("読書位置の同期シートを閉じます (Escape)")
        post_key(_KEY_ESCAPE)
        time.sleep(1.0)
        return True
    for label, what in ((_CLOSE_SHEET, "書籍情報シート"), (_CLOSE_HINT, "ヒントのポップアップ")):
        buttons = ax.find(app, "AXButton", label.__eq__)
        if not buttons:
            continue
        logger.info("%sを閉じます", what)
        # 出た直後の押下は効かないことがある (本の末尾の評価ビューで実測: 1 回目は効かず
        # 2 回目で閉じる)。閉じたものとして進むと、先頭戻しが同じ 2 画面を行き来して
        # 終わらない (#174)。消えたかを確かめて押し直す
        for _ in range(_DISMISS_TRIES):
            ax.perform(buttons[0], "AXPress")
            time.sleep(1.0)
            buttons = ax.find(app, "AXButton", label.__eq__)
            if not buttons:
                break
        else:
            logger.warning("%sを %d 回押しても閉じられません", what, _DISMISS_TRIES)
        return True
    return False


def chrome_visible(app: ax.AXElement) -> bool:
    """リーダーのツールバー (chrome) が出ているか。「本を閉じる」ボタンの有無で見る."""
    return bool(ax.find(app, "AXButton", _CLOSE_BOOK.__eq__))


def hide_chrome(app: ax.AXElement) -> bool:
    """リーダーのツールバー (chrome) が出ていれば隠す。隠したら True.

    Kindle 7.71 は chrome が出ている間ページ送りキーが効かない。chrome はマウスが窓の
    上端 (ツールバーの帯) で動くと出て、マウスが止まっていても自然には消えない (実測)。
    Kindle の pid 宛ての Escape で隠れる (前面でなくてよい)。本の末尾の評価ビューが
    出ているときは 1 回目の Escape がそちらを閉じるので、消えるまで送る。"""
    hidden = False
    for _ in range(3):
        if not chrome_visible(app):
            return hidden
        post_key(_KEY_ESCAPE)
        time.sleep(0.5)
        hidden = True
    if chrome_visible(app):
        logger.warning("ツールバーを隠せません (マウスが窓の上端で動き続けている可能性)")
    return hidden


def close_book(app: ax.AXElement, *, geometry: tuple[int, int, int, int]) -> None:
    """chrome を出して「本を閉じる」を押し、ライブラリに戻る.

    Kindle の応答が遅いと、AXPress は本が閉じていても err=-25204 を返す (実測)。
    エラーが返ったときは画面で確かめ、リーダーのままなら押し直す。"""
    bring_to_front(app)  # 背面撮影の後はユーザーの別アプリが前面にいることがある (issue #84)
    press_error: ax.KindleAXError | None = None
    for _ in range(3):
        dismiss_sheet(app)
        ax.sweep_mouse(*geometry)
        buttons = ax.find(app, "AXButton", lambda d: d == _CLOSE_BOOK)
        if not buttons:
            continue
        try:
            ax.perform(buttons[0], "AXPress")
        except ax.KindleAXError as e:
            press_error = e
        else:
            press_error = None
        ax.park_mouse(*geometry)
        time.sleep(2.0)
        if press_error is None:
            return
        if not in_reader(app):
            logger.info("「本を閉じる」はエラーを返しましたが、本は閉じています (%s)", press_error)
            return
        logger.warning("「本を閉じる」を押せませんでした。やり直します (%s)", press_error)
    if in_reader(app):
        if press_error is not None:
            raise RuntimeError(
                f"「本を閉じる」を押しても閉じません: {press_error}"
            ) from press_error
        raise RuntimeError("「本を閉じる」ボタンが見つかりません")


def goto_location(app: ax.AXElement, number: int, *, geometry: tuple[int, int, int, int]) -> None:
    """リーダーで位置番号 `number` へ移動する.

    chrome の「その他のオプション」を押すと右にメニューが出て、そこの
    「次の位置No.に移動:」で「位置No. (1 ～ N) を入力してください。」ダイアログが出る。
    「位置No.」の AXTextField に AXValue で番号を入れ、「移動」を押す (実測、Kindle 7.68)。
    ダイアログが残ったら (範囲外など) 「キャンセル」で閉じて例外にする。"""
    bring_to_front(app)
    dismiss_sheet(app)
    more: list[ax.AXElement] = []
    for _ in range(3):
        ax.sweep_mouse(*geometry)
        more = ax.find(app, "AXButton", lambda d: d == _MORE_OPTIONS)
        if more:
            break
    if not more:
        raise RuntimeError(f"「{_MORE_OPTIONS}」ボタンが見つかりません")
    ax.perform(more[0], "AXPress")
    time.sleep(1.0)
    items = ax.find(app, "AXButton", lambda d: d.rstrip(":：").endswith(_GOTO_MENU_SUFFIX))
    if not items:
        close = ax.find(app, "AXButton", lambda d: d == _CLOSE_MENU)
        if close:
            ax.perform(close[0], "AXPress")
        raise RuntimeError("「次の位置No.に移動」がメニューにありません")
    logger.debug("移動メニュー: %s", ax.description(items[0]))
    ax.perform(items[0], "AXPress")
    time.sleep(1.0)
    fields = ax.find(app, "AXTextField", lambda _d: True)
    if not fields:
        raise RuntimeError("位置の入力欄が見つかりません")
    ax.set_value(fields[0], str(number))
    time.sleep(0.3)
    confirm = ax.find(app, "AXButton", lambda d: d == _GOTO_CONFIRM)
    if not confirm:
        raise RuntimeError(f"「{_GOTO_CONFIRM}」ボタンが見つかりません")
    ax.perform(confirm[0], "AXPress")
    time.sleep(1.5)
    if ax.find(app, "AXTextField", lambda _d: True):
        cancel = ax.find(app, "AXButton", lambda d: d == _GOTO_CANCEL)
        if cancel:
            ax.perform(cancel[0], "AXPress")
        raise RuntimeError(f"位置 {number} へ移動できません (ダイアログが閉じない)")
    ax.park_mouse(*geometry)
