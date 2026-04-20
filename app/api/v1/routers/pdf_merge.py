import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from fastapi.responses import Response

from app.schemas.pdf_merge import MergeErrorResponse
from app.services.pdf_merge import PdfMergeError, merge_pdfs

logger = logging.getLogger(__name__)

router = APIRouter()

# ── Limits ────────────────────────────────────────────────────────────────────

_MIN_FILES = 2
_MAX_FILES = 20
_MAX_FILE_BYTES = 50 * 1024 * 1024   # 50 MB per file
_MAX_TOTAL_BYTES = 200 * 1024 * 1024  # 200 MB total
_PDF_MAGIC = b"%PDF"


# ── Validator (FastAPI dependency) ────────────────────────────────────────────

async def validate_pdf_uploads(files: list[UploadFile]) -> list[tuple[str, bytes]]:
    """
    Read, validate, and return (filename, bytes) pairs ready for merging.
    Raises HTTP 422 on any violation.
    """
    if len(files) < _MIN_FILES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "TOO_FEW_FILES",
                "message": f"At least {_MIN_FILES} PDF files are required.",
            },
        )

    if len(files) > _MAX_FILES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "TOO_MANY_FILES",
                "message": f"Maximum {_MAX_FILES} files allowed per request.",
            },
        )

    validated: list[tuple[str, bytes]] = []
    total_size = 0

    for upload in files:
        if upload.content_type not in ("application/pdf", "application/octet-stream"):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail={
                    "code": "INVALID_CONTENT_TYPE",
                    "message": f"'{upload.filename}' is not a PDF (got {upload.content_type}).",
                },
            )

        data = await upload.read()

        # Magic-bytes check — reliable even when content_type is wrong
        if not data.startswith(_PDF_MAGIC):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail={
                    "code": "NOT_A_PDF",
                    "message": f"'{upload.filename}' does not appear to be a valid PDF.",
                },
            )

        if len(data) > _MAX_FILE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail={
                    "code": "FILE_TOO_LARGE",
                    "message": (
                        f"'{upload.filename}' exceeds the {_MAX_FILE_BYTES // 1024 // 1024} MB limit."
                    ),
                },
            )

        total_size += len(data)
        if total_size > _MAX_TOTAL_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail={
                    "code": "TOTAL_SIZE_EXCEEDED",
                    "message": (
                        f"Combined file size exceeds the {_MAX_TOTAL_BYTES // 1024 // 1024} MB limit."
                    ),
                },
            )

        validated.append((upload.filename or "untitled.pdf", data))

    return validated


# ── Route ─────────────────────────────────────────────────────────────────────

@router.post(
    "/merge",
    responses={
        200: {"content": {"application/pdf": {}}, "description": "Merged PDF file"},
        413: {"model": MergeErrorResponse},
        415: {"model": MergeErrorResponse},
        422: {"model": MergeErrorResponse},
        500: {"model": MergeErrorResponse},
    },
    summary="Merge multiple PDFs into one",
)
async def merge_pdfs_endpoint(
    files: Annotated[list[tuple[str, bytes]], Depends(validate_pdf_uploads)],
) -> Response:
    logger.info("Merge request: %d files", len(files))

    try:
        result = merge_pdfs(files)
    except PdfMergeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error during PDF merge")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "MERGE_FAILED", "message": "An unexpected error occurred during merge."},
        ) from exc

    logger.info("Merge complete: %d pages", result.total_pages)

    return Response(
        content=result.data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="merged.pdf"',
            "X-Merge-File-Count": str(len(files)),
            "X-Merge-Total-Pages": str(result.total_pages),
        },
    )
