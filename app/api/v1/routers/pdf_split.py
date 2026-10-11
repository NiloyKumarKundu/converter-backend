import logging
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, status
from fastapi.responses import Response

from app.schemas.pdf_split import SplitErrorResponse
from app.services.pdf_split import (
    SPLIT_MODES,
    PdfSplitError,
    parse_every_n,
    parse_page_ranges,
    split_pdf,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# ── Limits ────────────────────────────────────────────────────────────────────

_MAX_FILE_BYTES = 100 * 1024 * 1024  # 100 MB
_PDF_MAGIC = b"%PDF"


# ── Validator (FastAPI dependency) ────────────────────────────────────────────

@dataclass
class SplitRequest:
    filename: str
    data: bytes
    mode: str
    ranges: list[tuple[int, int | None]] | None
    every_n: int | None


async def validate_split_upload(
    file: UploadFile,
    # Optional/str on purpose: a missing or malformed value yields our own
    # {code, message} error instead of FastAPI's list-shaped 422.
    mode: str | None = Form(None),
    ranges: str | None = Form(None),
    every_n: str | None = Form(None),
) -> SplitRequest:
    """
    Read and validate the upload plus the split options.
    Page-count dependent checks (out-of-range pages etc.) happen in the service.
    """
    if file.content_type not in ("application/pdf", "application/octet-stream"):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail={
                "code": "INVALID_CONTENT_TYPE",
                "message": f"'{file.filename}' is not a PDF (got {file.content_type}).",
            },
        )

    data = await file.read()

    if not data.startswith(_PDF_MAGIC):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail={
                "code": "NOT_A_PDF",
                "message": f"'{file.filename}' does not appear to be a valid PDF.",
            },
        )

    if len(data) > _MAX_FILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={
                "code": "FILE_TOO_LARGE",
                "message": f"'{file.filename}' exceeds the {_MAX_FILE_BYTES // 1024 // 1024} MB limit.",
            },
        )

    if mode not in SPLIT_MODES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "INVALID_MODE",
                "message": f"Mode must be one of: {', '.join(SPLIT_MODES)}.",
            },
        )

    parsed_ranges = None
    parsed_every_n = None
    try:
        if mode in ("ranges", "extract"):
            parsed_ranges = parse_page_ranges(ranges or "")
        elif mode == "fixed":
            parsed_every_n = parse_every_n(every_n)
    except PdfSplitError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": exc.message},
        ) from exc

    return SplitRequest(
        filename=file.filename or "document.pdf",
        data=data,
        mode=mode,
        ranges=parsed_ranges,
        every_n=parsed_every_n,
    )


ValidatedSplit = Annotated[SplitRequest, Depends(validate_split_upload)]


def _content_disposition(filename: str) -> str:
    """ASCII fallback plus RFC 5987 filename* so non-ASCII names survive."""
    if filename.isascii():
        fallback = filename.replace('"', "").replace("\\", "")
    else:
        # Stripping non-ASCII leaves fragments like "_p02.pdf"; use a generic name instead.
        fallback = "split.zip" if filename.endswith(".zip") else "split.pdf"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


# ── Route ─────────────────────────────────────────────────────────────────────

@router.post(
    "/split",
    responses={
        200: {
            "content": {"application/pdf": {}, "application/zip": {}},
            "description": "A single PDF, or a ZIP archive when the split produces several files",
        },
        413: {"model": SplitErrorResponse},
        415: {"model": SplitErrorResponse},
        422: {"model": SplitErrorResponse},
        500: {"model": SplitErrorResponse},
    },
    summary="Split a PDF into multiple files",
)
async def split_pdf_endpoint(validated: ValidatedSplit) -> Response:
    logger.info(
        "Split request: '%s' (%d bytes), mode=%s",
        validated.filename, len(validated.data), validated.mode,
    )

    try:
        result = split_pdf(
            validated.filename,
            validated.data,
            validated.mode,
            ranges=validated.ranges,
            every_n=validated.every_n,
        )
    except PdfSplitError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error during PDF split")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "SPLIT_FAILED", "message": "An unexpected error occurred during split."},
        ) from exc

    logger.info(
        "Split complete: %d file(s), %d bytes",
        result.output_count, result.output_size,
    )

    return Response(
        content=result.data,
        media_type=result.media_type,
        headers={
            "Content-Disposition": _content_disposition(result.filename),
            "X-Split-Mode": validated.mode,
            "X-Split-Source-Pages": str(result.source_pages),
            "X-Split-Output-Count": str(result.output_count),
            "X-Split-Output-Pages": str(result.output_pages),
            "X-Split-Original-Size": str(result.original_size),
            "X-Split-Output-Size": str(result.output_size),
            "X-Split-Filename": quote(result.filename, safe=""),
        },
    )
