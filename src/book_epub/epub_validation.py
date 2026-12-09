"""Check the package, reading order and local document references before publication."""

import posixpath
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def validate_epub(path: Path) -> None:
    with ZipFile(path) as archive:
        names = set(archive.namelist())
        if archive.testzip() or archive.read("mimetype") != b"application/epub+zip":
            raise ValueError("EPUB アーカイブが破損しています")

        def resolve(base: str, url: str) -> str:
            parts = urlsplit(url)
            if parts.scheme or parts.netloc:
                return ""
            ref = unquote(parts.path)
            target = (
                posixpath.normpath(posixpath.join(posixpath.dirname(base), ref)) if ref else base
            )
            if target not in names:
                raise ValueError(f"EPUB 内の参照先がありません ({target})")
            return target

        def xml(name: str) -> ET.Element:
            try:
                return ET.fromstring(archive.read(name))
            except ET.ParseError as exc:
                raise ValueError(f"EPUB の XML が不正です ({name})") from exc

        root = xml("META-INF/container.xml").find(".//{*}rootfile")
        if root is None:
            raise ValueError("EPUB のパッケージがありません")
        package = root.attrib["full-path"]
        opf = xml(package)
        items = {}
        for item in opf.findall("./{*}manifest/{*}item"):
            target = resolve(package, item.attrib["href"])
            items[item.attrib["id"]] = target
            if target and item.get("media-type") in {
                "application/xhtml+xml",
                "application/x-dtbncx+xml",
                "image/svg+xml",
            }:
                for element in xml(target).iter():
                    for attr in ("src", "href", "{http://www.w3.org/1999/xlink}href"):
                        if url := element.get(attr):
                            resolve(target, url)
        spine = opf.findall("./{*}spine/{*}itemref")
        if not spine or any(not items.get(ref.get("idref", "")) for ref in spine):
            raise ValueError("EPUB の本文の読み順を確認できません")
