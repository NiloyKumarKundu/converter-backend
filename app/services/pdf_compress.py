import io
import logging
from dataclasses import dataclass

import fitz  # PyMuPDF

logger = logging.getLogger(__name__)


class PdfCompressError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class CompressResult:
    data: bytes
    original_size: int
    compressed_size: int
    page_count: int
    target_reached: bool


# ── Tuning ──────────────────────────────────────────────────────────────────────

# DPI ladder used by the rasterisation pass, from highest (best quality) to
# lowest (smallest file). Each rung is searched only if the previous one could
# not get under the target.
_DPI_LADDER = (150, 120, 96, 72, 48, 36, 24)

# JPEG quality search bounds used by the per-DPI binary search.
_QUALITY_LO = 30
_QUALITY_HI = 85
_QUALITY_ITERS = 5


def _open(data: bytes) -> fitz.Document:
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise PdfCompressError(
            code="CORRUPT_PDF",
            message=f"The PDF could not be opened: {exc}",
        ) from exc

    if doc.is_encrypted:
        doc.close()
        raise PdfCompressError(
            code="ENCRYPTED_PDF",
            message="Password-protected PDFs are not supported.",
        )
    return doc


def _lossless(doc: fitz.Document) -> bytes:
    """Stream-level recompression — preserves text and vectors, no quality loss."""
    return doc.tobytes(deflate=True, garbage=4, clean=True)


def _rasterise(doc: fitz.Document, dpi: int, quality: int) -> bytes:
    """
    Render every page to a JPEG at the given DPI/quality and rebuild a PDF.
    Trades text selectability for a predictable, much smaller file size.
    """
    matrix = fitz.Matrix(dpi / 72, dpi / 72)
    out = fitz.open()
    try:
        for page in doc:
            pix = page.get_pixmap(matrix=matrix)
            jpg = pix.tobytes("jpeg", jpg_quality=quality)
            new_page = out.new_page(width=page.rect.width, height=page.rect.height)
            new_page.insert_image(new_page.rect, stream=jpg)
        return out.tobytes(deflate=True, garbage=4, clean=True)
    finally:
        out.close()


def compress_pdf(filename: str, data: bytes, target_bytes: int) -> CompressResult:
    """
    Compress a PDF down to (at most) target_bytes.

    Strategy:
      1. Lossless pass — if it already fits, return it (best possible quality).
      2. Rasterise: walk the DPI ladder; at each DPI binary-search JPEG quality
         for the largest file that still fits the target.
      3. Best-effort: if nothing fits, return the smallest result achievable and
         flag target_reached=False (still HTTP 200).

    Tracks the smallest valid (<= target) result across all stages as `best`, and
    the smallest result overall as the fallback.
    """
    original_size = len(data)
    doc = _open(data)

    try:
        page_count = doc.page_count

        best: bytes | None = None              # smallest result that fits the target
        smallest_overall = data                # fallback if target is unreachable

        # ── Stage 1: lossless ──
        lossless = _lossless(doc)
        if len(lossless) < len(smallest_overall):
            smallest_overall = lossless
        if len(lossless) <= target_bytes:
            logger.info(
                "Compress '%s': lossless pass hit target (%d -> %d bytes)",
                filename, original_size, len(lossless),
            )
            return CompressResult(
                data=lossless,
                original_size=original_size,
                compressed_size=len(lossless),
                page_count=page_count,
                target_reached=True,
            )

        # ── Stage 2: rasterise with DPI ladder + quality binary search ──
        for dpi in _DPI_LADDER:
            lo, hi = _QUALITY_LO, _QUALITY_HI
            dpi_best: bytes | None = None
            for _ in range(_QUALITY_ITERS):
                mid = (lo + hi) // 2
                candidate = _rasterise(doc, dpi, mid)
                if len(candidate) < len(smallest_overall):
                    smallest_overall = candidate
                if len(candidate) <= target_bytes:
                    dpi_best = candidate           # fits — try higher quality
                    lo = mid + 1
                else:
                    hi = mid - 1                   # too big — lower quality
                if lo > hi:
                    break

            if dpi_best is not None:
                best = dpi_best
                logger.info(
                    "Compress '%s': hit target at %d dpi (%d -> %d bytes)",
                    filename, dpi, original_size, len(best),
                )
                break

        if best is not None:
            return CompressResult(
                data=best,
                original_size=original_size,
                compressed_size=len(best),
                page_count=page_count,
                target_reached=True,
            )

        # ── Stage 3: best-effort ──
        logger.info(
            "Compress '%s': target %d bytes not reached, returning smallest (%d bytes)",
            filename, target_bytes, len(smallest_overall),
        )
        return CompressResult(
            data=smallest_overall,
            original_size=original_size,
            compressed_size=len(smallest_overall),
            page_count=page_count,
            target_reached=False,
        )
    finally:
        doc.close()
