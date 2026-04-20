import io
import logging
from dataclasses import dataclass

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

logger = logging.getLogger(__name__)


class PdfMergeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class MergeResult:
    data: bytes
    total_pages: int


def merge_pdfs(files: list[tuple[str, bytes]]) -> MergeResult:
    """
    Merge PDFs in the given order.

    Args:
        files: list of (filename, raw_bytes) in desired merge order.

    Returns:
        MergeResult with the merged PDF bytes and total page count.

    Raises:
        PdfMergeError if any file is corrupt or unreadable.
    """
    writer = PdfWriter()
    total_pages = 0

    for filename, data in files:
        try:
            reader = PdfReader(io.BytesIO(data))
            for page in reader.pages:
                writer.add_page(page)
            total_pages += len(reader.pages)
            logger.debug("Added %d pages from '%s'", len(reader.pages), filename)
        except PdfReadError as exc:
            raise PdfMergeError(
                code="CORRUPT_PDF",
                message=f"'{filename}' could not be read: {exc}",
            ) from exc

    output = io.BytesIO()
    writer.write(output)
    return MergeResult(data=output.getvalue(), total_pages=total_pages)
