import io
import logging
import zipfile
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)


class ImageConversionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class CombinedResult:
    data: bytes
    page_count: int


@dataclass
class IndividualResult:
    data: bytes  # ZIP archive
    file_count: int


def _load_image(filename: str, data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        return img
    except UnidentifiedImageError:
        raise ImageConversionError(
            code="INVALID_IMAGE",
            message=f"'{filename}' is not a recognised image file.",
        )
    except Exception as exc:
        raise ImageConversionError(
            code="CORRUPT_IMAGE",
            message=f"'{filename}' could not be decoded: {exc}",
        )


def _to_rgb(img: Image.Image) -> Image.Image:
    """Flatten transparency and normalise to RGB (required for PDF embedding)."""
    if img.mode in ("RGBA", "LA"):
        bg = Image.new("RGB", img.size, (255, 255, 255))
        alpha = img.split()[-1]
        bg.paste(img.convert("RGB"), mask=alpha)
        return bg
    if img.mode == "P":
        return img.convert("RGBA" if "transparency" in img.info else "RGB")
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _natural_dpi(img: Image.Image) -> int:
    """Use embedded DPI when present, otherwise fall back to 150."""
    raw = img.info.get("dpi")
    if raw:
        dpi = raw[0] if isinstance(raw, tuple) else raw
        dpi = int(round(dpi))
        if 48 <= dpi <= 600:
            return dpi
    return 150


def convert_to_combined_pdf(files: list[tuple[str, bytes]]) -> CombinedResult:
    """
    Merge all images into a single multi-page PDF.
    Each image becomes one page; page size matches the image's natural dimensions.
    """
    images: list[tuple[Image.Image, int]] = []  # (rgb_image, dpi)

    for filename, data in files:
        img = _load_image(filename, data)
        dpi = _natural_dpi(img)
        images.append((_to_rgb(img), dpi))
        logger.debug("Loaded '%s' (%dx%d @ %d dpi)", filename, img.width, img.height, dpi)

    first_img, first_dpi = images[0]
    rest = [img for img, _ in images[1:]]

    output = io.BytesIO()
    first_img.save(
        output,
        format="PDF",
        save_all=True,
        append_images=rest,
        resolution=first_dpi,
    )

    logger.info("Combined PDF created: %d pages", len(images))
    return CombinedResult(data=output.getvalue(), page_count=len(images))


def convert_to_individual_pdfs(files: list[tuple[str, bytes]]) -> IndividualResult:
    """
    Convert each image to its own PDF and pack them into a ZIP archive.
    Duplicate base names get a numeric suffix to avoid collisions inside the ZIP.
    """
    zip_buf = io.BytesIO()
    seen_names: dict[str, int] = {}

    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for filename, data in files:
            img = _load_image(filename, data)
            dpi = _natural_dpi(img)
            rgb = _to_rgb(img)

            stem = filename.rsplit(".", 1)[0] if "." in filename else filename
            pdf_name = f"{stem}.pdf"
            if pdf_name in seen_names:
                seen_names[pdf_name] += 1
                pdf_name = f"{stem}_{seen_names[pdf_name]}.pdf"
            else:
                seen_names[pdf_name] = 0

            pdf_buf = io.BytesIO()
            rgb.save(pdf_buf, format="PDF", resolution=dpi)
            zf.writestr(pdf_name, pdf_buf.getvalue())
            logger.debug("Packed '%s' (%dx%d @ %d dpi)", pdf_name, img.width, img.height, dpi)

    logger.info("Individual ZIPped: %d PDFs", len(files))
    return IndividualResult(data=zip_buf.getvalue(), file_count=len(files))
