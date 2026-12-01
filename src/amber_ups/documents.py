import hashlib
from pathlib import Path

from pypdf import PdfReader

from .schemas import Document, Page


def load_pdf(path: Path) -> Document:
    data = path.read_bytes()
    reader = PdfReader(path)
    pages = [Page(page=i, text=p.extract_text() or "") for i, p in enumerate(reader.pages, 1)]
    return Document(document_id=hashlib.sha256(data).hexdigest(), filename=path.name, pages=pages)
