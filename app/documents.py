"""Decode one document in a limited process. Stream output, never open URLs."""

import base64
import io
import json
import os
import re
import resource
import subprocess
import sys
import zipfile
from email import message_from_bytes, policy
from pathlib import Path

from defusedxml import ElementTree as ET

from .db import cfg, demo
from .ingest import metadata


def emit(loc, text="", context=False, raw=None, name="", mime="", meta=None):
    print(
        json.dumps(
            [
                loc,
                text,
                context,
                base64.b64encode(raw).decode() if raw is not None else None,
                name,
                mime,
                meta,
            ]
        ),
        flush=True,
    )


def blocks(text):
    kind = None
    last = None
    lines = []
    for n, line in enumerate(text.splitlines() or [""], 1):
        if re.match(
            r"^(-{2,}.*(Original Message|Исходное сообщение|Forwarded|Пересылаемое)|От: |From: |On .* wrote:)",
            line,
            re.I,
        ):
            kind = "пересылка"
        if line.rstrip() == "--":
            kind = "подпись"
        k = kind or ("цитата" if line.lstrip().startswith(">") else "текст")
        if lines and k != last:
            emit(
                f"{last} · строки {n - len(lines)}–{n - 1}",
                "\n".join(lines),
                last != "текст",
            )
            lines = []
        lines.append(line)
        last = k
    emit(f"{last} · строки {n - len(lines) + 1}–{n}", "\n".join(lines), last != "текст")


def office(data, ext):
    if data.startswith(b"\xd0\xcf"):
        raise PermissionError("encrypted")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(i.file_size for i in archive.infolist()) > 180_000_000:
            raise OverflowError()
        for name in archive.namelist():
            if "/media/" in name or "/embeddings/" in name:
                emit(
                    name,
                    raw=archive.read(name),
                    name=Path(name).name,
                    mime="application/octet-stream",
                )
        if ext == ".docx":
            for name in archive.namelist():
                if not re.match(
                    r"word/(document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml$",
                    name,
                ):
                    continue
                root = ET.fromstring(archive.read(name))

                def content(node):
                    return "".join(t.text or "" for t in node.findall(".//{*}t"))

                in_table = set()
                for no, table in enumerate(root.findall(".//{*}tbl"), 1):
                    header = ""
                    for i, row in enumerate(table.findall("./{*}tr"), 1):
                        cells = [content(cell) for cell in row.findall("./{*}tc")]
                        in_table.update(row.findall(".//{*}p"))
                        text = " | ".join(cells)
                        if text:
                            emit(
                                f"{name} · таблица {no} · строка {i} · ячейки 1–{len(cells)}",
                                header + text,
                            )
                        if i == 1:
                            header = text + "\n"
                for i, p in enumerate(root.findall(".//{*}p"), 1):
                    text = content(p)
                    if p not in in_table and text:
                        emit(f"{name} · абзац {i}", text)
            return
        import openpyxl
        from openpyxl.utils import get_column_letter

        book = openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, keep_links=False
        )
        for sheet in book:
            with archive.open(sheet._worksheet_path) as xml:
                merges = []
                for _, node in ET.iterparse(xml):
                    if node.tag.endswith("}mergeCell"):
                        merges.append(node.attrib["ref"])
                    node.clear()
            if merges:
                emit(sheet.title + " · объединения", " ".join(merges))
            sheet.reset_dimensions()
            header = ""
            buf = []
            count = 0
            for n, row in enumerate(sheet.iter_rows(values_only=True), 1):
                values = [
                    f"{get_column_letter(j)}{n}={v}"
                    for j, v in enumerate(row, 1)
                    if v is not None
                ]
                if not values:
                    continue
                line = " | ".join(values)
                if not header:
                    header = line
                    emit(sheet.title + f" · заголовок {n}", line)
                    continue
                if not buf:
                    first = n
                buf.append(line)
                count += len(line)
                if len(buf) >= 64 or count >= 4000:
                    emit(
                        f"{sheet.title} · строки {first}–{n}",
                        header + "\n" + "\n".join(buf),
                    )
                    buf = []
                    count = 0
            if buf:
                emit(
                    f"{sheet.title} · строки {first}–{n}",
                    header + "\n" + "\n".join(buf),
                )
        book.close()


