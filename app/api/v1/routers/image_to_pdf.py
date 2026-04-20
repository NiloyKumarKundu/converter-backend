import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from fastapi.responses import Response

from app.schemas.image_to_pdf import ConvertErrorResponse
from app.services.image_to_pdf import (
    ImageConversionError,
    convert_to_combined_pdf,
    convert_to_individual_pdfs,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# ── Limits ────────────────────────────────────────────────────────────────────

_MAX_FILES = 50
_MAX_FILE_BYTES = 20 * 1024 * 1024   # 20 MB per image
_MAX_TOTAL_BYTES = 150 * 1024 * 1024  # 150 MB total

_ALLOWED_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
    "image/bmp",
    "image/tiff",
    "image/x-tiff",
    "application/octet-stream",  # browsers sometimes send this for dragged files
}

# Magic-byte signatures → label (used for human-readable error only)
_MAGIC: list[tuple[bytes, str]] = [
    (b"\xff\xd8\xff", "JPEG"),
    (b"\x89PNG\r\n\x1a\n", "PNG"),
    (b"GIF87a", "GIF"),
    (b"GIF89a", "GIF"),
    (b"BM", "BMP"),
    (b"II*\x00", "TIFF"),
    (b"MM\x00*", "TIFF"),
    (b"RIFF", "WebP"),  # full check (bytes 8-11 == WEBP) done in service via Pillow
]


def _is_image(data: bytes) -> bool:
    for magic, _ in _MAGIC:
        if data.startswith(magic):
            return True
    return False


# ── Shared validator ──────────────────────────────────────────────────────────

async def validate_image_uploads(files: list[UploadFile]) -> list[tuple[str, bytes]]:
    """Read, validate, and return (filename, bytes) pairs ready for conversion."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "NO_FILES", "message": "At least one image file is required."},
        )

    if len(files) > _MAX_FILES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "TOO_MANY_FILES",
                "message": f"Maximum {_MAX_FILES} images allowed per request.",
            },
        )

    validated: list[tuple[str, bytes]] = []
    total_size = 0

    for upload in files:
        if upload.content_type not in _ALLOWED_TYPES:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail={
                    "code": "INVALID_CONTENT_TYPE",
                    "message": (
                        f"'{upload.filename}' has unsupported type '{upload.content_type}'. "
                        "Accepted: JPEG, PNG, WebP, GIF, BMP, TIFF."
                    ),
                },
            )

        data = await upload.read()

        if not _is_image(data):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail={
                    "code": "NOT_AN_IMAGE",
                    "message": f"'{upload.filename}' does not appear to be a valid image.",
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
                        f"Combined size exceeds the {_MAX_TOTAL_BYTES // 1024 // 1024} MB limit."
                    ),
                },
            )

        validated.append((upload.filename or "image", data))

    return validated


ValidatedFiles = Annotated[list[tuple[str, bytes]], Depends(validate_image_uploads)]

_ERROR_RESPONSES = {
    413: {"model": ConvertErrorResponse},
    415: {"model": ConvertErrorResponse},
    422: {"model": ConvertErrorResponse},
    500: {"model": ConvertErrorResponse},
}


# ── Combined endpoint ─────────────────────────────────────────────────────────

@router.post(
    "/convert/combined",
    responses={
        200: {"content": {"application/pdf": {}}, "description": "Single merged PDF"},
        **_ERROR_RESPONSES,
    },
    summary="Convert images to a single combined PDF",
)
async def convert_combined(files: ValidatedFiles) -> Response:
    logger.info("Combined convert: %d images", len(files))
    try:
        result = convert_to_combined_pdf(files)
    except ImageConversionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error during combined PDF conversion")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "CONVERSION_FAILED", "message": "An unexpected error occurred."},
        ) from exc

    return Response(
        content=result.data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="images.pdf"',
            "X-Convert-File-Count": str(len(files)),
            "X-Convert-Page-Count": str(result.page_count),
        },
    )


# ── Individual endpoint ───────────────────────────────────────────────────────

@router.post(
    "/convert/individual",
    responses={
        200: {"content": {"application/zip": {}}, "description": "ZIP archive of individual PDFs"},
        **_ERROR_RESPONSES,
    },
    summary="Convert each image to its own PDF, returned as a ZIP",
)
async def convert_individual(files: ValidatedFiles) -> Response:
    logger.info("Individual convert: %d images", len(files))
    try:
        result = convert_to_individual_pdfs(files)
    except ImageConversionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error during individual PDF conversion")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"code": "CONVERSION_FAILED", "message": "An unexpected error occurred."},
        ) from exc

    filename = "converted.pdf" if result.file_count == 1 else "converted_pdfs.zip"
    media_type = "application/pdf" if result.file_count == 1 else "application/zip"

    # For a single file, unpack the ZIP and return the raw PDF directly
    if result.file_count == 1:
        import zipfile, io as _io
        with zipfile.ZipFile(_io.BytesIO(result.data)) as zf:
            pdf_bytes = zf.read(zf.namelist()[0])
        return Response(
            content=pdf_bytes,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Convert-File-Count": "1",
                "X-Convert-Page-Count": "1",
            },
        )

    return Response(
        content=result.data,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Convert-File-Count": str(result.file_count),
        },
    )
