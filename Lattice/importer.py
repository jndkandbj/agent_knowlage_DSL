"""Offline upload-to-text conversion. No Office process, macros or network access."""

from __future__ import annotations

import codecs
import io
import posixpath
import re
import zipfile
from html.parser import HTMLParser
from pathlib import PurePath
from xml.etree import ElementTree as ET


MAX_BYTES = 16 * 1024 * 1024
MAX_CHARS = 1_000_000
MAX_INFLATED = 64 * 1024 * 1024
MAX_XML = 16 * 1024 * 1024
MAX_PARTS = 4096
MAX_PDF_PAGES = 500
TEXT_EXTENSIONS = frozenset("""
    .txt .text .md .markdown .mdx .csv .tsv .json .jsonl .ndjson .log .yaml .yml .xml
    .html .htm .rst .py .js .ts .css .sql .ini .toml .go .rs .java .c .h .cpp .vue
""".split())
SUPPORTED = TEXT_EXTENSIONS | {".docx", ".pptx", ".xlsx", ".pdf"}


class _Output:
    def __init__(self):
        self.parts = []
        self.size = 0

    def append(self, value):
        self.size += len(value)
        if self.size > MAX_CHARS:
            raise ValueError(f"提取文字超过 {MAX_CHARS} 字符，请拆分后导入")
        if value:
            self.parts.append(value)

    def text(self):
        value = "".join(self.parts)
        if not value.strip():
            raise ValueError("没有找到可导入的文字")
        if "\0" in value or re.search(r"[\x01-\x08\x0e-\x1f]", value):
            raise ValueError("发现二进制或无效控制字符，请导入纯文本")
        return value


def _decode(data, xml=False):
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        if xml:
            raise ValueError("Office XML 字符编码无效") from None
        try:
            return data.decode("gb18030")
        except UnicodeDecodeError:
            raise ValueError("文字编码无法识别，请保存为 UTF-8 或 GB18030") from None


class _HTML(HTMLParser):
    hidden = {"script", "style", "template", "head", "noscript"}
    breaks = {"address", "article", "br", "div", "li", "p", "section", "tr",
              "pre", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self, out):
        super().__init__(convert_charrefs=True)
        self.out = out
        self.hide = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.hide += 1
        if not self.hide:
            if tag in self.breaks:
                self.out.append("\n")
            elif tag in {"td", "th"}:
                self.out.append("\t")

    def handle_endtag(self, tag):
        if tag in self.hidden:
            self.hide = max(0, self.hide - 1)
        if not self.hide and tag in self.breaks:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.hide:
            self.out.append(data)


def _tag(name):
    return name.rsplit("}", 1)[-1]


def _attr(element, name):
    return next((v for k, v in element.attrib.items() if _tag(k) == name), "")


