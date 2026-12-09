"""リーダー画面での先頭移動と綴じ方向の判定.

Kindle.app (新版) は URL スキームやメニューで「先頭へ」ができないので、
前ページキーをスクリーンショットの md5 が変わらなくなるまで送って先頭に戻す。
どちらのキーが「前」かは、chrome 表示時に出るステータス文の番号の動きで判断する。

ステータス文は Kindle 7.68 まで `"N ページ中の M ページ目 · …"` / `"位置No. M/N · P%"`、
7.71 からは現在ページの数字だけ (`"8"`) で総ページ数が出ない。7.71 では位置移動の後、
移動前の位置の番号も「戻り先の印」として並び、本を閉じても残る。印と現在位置は
AX の属性では見分けられず、表紙のように番号の無い画面では印だけが見える (実測)。

そこで 1 回の読み取りの値には頼らず、キーを 1 回押して画面が変わったときに
「消えた番号 → 現れた番号」を実際の移動とみなして向きを決める。どちらの読み取りにも
残っている番号は印なので無視する。

7.71 は chrome が出ている間ページ送りキーが効かない (実測) ので、画面が 1 回変わらない
だけでは端と決めず、もう 1 回押して確かめる。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence

from .config import Direction

logger = logging.getLogger(__name__)

KEY_LEFT = 123
KEY_RIGHT = 124

# 固定ページの本: "323ページ中の3ページ目 · …"  / 位置番号の本 (小説など): "位置No. 24/30 · 82%"
_STATUS_PAGE_RE = re.compile(r"(\d+)ページ中の(\d+)ページ目")
_STATUS_LOC_RE = re.compile(r"位置\s*No\.?\s*(\d+)\s*/\s*(\d+)")
# Kindle 7.71: 現在ページの数字だけ ("8")。総ページ数は出ない
_STATUS_NUMBER_RE = re.compile(r"\s*(\d+)\s*")

Status = tuple[int, int]  # (総ページ数, 現在ページ)。総ページ数が分からないときは 0

# 向きが決まるまでに一方向へ試しに進む回数の上限。表紙の後に番号の無いページ
# (扉・目次) が続く本で、番号が 2 画面続けて読めるところまで進む。少ないと、左キーが
# 「次」の本で本の末尾まで行ってから戻ることになる (実測: 8 では足りない本があり、先頭戻しに 9 分)
_MAX_PROBES = 20
# 番号の動きが読めなかったとき、端に居てこの番号以下なら先頭とみなす (見開きは 2 ページ目を示す)
_FIRST_PAGES = 2
# 位置移動は指定した番号を含む画面に着くので、表示される番号は指定より少し小さいことがある
# (実測: ページ番号の本で 8 を指定して表示は 6)。1 画面で進む番号の幅が分からないときの既定
_GOTO_SLACK = 3


def parse_status(text: str | None) -> Status | None:
    if not text:
        return None
    if m := _STATUS_PAGE_RE.search(text):
        return (int(m.group(1)), int(m.group(2)))
    if m := _STATUS_LOC_RE.search(text):
        return (int(m.group(2)), int(m.group(1)))
    if m := _STATUS_NUMBER_RE.fullmatch(text):
        return (0, int(m.group(1)))
    return None


def goto_slack(end_positions: Sequence[int], n_pages: int) -> int:
    """位置移動の着地を「目的の画面」とみなす許容幅を、撮った本の 1 画面ぶんの番号から決める.

    1 画面で進む番号は本によって違う: ページ番号の本は見開きで 2、位置番号の本は数十
    (実測: 全 10117 を 310 枚、324 を指定して表示は 290)。撮影終了時に並んでいた番号の
    最大 (末尾の位置) を枚数で割った平均の 2 倍までを同じ画面の範囲とみなす。"""
    if not end_positions or n_pages <= 0:
        return _GOTO_SLACK
    per_screen = -(-max(end_positions) // n_pages)  # 切り上げ
    return max(_GOTO_SLACK, 2 * per_screen)


def _other_key(key: int) -> int:
    return KEY_RIGHT if key == KEY_LEFT else KEY_LEFT


def _direction_for_prev(prev_key: int) -> Direction:
    """kindle_cap.keys の対応 (RTL → 次=右キー) に合わせる。前が左なら次は右 → RTL。"""
    return Direction.RTL if prev_key == KEY_LEFT else Direction.LTR


def _prev_key_from_move(key: int, before: Sequence[int], after: Sequence[int]) -> int | None:
    """`key` を 1 回押して画面が変わったときの番号の変化から「前ページ」キーを決める.

    消えた番号が移動前の位置、現れた番号が移動後の位置。どちらにも残っている番号は
    戻り先の印なので数えない。片方しか読めない (番号の無い画面との行き来) ときは決めない。"""
    gone = [n for n in before if n not in after]
    new = [n for n in after if n not in before]
    if len(gone) != 1 or len(new) != 1:
        return None
    key_is_next = new[0] > gone[0]
    return _other_key(key) if key_is_next else key


def rewind_to_start(
    *,
    press: Callable[[int], None],
    page_hash: Callable[[], str],
    read_positions: Callable[[], list[int]],
    sleeper: Callable[[float], None],
    wait: float,
    max_presses: int = 3000,
) -> Direction:
    """本の先頭まで戻し、撮影に使う綴じ方向を返す.

    `read_positions` はステータスに並んでいる番号をすべて返す (現在位置と、あれば
    戻り先の印。番号の無い画面では現在位置は含まれない)。

    1. 左キーで数画面進み、番号の動きから前/次が分かれば、前キーを画面が変わらなく
       なるまで送る。
    2. 分からなければ (左端に居た、番号の無い画面が続いた) 左端まで行き、今度は右キーで
       数画面進んで同じように調べる。
    3. それでも分からなければ (番号の無い本)、左端に番号が無いか 1〜2 なら先頭、
       それより大きければ末尾とみなす。確かめようがないので警告を残す。
    """
    pressed = 0
    last = page_hash()

    def step(key: int) -> bool:
        """key を 1 回押し、画面が変わったら True."""
        nonlocal pressed, last
        if pressed >= max_presses:
            raise RuntimeError(
                f"{max_presses} 回押しても先頭に着きません (キー {key})。"
                "Kindle にフォーカスが無いかページ送りが効いていません"
            )
        press(key)
        pressed += 1
        sleeper(wait)
        current = page_hash()
        moved = current != last
        last = current
        return moved

    def press_until_stable(key: int) -> None:
        # 1 回変わらないだけでは端と決めない (キーの取りこぼし・描画の遅れ)
        unchanged = 0
        while unchanged < 2:
            unchanged = 0 if step(key) else unchanged + 1

    def probe(key: int) -> int | None:
        """key の方向へ数画面進み、番号の動きから「前ページ」キーが分かれば返す."""
        before = read_positions()
        for _ in range(_MAX_PROBES):
            if not step(key):
                return None  # 端に居る (またはキーが届かなかった)
            after = read_positions()
            prev = _prev_key_from_move(key, before, after)
            if prev is not None:
                logger.debug("キー %d で番号 %s → %s: 前ページキー=%d", key, before, after, prev)
                return prev
            before = after
        return None

    prev_key = probe(KEY_LEFT)
    if prev_key is None:
        press_until_stable(KEY_LEFT)
        prev_key = probe(KEY_RIGHT)
    if prev_key is not None:
        press_until_stable(prev_key)
        return _direction_for_prev(prev_key)

    press_until_stable(KEY_LEFT)
    positions = read_positions()
    at_beginning = not positions or min(positions) <= _FIRST_PAGES
    logger.warning(
        "番号の動きから綴じ方向を決められません。左端 (番号 %s) を%sとみなします",
        positions,
        "先頭" if at_beginning else "末尾",
    )
    if at_beginning:
        return _direction_for_prev(KEY_LEFT)
    press_until_stable(KEY_RIGHT)
    return _direction_for_prev(KEY_RIGHT)


def restore_position(
    saved: Status | None,
    *,
    goto: Callable[[int], None],
    read_positions: Callable[[], list[int]],
    slack: int = _GOTO_SLACK,
) -> bool:
    """撮影前に記録した位置 `saved` へ戻す。目的の画面に着いたら True.

    `saved` が None (表紙などステータス文が無い) か 1 (先頭) なら、撮影は先頭から
    始まって先頭の状態と区別が付かないので戻さない。`goto` はリーダーの
    「次の位置No.に移動:」ダイアログに番号を入れて移動する I/O 側の関数。
    失敗しても撮影結果は失いたくないので、例外は握って警告にとどめる。

    移動後は移動前の位置も戻り先の印として並ぶ (Kindle 7.71) ので、並んだ番号の
    どれかが目的の番号かその手前 `slack` 以内なら着いたとみなす (`goto_slack` で決める)。"""
    if saved is None or saved[1] <= 1:
        logger.info("撮影前の位置は先頭 (%s) なので戻しません", saved)
        return False
    target = saved[1]
    try:
        goto(target)
        after = read_positions()
    except Exception as e:
        logger.warning("読書位置を %d に戻せませんでした: %s", target, e)
        return False
    landed = [n for n in after if target - slack <= n <= target]
    if not landed:
        logger.warning("読書位置を %d に戻そうとしましたが %s に着きました", target, after)
        return False
    logger.info("読書位置を %d に戻しました (表示は %d)", target, max(landed))
    return True
