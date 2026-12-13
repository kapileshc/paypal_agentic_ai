"""Local document ingestion for the documentation RAG corpus."""
import base64
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile


UPLOADS = Path(".local/knowledge-uploads")
MAX_BYTES = 10 * 1024 * 1024
MAX_TEXT = 400_000
MAX_PAGES = 100


def saved_documents():
    for path in sorted(UPLOADS.glob("*.json")):
        yield json.loads(path.read_text(encoding="utf-8"))


def list_documents():
    return [{"id": doc["id"], "filename": doc["filename"], "passages": len(doc["records"])}
            for doc in saved_documents()]


def upload(payload):
    from paypal_agent.ai.knowledge import text_chunks

    filename = payload.get("filename")
    if (not isinstance(filename, str) or not 1 <= len(filename) <= 200
            or any(c in filename for c in "/\\:") or not filename.isprintable()):
        raise ValueError("Provide a valid document filename.")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".md", ".txt", ".pdf"}:
        raise ValueError("Choose a Markdown, text, or PDF file.")
    encoded = payload.get("content")
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_BYTES + 2) // 3):
        raise ValueError("Document uploads must be 10 MiB or smaller.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise ValueError("The document upload could not be decoded.") from exc
    if len(raw) > MAX_BYTES:
        raise ValueError("Document uploads must be 10 MiB or smaller.")

    if suffix == ".pdf":
        pages = pdf_text(raw)
        records = [record for number, page in enumerate(pages, 1)
                   for record in text_chunks(page, Path(filename).stem, f"{filename} page {number}",
                                             markdown=False)]
    else:
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Save the document as UTF-8 and upload it again.") from exc
        if len(content) > MAX_TEXT:
            raise ValueError("The document exceeds the 400,000-character text limit.")
        records = text_chunks(content, Path(filename).stem, filename, markdown=suffix == ".md")
    if not records:
        raise ValueError("No searchable text found. Scanned PDFs require OCR before upload.")

    UPLOADS.mkdir(parents=True, exist_ok=True)
    document_id = sha256(raw).hexdigest()
    destination = UPLOADS / f"{document_id}.json"
    if destination.exists():
        saved = json.loads(destination.read_text(encoding="utf-8"))
        return {"filename": saved["filename"], "passages": len(saved["records"]), "alreadySaved": True}
    temp = NamedTemporaryFile(dir=UPLOADS, encoding="utf-8", mode="w", suffix=".tmp", delete=False)
    temporary = Path(temp.name)
    try:
        with temp:
            json.dump({"id": document_id, "filename": filename, "records": records}, temp, ensure_ascii=False)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return {"filename": filename, "passages": len(records), "alreadySaved": False}


def pdf_text(raw):
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(BytesIO(raw))
        if reader.is_encrypted:
            raise ValueError("Upload an unlocked copy of the PDF.")
        if len(reader.pages) > MAX_PAGES:
            raise ValueError("PDF uploads are limited to 100 pages.")
        pages, size = [], 0
        for page in reader.pages:
            text = page.extract_text() or ""
            size += len(text)
            if size > MAX_TEXT:
                raise ValueError("The PDF exceeds the 400,000-character text limit.")
            pages.append(text)
        return pages
    except PyPdfError as exc:
        raise ValueError("This PDF could not be read. Upload a valid, unlocked PDF.") from exc
