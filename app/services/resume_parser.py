
import io
import logging
from pathlib import Path

import fitz
from docx import Document
from docx.opc.exceptions import PackageNotFoundError

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {".pdf", ".docx"}


def extract_text(file_bytes: bytes, filename: str) -> str:
    """
    Extract readable text from a PDF or DOCX resume.

    Args:
        file_bytes: Raw bytes read from the uploaded file.
        filename: Original filename, used to identify the file type.

    Returns:
        Extracted, whitespace-trimmed text.

    Raises:
        ValueError: If the format is unsupported, the file is invalid,
                    or no readable text is found.
    """
    if not file_bytes:
        raise ValueError("The uploaded file is empty.")

    extension = Path(filename or "").suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Only PDF and DOCX files are supported.")

    try:
        if extension == ".pdf":
            text = _extract_pdf_text(file_bytes)
        else:
            text = _extract_docx_text(file_bytes)

    except ValueError:
        raise
    except Exception as exc:
        logger.warning(
            "Unable to extract text from uploaded %s file.",
            extension,
            exc_info=True,
        )
        raise ValueError(
            "The file could not be read. Please upload a valid, "
            "unprotected PDF or DOCX document."
        ) from exc

    text = text.strip()

    if not text:
        raise ValueError(
            "No readable text was found. If this is a scanned PDF, "
            "OCR may be required."
        )

    return text


def _extract_pdf_text(file_bytes: bytes) -> str:
    """Extract selectable text from each page of a PDF."""
    with fitz.open(stream=file_bytes, filetype="pdf") as pdf:
        if pdf.is_encrypted:
            raise ValueError(
                "This PDF is password-protected. Please upload "
                "an unlocked PDF."
            )

        return "\n".join(
            page.get_text("text")
            for page in pdf
        )


def _extract_docx_text(file_bytes: bytes) -> str:
    """Extract text from DOCX paragraphs and tables."""
    try:
        document = Document(io.BytesIO(file_bytes))
    except (PackageNotFoundError, Exception) as exc:
        raise ValueError(
            "This DOCX file is invalid or corrupted. "
            "Please upload a valid Word document."
        ) from exc

    parts = []

    # Extract regular paragraphs.
    for paragraph in document.paragraphs:
        if paragraph.text.strip():
            parts.append(paragraph.text)

    # Resume content is often stored in tables.
    for table in document.tables:
        for row in table.rows:
            cells = [
                cell.text.strip()
                for cell in row.cells
                if cell.text.strip()
            ]
            if cells:
                parts.append(" | ".join(cells))

    return "\n".join(parts)
