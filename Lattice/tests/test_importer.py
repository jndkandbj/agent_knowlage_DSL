"""Offline importer tests. Build all test files in memory."""

import io
import importlib.util
import unittest
import zipfile
from unittest.mock import patch

import importer
from importer import extract


def office(parts):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, value in parts.items():
            zf.writestr(name, value)
    return data.getvalue()


class ImporterTests(unittest.TestCase):
    def test_text_and_html(self):
        for ext, encoding in [("md", "utf-8-sig"), ("TXT", "utf-16"), ("csv", "gb18030"),
                              ("json", "utf-8"), ("yml", "utf-8")]:
            original = "星桥,检索服务\r\n校准值,39.5"
            self.assertEqual(extract("项目." + ext, original.encode(encoding)), original)
        self.assertEqual(extract("abc.html", b"<head><title>abc</title></head>"
                                 b"<p>A &amp; B</p><script>ignored</script>").strip(), "A & B")
        for name, data in [("empty.md", b""), ("binary.txt", b"\0data"), ("bad.jpg", b"a"),
                           ("bad.docx", b"no file"), ("bad.pdf", b"test"), ("bad.txt", b"\xff")]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                extract(name, data)

    def test_word_hierarchy_paragraphs_and_table(self):
        content = """<w:document xmlns:w="word"><w:body>
            <w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>检索服务</w:t></w:r></w:p>
            <w:p><w:r><w:t>测试</w:t><w:tab/><w:t>文字</w:t><w:br/><w:t>换行</w:t></w:r></w:p>
            <w:tbl><w:tr><w:tc><w:p><w:r><w:t>数据</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        </w:body></w:document>"""
        data = office({"word/document.xml": content, "word/external.xml": b"<bad"})
        self.assertEqual(extract("项目.docx", data), "## 检索服务\n测试\t文字\n换行\n数据\n")

    def test_slides_follow_presentation_order(self):
        def slide(value):
            return f'<a:sld xmlns:a="slides"><a:p><a:r><a:t>{value}</a:t></a:r></a:p></a:sld>'
        data = office({
            "ppt/presentation.xml": '<root xmlns:r="rels"><sldId id="12" r:id="s2"/>'
                                    '<sldId id="11" r:id="s1"/></root>',
            "ppt/_rels/presentation.xml.rels": '<Relationships>'
                '<Relationship Id="s1" Target="slides/slide1.xml"/>'
                '<Relationship Id="s2" Target="slides/slide2.xml"/></Relationships>',
            "ppt/slides/slide1.xml": slide("总结"),
            "ppt/slides/slide2.xml": slide("开场"),
            "ppt/slides/slide10.xml": slide("不在演示列表")})
        self.assertEqual(extract("项目.pptx", data), "# 第 1 页\n开场\n# 第 2 页\n总结\n")

    def test_excel_shared_strings_gaps_and_formula(self):
        data = office({
            "xl/workbook.xml": '<root xmlns:r="rels"><sheet name="规格" r:id="r1"/></root>',
            "xl/_rels/workbook.xml.rels": '<Relationships><Relationship Id="r1" '
                'Target="/xl/worksheets/sheet1.xml"/></Relationships>',
            "xl/sharedStrings.xml": '<sst><si><r><t>物</t></r><r><t>料</t></r></si></sst>',
            "xl/worksheets/sheet1.xml": """<worksheet><sheetData>
                <row><c r="A1" t="s"><v>0</v></c><c r="C1" t="inlineStr"><is><t>合格</t></is></c></row>
                <row><c r="B2"><v>1</v></c><c r="C2" t="b"><v>1</v></c></row>
                <row><c r="A3"><f>SUM(B2)</f><v>1</v></c><c r="B3"><f>SUM(B2)</f></c></row>
                </sheetData></worksheet>"""})
        self.assertEqual(extract("项目.xlsx", data), "# 规格\n物料\t\t合格\n\t1\tTRUE\n1\t=SUM(B2)\n")

    def test_size_and_invalid_xml_limits(self):
        word = office({"word/document.xml": "<root><p><t>正文</t></p></root>"})
        for option in ("MAX_BYTES", "MAX_INFLATED", "MAX_CHARS", "MAX_XML"):
            with self.subTest(option=option), patch.object(importer, option, 1):
                with self.assertRaises(ValueError):
                    extract("文件.docx", word)
        for invalid in ("<", "<!DOCTYPE doc><root/>", "<node>" * 105 + "</node>" * 105):
            with self.assertRaises(ValueError):
                extract("文件.docx", office({"word/document.xml": invalid}))

    @unittest.skipUnless(importlib.util.find_spec("pypdf"), "pypdf is optional")
    def test_pdf_text_encrypted_and_image_only(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        def make_pdf(words=None, locked=False):
            writer = PdfWriter()
            page = writer.add_blank_page(width=200, height=100)
            if words:
                font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                         NameObject("/Subtype"): NameObject("/Type1"),
                                         NameObject("/BaseFont"): NameObject("/Helvetica")})
                page[NameObject("/Resources")] = DictionaryObject({
                    NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
                stream = DecodedStreamObject()
                stream.set_data(b"BT /F1 12 Tf 10 60 Td (" + words + b") Tj ET")
                page[NameObject("/Contents")] = stream
            if locked:
                writer.encrypt("temporary-test-value")
            target = io.BytesIO()
            writer.write(target)
            return target.getvalue()
        self.assertEqual(extract("英文.pdf", make_pdf(b"Lattice 3.1")), "# 第 1 页\nLattice 3.1\n")
        with self.assertRaisesRegex(ValueError, "OCR"):
            extract("扫描.pdf", make_pdf())
        with self.assertRaisesRegex(ValueError, "加密"):
            extract("加密.pdf", make_pdf(locked=True))


if __name__ == "__main__":
    unittest.main()