class _Office:
    """Parse only expected ZIP parts, in memory, with size and complexity bounds."""

    def __init__(self, archive):
        self.archive = archive
        files = archive.infolist()
        self.names = {part.filename for part in files}
        if len(files) > MAX_PARTS or len(files) != len(self.names):
            raise ValueError("Office 文件内条目过多或存在同名条目")
        if sum(part.file_size for part in files) > MAX_INFLATED:
            raise ValueError("Office 文件解压后超过 64 MiB，请拆分后导入")
        for part in files:
            if (part.flag_bits & 1 or part.compress_type not in
                    (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)):
                raise ValueError("请先解除 Office 文件加密并使用标准 ZIP 压缩")
        self.remaining = MAX_INFLATED

    def xml(self, path):
        if path not in self.names:
            raise ValueError("Office 文件结构不完整")
        if self.archive.getinfo(path).file_size > min(MAX_XML, self.remaining):
            raise ValueError("Office XML 数据过大，请拆分后导入")
        with self.archive.open(path) as part:
            raw = part.read(min(MAX_XML, self.remaining) + 1)
        self.remaining -= len(raw)
        if len(raw) > MAX_XML or self.remaining < 0:
            raise ValueError("Office 文件解压数据超出限制")
        xml = _decode(raw, xml=True)
        if "<!DOCTYPE" in xml or "<!ENTITY" in xml or "\0" in xml:
            raise ValueError("Office XML 不能包含 DTD 或实体声明")
        parser = ET.XMLPullParser(events=("start", "end"))
        depth = count = 0
        root = None
        for pos in range(0, len(xml), 32768):
            parser.feed(xml[pos:pos + 32768])
            for event, element in parser.read_events():
                if event == "start":
                    if root is None:
                        root = element
                    depth += 1
                    count += 1
                    if depth > 100 or count > 400_000:
                        raise ValueError("Office XML 结构过于复杂，请拆分后导入")
                else:
                    depth -= 1
        parser.close()
        return root

    def ordered(self, main, element, pattern):
        """Resolve internal page order without opening external relationships."""
        folder, filename = posixpath.split(main)
        rels = f"{folder}/_rels/{filename}.rels"
        if main in self.names and rels in self.names:
            targets = {}
            for rel in self.xml(rels):
                if rel.get("TargetMode") == "External":
                    continue
                location = posixpath.normpath(posixpath.join("/" + folder, rel.get("Target", "")))
                if re.fullmatch(pattern, location.lstrip("/")):
                    targets[rel.get("Id")] = location.lstrip("/")
            seen = set()
            for item in self.xml(main).iter():
                if _tag(item.tag) != element:
                    continue
                rid = next((v for k, v in item.attrib.items() if k.endswith("}id")), "")
                path = targets.get(rid)
                if path and path not in seen:
                    seen.add(path)
                    yield item.get("name", ""), path
            if seen:
                return
        # Producers sometimes omit the presentation list or its relationships.
        numbered = [(int(m[1]), n) for n in self.names if (m := re.fullmatch(pattern, n))]
        for _, name in sorted(numbered):
            yield "", name

    def docx(self, out):
        for p in self.xml("word/document.xml").iter():
            if _tag(p.tag) != "p":
                continue
            heading = ""
            parts = []
            for item in p.iter():
                tag = _tag(item.tag)
                if tag == "pStyle":
                    style = re.fullmatch(r"(?:heading|标题)\s*([1-6])", _attr(item, "val"), re.I)
                    if style:
                        heading = "#" * int(style[1]) + " "
                if tag == "t":
                    parts.append(item.text or "")
                elif tag == "tab":
                    parts.append("\t")
                elif tag in ("br", "cr"):
                    parts.append("\n")
            if parts:
                out.append(heading + "".join(parts) + "\n")

    def pptx(self, out):
        slides = self.ordered("ppt/presentation.xml", "sldId", r"ppt/slides/slide(\d+)\.xml")
        for index, (_, path) in enumerate(slides, start=1):
            title = f"# 第 {index} 页\n"
            for p in self.xml(path).iter():
                if _tag(p.tag) != "p":
                    continue
                text = "".join((item.text or "") if _tag(item.tag) == "t" else "\n"
                               for item in p.iter() if _tag(item.tag) in {"t", "br"})
                if text.strip():
                    out.append(title + text + "\n")
                    title = ""

    def xlsx(self, out):
        shared = []
        if "xl/sharedStrings.xml" in self.names:
            shared = [_rich_text(item) for item in self.xml("xl/sharedStrings.xml")
                      if _tag(item.tag) == "si"]
        sheets = self.ordered("xl/workbook.xml", "sheet", r"xl/worksheets/sheet(\d+)\.xml")
        for index, (name, path) in enumerate(sheets, start=1):
            title = "# " + (name or f"工作表 {index}") + "\n"
            for row in self.xml(path).iter():
                if _tag(row.tag) != "row":
                    continue
                column = 0
                for cell in row:
                    if _tag(cell.tag) != "c":
                        continue
                    address = re.fullmatch(r"([A-Z]{1,3})\d+", cell.get("r", "").upper())
                    current = column + 1
                    if address:
                        current = 0
                        for char in address[1]:
                            current = current * 26 + ord(char) - 64
                    value = _cell_text(cell, shared)
                    if value:
                        out.append(title)
                        title = ""
                        out.append("\t" * max(0, current - column - (1 if not column else 0)))
                        out.append(value)
                        column = current
                if column:
                    out.append("\n")


def _rich_text(node):
    return "".join(t.text or "" for t in node.iter() if _tag(t.tag) == "t")


def _cell_text(cell, shared):
    kind = cell.get("t", "")
    if kind == "inlineStr":
        return _rich_text(cell)
    fields = {_tag(part.tag): part.text for part in cell}
    value = fields.get("v") or ""
    if not value and fields.get("f"):
        return "=" + fields["f"]  # Preserve as plain text. Never evaluate formulas.
    if kind == "s" and value:
        if not value.isdigit() or not 0 <= int(value) < len(shared):
            raise ValueError("Excel 共享字符串引用无效")
        return shared[int(value)]
    if kind == "b" and value:
        return "TRUE" if value == "1" else "FALSE"
    return value


def _pdf(data, out):
    if b"%PDF-" not in data[:1024]:
        raise ValueError("文件缺少 PDF 标识")
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("读取 PDF 需要安装 pypdf，请使用配套的 Python 环境或转换为文字") from exc
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ValueError("PDF 文件已加密，请先解除加密")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ValueError(f"PDF 超过 {MAX_PDF_PAGES} 页，请拆分后导入")
        for index, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                out.append(f"# 第 {index} 页\n{text}\n")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("PDF 无法解析，请检查文件或导出为文字版") from exc
    if not out.size:
        raise ValueError("PDF 未提取到文字，扫描件需先做 OCR 文字识别")


def extract(filename: str, data: bytes) -> str:
    """Convert one upload into plain Unicode text. Never resolve a caller's file path."""
    if not isinstance(filename, str) or not isinstance(data, bytes):
        raise ValueError("请提供文件名及文件字节")
    suffix = PurePath(filename.strip()).suffix.lower()
    if suffix not in SUPPORTED:
        raise ValueError("暂不支持此文件格式，请导入文本、PDF、DOCX、PPTX 或 XLSX")
    if not data:
        raise ValueError("无法导入空文件")
    if len(data) > MAX_BYTES:
        raise ValueError("文件超过 16 MiB，请拆分后导入")
    out = _Output()
    try:
        if suffix in TEXT_EXTENSIONS:
            text = _decode(data)
            if suffix in {".html", ".htm"}:
                parser = _HTML(out)
                parser.feed(text)
                parser.close()
            else:
                out.append(text)
        elif suffix == ".pdf":
            _pdf(data, out)
        else:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                office = _Office(archive)
                getattr(office, suffix[1:])(out)
    except (ValueError, UnicodeError):
        raise
    except Exception as exc:
        raise ValueError("文件内容无效或与扩展名不符，请检查原文件") from exc
    return out.text()
