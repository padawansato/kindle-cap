import sqlite3
from pathlib import Path
from zipfile import ZipFile

import pytest

from book_epub import binary_export
from book_epub.epub_validation import validate_epub


def write_epub(path: Path, image: bool = True) -> None:
    with ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml", '<container><rootfile full-path="book.opf"/></container>'
        )
        z.writestr(
            "book.opf",
            '<package><manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>',
        )
        z.writestr("c.xhtml", '<html><img src="pic.png"/></html>')
        if image:
            z.writestr("pic.png", b"image")


def test_broken_chapter_image(tmp_path: Path) -> None:
    path = tmp_path / "test.epub"
    write_epub(path, False)
    with pytest.raises(ValueError, match=r"pic\.png"):
        validate_epub(path)


def test_existing_target_and_validation_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "input.kfx"
    source.touch()
    out = tmp_path / "output.epub"

    def broken(src: Path, stage: Path, fmt: str) -> None:
        write_epub(stage / "result.epub", False)

    monkeypatch.setattr(binary_export, "run_worker", broken)
    with pytest.raises(ValueError):
        binary_export.export(source, out)
    assert list(tmp_path.iterdir()) == [source]
    out.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        binary_export.export(source, out)
    assert out.read_bytes() == b"existing"


def test_manifest_missing_resource(tmp_path: Path) -> None:
    source = tmp_path / "book.azw8"
    source.touch()
    with sqlite3.connect(tmp_path / "BookManifest.kfx") as db:
        db.execute("CREATE TABLE ZKFXBOOKPIECE (ZTYPE, ZRELATIVEPATH)")
        db.executemany(
            "INSERT INTO ZKFXBOOKPIECE VALUES (?,?)",
            [
                ("KINDLE_MAIN_BASE", "book.azw8"),
                ("KINDLE_MAIN_ATTACHABLE", "img.res"),
            ],
        )
    with pytest.raises(ValueError, match="不足"):
        binary_export.book_input(tmp_path, tmp_path)