def parse(p, data):
    name, mime, meta = p["name"], p["mime"], p["meta"]
    ext = Path(name).suffix.lower()
    if len(data) > 80_000_000:
        raise OverflowError
    if not data:
        if mime.startswith("text/") and meta["subject"]:
            emit("Тема", meta["subject"])
            return
        raise ValueError()
    if (
        data[:2] == b"MZ"
        or ext in (".js", ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".scr")
        or b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE" in data
    ):
        raise RuntimeError("quarantine")
    if not demo and cfg.get("scanner") == "clamd" and meta["attachment"]:
        from .scanner import command

        try:
            command(cfg["clamd_port"], data)
        except (RuntimeError, OSError) as exc:
            raise RuntimeError("quarantine") from exc
    elif not demo and cfg.get("scanner") and meta["attachment"]:
        scan = subprocess.run(
            [cfg["scanner"], "-"], input=data, capture_output=True, timeout=60
        )
        if scan.returncode:
            raise RuntimeError("quarantine")
    elif not demo and meta["attachment"]:
        raise RuntimeError("scanner required")
    if ext == ".eml" or mime == "message/rfc822":
        m = message_from_bytes(data, policy=policy.default)
        nested = metadata(m, False)
        emit("Заголовок", nested["subject"], True, meta=nested)

        def walk(m, path):
            if m.get_content_maintype() == "multipart" and m.is_multipart():
                for i, v in enumerate(m.iter_parts()):
                    walk(v, path + "." + str(i))
            else:
                raw = m.get_payload(decode=True)
                if raw is None:
                    raw = m.get_payload(0).as_bytes()
                emit(
                    path,
                    raw=raw,
                    name=m.get_filename() or "Текст письма",
                    mime=m.get_content_type(),
                    meta=dict(
                        nested,
                        charset=m.get_content_charset(),
                        attachment=bool(m.get_filename()),
                    ),
                )

        walk(m, "EML")
    elif ext == ".msg":
        import extract_msg

        with extract_msg.openMsg(io.BytesIO(data)) as m:
            nested = metadata(m.header, False)
            emit("MSG", m.body or str(m.htmlBody or ""), True, meta=nested)
            for i, a in enumerate(m.attachments):
                raw = a.data
                emit(
                    f"MSG {i}",
                    raw=raw if isinstance(raw, bytes) else raw.exportBytes(),
                    name=a.longFilename or a.shortFilename or "письмо.msg",
                    mime="application/octet-stream",
                    meta=nested,
                )
    elif ext in (".docx", ".xlsx", ".xlsm"):
        office(data, ext)
    elif ext == ".pdf" or mime == "application/pdf":
        import pymupdf as fitz

        with fitz.open(stream=data, filetype="pdf") as pdf:
            if pdf.needs_pass:
                raise PermissionError
            for page in pdf:
                loc = f"стр. {page.number + 1}"
                text = page.get_text(sort=True)
                if text.strip():
                    emit(loc + " · текст " + str(page.rect), text)
                if page.get_image_info() or not text.strip() or page.get_drawings():
                    scale = min(3, 3500 / max(page.rect.width, page.rect.height))
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
                    emit(
                        loc + " · " + str(page.rect),
                        raw=pix.tobytes("png"),
                        name=loc + ".png",
                        mime="image/png",
                    )
                    del pix
    elif mime.startswith("image/") or ext in (
        ".png",
        ".jpg",
        ".jpeg",
        ".tiff",
        ".tif",
        ".bmp",
        ".gif",
        ".webp",
    ):
        from PIL import Image, ImageOps, ImageSequence

        Image.MAX_IMAGE_PIXELS = 22000000
        with Image.open(io.BytesIO(data)) as im:
            for n, frame in enumerate(ImageSequence.Iterator(im)):
                pic = ImageOps.exif_transpose(frame).convert("RGB")
                loc = f"кадр {n + 1} · (0,0)–{pic.size}"
                pic.thumbnail((3200, 3200))
                best = -1
                text = ""
                angle = 0
                for a in [0, 90, 270, 180]:
                    buf = io.BytesIO()
                    pic.rotate(a, expand=True).save(buf, "PNG")
                    out = subprocess.run(
                        [
                            "tesseract",
                            "stdin",
                            "stdout",
                            "-l",
                            cfg.get("ocr", "rus+eng"),
                            "--psm",
                            "6",
                            "tsv",
                        ],
                        input=buf.getvalue(),
                        capture_output=True,
                        check=True,
                        timeout=30,
                    )
                    if not out.stdout.startswith(b"level"):
                        raise subprocess.CalledProcessError(1, "ocr")
                    words = [
                        r.split("\t", 11)
                        for r in out.stdout.decode().splitlines()[1:]
                        if len(r.split("\t")) == 12 and r.split("\t")[-1].strip()
                    ]
                    score = sum(float(r[10]) * len(r[11]) for r in words) / max(
                        1, sum(len(r[11]) for r in words)
                    )
                    if score > best:
                        best = score
                        text = " ".join(r[11] for r in words)
                        angle = a
                    if score > 92:
                        break
                emit(f"{loc} · OCR {best:.0f}% · {angle}°", text)
    elif ext in (".txt", ".html", ".htm", ".csv") or mime in (
        "text/plain",
        "text/html",
        "text/csv",
    ):
        try:
            text = data.decode(meta.get("charset") or "utf-8-sig")
        except (LookupError, UnicodeDecodeError):
            text = data.decode("cp1251", errors="replace")
        if mime == "text/html" or ext in (".html", ".htm"):
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(text, "html.parser")
            for tag in soup(["script", "style", "iframe", "object"]):
                tag.decompose()
            for i, tag in enumerate(soup.find_all("img")):
                src = tag.get("src", "")
                if src.startswith("data:image/") and ";base64," in src:
                    emit(
                        f"HTML {i}",
                        raw=base64.b64decode(src.split(",", 1)[1]),
                        name=f"inline-{i}",
                        mime=src[5:].split(";")[0],
                    )
                elif src:
                    emit(
                        f"HTML {i}",
                        tag.get("alt", "") + " [внешний ресурс не загружен или CID]",
                        True,
                    )
            for tag in soup.find_all("blockquote"):
                emit("HTML · цитата", tag.get_text("\n"), True)
                tag.decompose()
            text = soup.get_text("\n")
        blocks(text)
    else:
        raise NotImplementedError


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_AS, (780 * 1024**2, 780 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (90, 95))
    os.environ["OMP_THREAD_LIMIT"] = "1"
    try:
        parse(json.loads(sys.stdin.buffer.readline()), sys.stdin.buffer.read())
    except Exception as e:
        print(
            json.dumps(
                {
                    "error": {
                        "PermissionError": "Защищён паролем",
                        "OverflowError": "Лимит размера",
                        "NotImplementedError": "Формат не поддерживается",
                        "RuntimeError": "Карантин или антивирус недоступен",
                        "CalledProcessError": "Ошибка OCR",
                        "TimeoutExpired": "Тайм-аут OCR",
                    }.get(type(e).__name__, "Ошибка чтения · " + type(e).__name__)
                }
            )
        )
