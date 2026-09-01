import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from Tools.DocumentConverter.converter import (
    ConversionError,
    _create_request,
    _plan_conversion,
    convert_document,
)


class ConversionRequestTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _source(self, name: str) -> Path:
        source = self.root / name
        source.write_bytes(b"placeholder")
        return source

    def test_default_output_uses_modern_extension(self):
        source = self._source("legacy.doc")
        request = _create_request(str(source), "word", None, False, 300)
        self.assertEqual(request.output_path, self.root / "legacy.docx")
        self.assertEqual(request.output_kind, "word")

    def test_same_extension_does_not_overwrite_input(self):
        source = self._source("notes.md")
        request = _create_request(str(source), "markdown", None, False, 300)
        self.assertEqual(request.output_path, self.root / "notes_converted.md")
        self.assertEqual(_plan_conversion(request), ["copy"])

    def test_existing_output_is_rejected(self):
        source = self._source("report.md")
        self._source("report.docx")
        with self.assertRaisesRegex(ConversionError, "输出文件已存在"):
            _create_request(str(source), "word", None, False, 300)

    def test_output_extension_must_match_format(self):
        source = self._source("report.md")
        with self.assertRaisesRegex(ConversionError, "要求扩展名为 .pdf"):
            _create_request(
                str(source),
                "pdf",
                str(self.root / "wrong.docx"),
                False,
                300,
            )


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _request(self, source_name: str, output_format: str):
        source = self.root / source_name
        source.write_bytes(b"placeholder")
        return _create_request(str(source), output_format, None, False, 300)

    def test_pdf_to_ppt_uses_docling_then_pandoc(self):
        self.assertEqual(
            _plan_conversion(self._request("paper.pdf", "ppt")),
            ["docling", "pandoc"],
        )

    def test_markdown_to_pdf_uses_pandoc_then_libreoffice(self):
        self.assertEqual(
            _plan_conversion(self._request("notes.md", "pdf")),
            ["pandoc", "libreoffice"],
        )

    def test_legacy_ppt_to_word_normalizes_first(self):
        self.assertEqual(
            _plan_conversion(self._request("slides.ppt", "word")),
            ["libreoffice-normalize", "pandoc"],
        )

    def test_modern_office_to_pdf_uses_libreoffice(self):
        self.assertEqual(
            _plan_conversion(self._request("report.docx", "pdf")),
            ["libreoffice"],
        )


class PublicApiTests(unittest.TestCase):
    def test_dependency_error_is_returned_as_json(self):
        with tempfile.TemporaryDirectory() as temp_name:
            source = Path(temp_name) / "notes.md"
            source.write_text("# Notes", encoding="utf-8")
            with patch(
                "Tools.DocumentConverter.converter._find_executable",
                side_effect=ConversionError("未找到 Pandoc"),
            ):
                result = json.loads(convert_document(str(source), "word"))
        self.assertFalse(result["success"])
        self.assertIn("Pandoc", result["error"])


if __name__ == "__main__":
    unittest.main()