"""KFX Input worker, executed in calibre-debug's Python runtime."""

import logging
import sys
from pathlib import Path
from zipfile import ZipFile

from calibre.customize.ui import run_plugins_on_import  # type: ignore[import-not-found]
from calibre_plugins.kfx_input.kfxlib import YJ_Book, set_logger  # type: ignore[import-not-found]
from calibre_plugins.kfx_input.kfxlib.yj_to_image_book import (  # type: ignore[import-not-found]
    KFX_IMAGE_BOOK,
    combine_images_into_pdf,
)


class ConversionErrors(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        raise ValueError(record.getMessage())


def convert(source: Path, stage: Path, requested: str) -> None:
    logger = logging.getLogger("binary-export")
    logger.addHandler(ConversionErrors(logging.ERROR))
    set_logger(logger)
    if source.suffix == ".kfx-zip":
        with ZipFile(source) as archive:
            protected = any(name.endswith(".voucher") for name in archive.namelist())
        if protected:
            source = Path(run_plugins_on_import(str(source)))
    book = YJ_Book(str(source))
    book.decode_book()
    fmt = requested
    if fmt == "auto":
        fmt = "pdf" if book.has_pdf_resource and book.is_image_based_fixed_layout else "epub"
    if fmt == "pdf":
        if not book.is_image_based_fixed_layout:
            raise ValueError("リフロー型書籍は EPUB で出力してください")
        images = KFX_IMAGE_BOOK(book).get_ordered_images()
        expected = book.get_page_count()
        if not images or (expected and len(images) != expected):
            raise ValueError("ページ数と参照されたリソース数が一致しません")
        # Keep the original PDF bytes when every page is referenced in order.
        data = combine_images_into_pdf(images)
        (stage / "pages").write_text(str(len(images)))
    else:
        data = book.convert_to_epub()
    if not data:
        raise ValueError("変換結果が空です")
    (stage / f"result.{fmt}").write_bytes(data)


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
