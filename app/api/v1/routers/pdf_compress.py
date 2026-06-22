import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, status
from fastapi.responses import Response

from app.schemas.pdf_compress import CompressErrorResponse
from app.services.pdf_compress import PdfCompressError, compress_pdf

logger = logging.getLogger(__name__)

router = APIRouter()

# ── Limits ────────────────────────────────────────────────────────────────────

_MAX_FILE_BYTES = 100 * 1024 * 1024  # 100 MB
_MIN_TARGET_BYTES = 10 * 1024        # 10 KB floor
_PDF_MAGIC = b"%PDF"


# ── Validator (FastAPI dependency) ────────────────────────────────────────────

async def validate_compress_upload(
    file: UploadFile,
    target_size_bytes: int = Form(...),
) -> tuple[str, bytes, int]:
    """
    Read and validate the upload plus the requested target size.
    Returns (filename, bytes, target_size_bytes) ready for compression.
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

    if target_size_bytes < _MIN_TARGET_BYTES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "TARGET_TOO_SMALL",
                "message": f"Target size must be at least {_MIN_TARGET_BYTES // 1024} KB.",
            },
        )

    if target_size_bytes >= len(data):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "TARGET_NOT_SMALLER",
                "message": "Target size must be smaller than the original file.",
            },
        )

    return (file.filename or "document.pdf", data, target_size_bytes)


ValidatedCompress = Annotated[tuple[str, bytes, int], Depends(validate_compress_upload)]


# ── Route ─────────────────────────────────────────────────────────────────────

@router.post(
    "/compress",
    responses={
        200: {"content": {"application/pdf": {}}, "description": "Compressed PDF file"},
        413: {"model": CompressErrorResponse},
        415: {"model": CompressErrorResponse},
        422: {"model": CompressErrorResponse},
        500: {"model": CompressErrorResponse},
    },
    summary="Compress a PDF down to a target size",
)
async def compress_pdf_endpoint(validated: ValidatedCompress) -> Response:
    filename, data, target_size_bytes = validated
    logger.info("Compress request: '%s' (%d bytes) -> target %d bytes", filename, len(data), target_size_bytes)

    try:
        result = compress_pdf(filename, data, target_size_bytes)
    except PdfCompressError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error during PDF compression")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "COMPRESS_FAILED", "message": "An unexpected error occurred during compression."},
        ) from exc

    logger.info(
        "Compress complete: %d -> %d bytes (target_reached=%s)",
        result.original_size, result.compressed_size, result.target_reached,
    )

    return Response(
        content=result.data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="compressed.pdf"',
            "X-Compress-Original-Size": str(result.original_size),
            "X-Compress-Output-Size": str(result.compressed_size),
            "X-Compress-Page-Count": str(result.page_count),
            "X-Compress-Target-Reached": "true" if result.target_reached else "false",
        },
    )
