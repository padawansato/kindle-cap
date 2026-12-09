"""Combine PNG images into a single PDF using img2pdf.

ページごとの埋め込み方は 3 通り:

- 何も指定しなければ PNG を lossless で埋め込む (img2pdf のデフォルト動作)。
- `jpeg_quality` を指定すると、Pillow で JPEG に再圧縮して埋め込む。PDF サイズを
  ~1/10 にできる (テキスト書籍向けの trade-off オプション)。
- `gray_levels` を指定すると、色のないページだけ、その階調数のグレー PNG にして
  lossless で埋め込む。文字だけのページは画素のほぼ全部が濃淡だけなので、16 階調なら
  JPEG quality 80 の約半分のサイズで、しかも元画像に近い (実測: PSNR 46.8dB 対 41.5dB。
  JPEG は白地の 2.7% に輪郭のノイズを出すが、こちらは 0)。色のあるページは上の 2 つの
  どちらかのまま。

`progress=True` かつ変換がありかつページ数 >= 2 のとき、tqdm で変換ループの進捗を
stderr に表示する (issue #53)。1000+ ページ書籍で silent な変換中にハング判定
されないようにするのが目的。
"""

import errno
import os
import sys
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

import img2pdf
from PIL import Image, ImageChops
from tqdm import tqdm

from .config import GRAY_LEVEL_BITS

# 色の判定から外す上端の割合。窓のタイトルバー (信号機ボタンが色付きで写る) は本の中身ではない。
# 実測で 2940x1846 の画像のうち上端 56px (3.0%)
_TITLE_BAR_FRACTION = 0.035
# 1/4 に縮めた画像で、|R-G| + |G-B| がこれ以上の画素を「色付き」と数える
_COLOR_DIFF_MIN = 13
# 色付き画素がこの割合以下なら色のないページ。撮影済み 384 枚の実測で、文字だけのページは
# ちょうど 0、青いリンク文字が少しあるページは 0.001% 以上だった。数画素の誤差だけ許す
_COLOR_RATIO_MAX = 1e-5
# ページの変換に使うスレッド数。Pillow のデコード・圧縮は GIL を放すので並列が効く
# (実測: 6 スレッドで 2.7 倍)
_WORKERS = min(8, os.cpu_count() or 1)

PageInput = str | bytes  # img2pdf に渡す 1 ページぶん (PNG のパス、または変換済みの画像データ)


class PdfBuildError(Exception):
    """build_pdf がディスク容量不足など予測可能な要因で失敗したことを表す."""


def _has_color(rgb: Image.Image) -> bool:
    """本文に色があるか。濃淡だけ (R = G = B) のページなら False."""
    width, height = rgb.size
    body = rgb.crop((0, round(height * _TITLE_BAR_FRACTION), width, height))
    small = body.resize(
        (max(1, body.width // 4), max(1, body.height // 4)), Image.Resampling.BILINEAR
    )
    r, g, b = small.split()
    spread = ImageChops.add(ImageChops.difference(r, g), ImageChops.difference(g, b))
    colored = sum(spread.histogram()[_COLOR_DIFF_MIN:])
    return colored > _COLOR_RATIO_MAX * small.width * small.height


def _gray_png_bytes(rgb: Image.Image, levels: int) -> bytes:
    """濃淡を `levels` 階調に丸めた、ビット深度の小さいグレー PNG."""
    gray = rgb.convert("L")
    buf = BytesIO()
    if levels == 256:
        gray.save(buf, format="PNG")
        return buf.getvalue()
    step = 255 / (levels - 1)
    index = gray.point([round(v / step) for v in range(256)])
    paletted = Image.new("P", gray.size)
    paletted.putpalette([c for i in range(levels) for c in (round(i * step),) * 3])
    paletted.frombytes(index.tobytes())
    paletted.save(buf, format="PNG", bits=GRAY_LEVEL_BITS[levels])
    return buf.getvalue()


def _jpeg_bytes(rgb: Image.Image, quality: int) -> bytes:
    buf = BytesIO()
    rgb.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def _page_input(png_path: Path, jpeg_quality: int | None, gray_levels: int | None) -> PageInput:
    """1 ページぶんの埋め込みデータを作る。変換しないページは PNG のパスのまま返す."""
    with Image.open(png_path) as img:
        rgb = img.convert("RGB") if img.mode != "RGB" else img
        if gray_levels is not None and not _has_color(rgb):
            return _gray_png_bytes(rgb, gray_levels)
        if jpeg_quality is not None:
            return _jpeg_bytes(rgb, jpeg_quality)
    return str(png_path)


def _convert_pages(paths: Iterable[Path], convert: Callable[[Path], PageInput]) -> list[PageInput]:
    """ページを数本のスレッドで変換し、順序どおりに返す.

    投入は少しずつ進めるので、`paths` を tqdm で包んでおけば進捗がそのまま出る。"""
    results: list[PageInput] = []
    pending: deque[Future[PageInput]] = deque()
    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        for path in paths:
            pending.append(pool.submit(convert, path))
            if len(pending) >= _WORKERS * 2:
                results.append(pending.popleft().result())
        results.extend(future.result() for future in pending)
    return results


def _maybe_tqdm_pngs(png_paths: list[Path], *, enabled: bool) -> Iterable[Path]:
    """ページ数 >= 2 かつ enabled かつ stderr が tty のとき tqdm でラップ (issue #53)。

    1 ページのときは進捗バーが意味を持たないため bare iterable を返す。
    CI など非 tty の場合は disable=True で tqdm を no-op にする。"""
    if len(png_paths) < 2 or not enabled:
        return png_paths
    wrapped: Iterable[Path] = tqdm(
        png_paths,
        desc="ページ変換",
        unit="page",
        disable=not sys.stderr.isatty(),
    )
    return wrapped


def build_pdf(
    png_paths: list[Path],
    out_path: Path,
    *,
    jpeg_quality: int | None = None,
    gray_levels: int | None = None,
    progress: bool = False,
) -> None:
    if not png_paths:
        raise ValueError("png_paths must not be empty")
    if jpeg_quality is not None and not (1 <= jpeg_quality <= 100):
        raise ValueError(f"jpeg_quality must be in 1..100 (got {jpeg_quality})")
    if gray_levels is not None and gray_levels not in GRAY_LEVEL_BITS:
        raise ValueError(
            f"gray_levels must be one of {sorted(GRAY_LEVEL_BITS)} (got {gray_levels})"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    inputs: list[PageInput]
    if jpeg_quality is None and gray_levels is None:
        inputs = [str(p) for p in png_paths]
    else:
        inputs = _convert_pages(
            _maybe_tqdm_pngs(png_paths, enabled=progress),
            lambda p: _page_input(p, jpeg_quality, gray_levels),
        )

    # outputstream を渡すことで、PDF 全体を一度メモリに展開せずに直接ファイルへ
    # 書き出せる。1000+ ページのリフロー型書籍など長尺キャプチャに対応するため
    # ストリーム出力を採用。
    try:
        with open(out_path, "wb") as fp:
            img2pdf.convert(inputs, outputstream=fp)
    except OSError as e:
        # 中途半端に書かれた PDF は再生成のじゃまになるので削除
        out_path.unlink(missing_ok=True)
        if e.errno == errno.ENOSPC:
            png_dir = png_paths[0].parent
            raise PdfBuildError(
                f"ディスク容量不足で PDF を作成できませんでした。"
                f"PNG は {png_dir} に残っているので、容量を確保後に "
                f"`kindle-cap-pdf {png_dir}` で再生成可能です。"
            ) from e
        raise
