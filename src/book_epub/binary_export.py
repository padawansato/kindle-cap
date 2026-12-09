"""Convert a Kindle KFX book using calibre's installed KFX Input plugin."""

import argparse
import os
import platform
import shutil
import sqlite3
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import pymupdf

from book_epub.epub_validation import validate_epub


def book_input(source: Path, stage: Path) -> Path:
    if source.is_dir():
        mains = list(source.rglob("*.azw8"))
        if len(mains) != 1:
            raise ValueError("1冊分のディレクトリに AZW8 が1件必要です")
        source = mains[0]
    if not source.is_file():
        raise ValueError("入力ファイルが見つかりません")
    manifest = source.parent / "BookManifest.kfx"
    if source.suffix.lower() != ".azw8" or not manifest.exists():
        return source
    wal = manifest.with_suffix(".kfx-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("マニフェストに未反映の更新があります")
    db = sqlite3.connect(manifest.as_uri() + "?immutable=1", uri=True)
    try:
        rows = db.execute(
            "SELECT ZTYPE, ZRELATIVEPATH FROM ZKFXBOOKPIECE WHERE ZTYPE LIKE 'KINDLE_MAIN_%' OR ZTYPE = 'DRM_VOUCHER'"
        ).fetchall()
    finally:
        db.close()
    pieces = []
    for kind, relative in rows:
        if not relative:
            raise ValueError(f"未取得のリソースがあります ({kind})")
        path = source.parent / Path(relative).name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"マニフェスト内のリソースが不足しています ({kind})")
        pieces.append(path)
    if source not in pieces:
        raise ValueError("マニフェストに入力の本体がありません")
    if len(pieces) == 1:
        return source
    archive = stage / "input.kfx-zip"
    with ZipFile(archive, "x") as bundle:
        for path in pieces:
            bundle.write(path, path.name)
    return archive


def run_worker(source: Path, stage: Path, fmt: str) -> None:
    exe = shutil.which("calibre-debug") or "/Applications/calibre.app/Contents/MacOS/calibre-debug"
    worker = Path(__file__).with_name("embedded_pdf.py")
    cmd = [exe, "-e", str(worker), "--", str(source), str(stage), fmt]
    env = {**os.environ, "TMPDIR": str(stage), "CALIBRE_TEMP_DIR": str(stage)}
    result = subprocess.run(cmd, cwd=stage, env=env, capture_output=True, text=True)
    if result.returncode and "neon" in result.stderr and platform.machine() == "arm64":
        result = subprocess.run(
            ["arch", "-x86_64", *cmd], cwd=stage, env=env, capture_output=True, text=True
        )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise ValueError(detail[-1] if detail else f"calibre-debug exited {result.returncode}")


def export(source: Path, output: Path) -> Path:
    auto = output.is_dir()
    fmt = "auto" if auto else output.suffix.lower().lstrip(".")
    if fmt not in {"auto", "pdf", "epub"}:
        raise ValueError("出力に既存ディレクトリまたは .pdf / .epub を指定してください")
    if not auto and output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output if auto else output.parent) as tmp:
        stage = Path(tmp).resolve()
        source = source.resolve()
        run_worker(book_input(source, stage), stage, fmt)
        results = list(stage.glob("result.*"))
        if len(results) != 1:
            raise ValueError("変換結果がありません")
        result = results[0]
        if result.suffix == ".pdf":
            with pymupdf.open(result) as doc:
                if (
                    doc.is_repaired
                    or doc.needs_pass
                    or len(doc) != int((stage / "pages").read_text())
                ):
                    raise ValueError("生成 PDF のページ構造を確認できません")
                for i in {0, len(doc) // 2, len(doc) - 1}:
                    doc[i].get_pixmap(matrix=pymupdf.Matrix(0.15, 0.15))
        else:
            validate_epub(result)
        target = output / (source.stem + result.suffix) if auto else output
        os.link(result, target)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="Kindle KFX を PDF または EPUB に直接変換")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, help="自動選択する場合は既存ディレクトリ")
    args = parser.parse_args()
    try:
        print(export(args.source, args.output))
    except (OSError, ValueError, KeyError, BadZipFile, sqlite3.Error, pymupdf.FileDataError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
