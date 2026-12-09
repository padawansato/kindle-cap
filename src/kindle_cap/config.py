"""Configuration data classes for kindle_cap."""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class Direction(StrEnum):
    RTL = "rtl"
    LTR = "ltr"


# PDF に埋め込むグレー画像の階調数 → PNG のビット深度。PNG のパレットが持てるのはこの 4 通り
GRAY_LEVEL_BITS = {2: 1, 4: 2, 16: 4, 256: 8}


@dataclass(frozen=True)
class Geometry:
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class CaptureConfig:
    name: str
    pages: int
    direction: Direction | None
    wait: float
    out: Path
    keep_png: bool
    pdf_jpeg_quality: int | None = None
    # 色のないページを PDF に埋め込むときのグレーの階調数 (GRAY_LEVEL_BITS のキー)。None なら使わない
    pdf_gray_levels: int | None = None
    progress: bool = False
    # issue #69: 撮影矩形の上端から削る量 (論理ポイント)。タイトルバー / 信号機ボタン除外用
    crop_top: int = 0
    # issue #84: True なら Kindle を前面に出さず、窓 ID 指定キャプチャ + pid 宛てキーで撮る
    background: bool = True

    def __post_init__(self) -> None:
        if self.pages <= 0:
            raise ValueError("pages must be positive")
        if self.wait < 0:
            raise ValueError("wait must be non-negative")
        if not self.name:
            raise ValueError("name must be non-empty")
        if "/" in self.name:
            raise ValueError("name must not contain '/'")
        if "\x00" in self.name:
            raise ValueError("name must not contain null bytes")
        if self.name in (".", ".."):
            raise ValueError("name must not be '.' or '..'")
        if self.pdf_jpeg_quality is not None and not (1 <= self.pdf_jpeg_quality <= 100):
            raise ValueError(f"pdf_jpeg_quality must be in 1..100 (got {self.pdf_jpeg_quality})")
        if self.pdf_gray_levels is not None and self.pdf_gray_levels not in GRAY_LEVEL_BITS:
            raise ValueError(
                f"pdf_gray_levels must be one of {sorted(GRAY_LEVEL_BITS)} (got {self.pdf_gray_levels})"
            )
        if self.crop_top < 0:
            raise ValueError(f"crop_top must be >= 0 (got {self.crop_top})")
