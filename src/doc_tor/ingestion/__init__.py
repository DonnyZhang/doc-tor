"""Document ingestion pipeline: format conversion, parsing, and chunking."""

from doc_tor.ingestion.chunker import Chunker, HeadingAwareChunker
from doc_tor.ingestion.converter import (
    ConverterRegistry,
    CsvConverter,
    DocxConverter,
    FormatConverter,
    HtmlConverter,
    JsonConverter,
    MarkdownConverter,
    PdfConverter,
    PptxConverter,
    TextConverter,
    XlsxConverter,
)
from doc_tor.ingestion.markitdown_converter import MarkItDownConverter, supports_markitdown
from doc_tor.ingestion.parser import DocumentParser, compute_content_hash, parse_sections
from doc_tor.ingestion.url_loader import JinaReaderClient, UrlFetchError

__all__ = [
    "Chunker",
    "ConverterRegistry",
    "CsvConverter",
    "DocumentParser",
    "DocxConverter",
    "FormatConverter",
    "HeadingAwareChunker",
    "HtmlConverter",
    "JinaReaderClient",
    "JsonConverter",
    "MarkItDownConverter",
    "MarkdownConverter",
    "PdfConverter",
    "PptxConverter",
    "TextConverter",
    "UrlFetchError",
    "XlsxConverter",
    "compute_content_hash",
    "parse_sections",
    "supports_markitdown",
]
