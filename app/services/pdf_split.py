import io
import logging
import re
import zipfile
from dataclasses import dataclass

import fitz  # PyMuPDF

logger = logging.getLogger(__name__)


class PdfSplitError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


@dataclass
class SplitPart:
    name: str
    pages: list[int]  # 0-based source page indices, in output order


@dataclass
class SplitResult:
    data: bytes
    filename: str
    media_type: str
    source_pages: int
    output_count: int
    output_pages: int
    original_size: int
    output_size: int


# ── Limits ──────────────────────────────────────────────────────────────────────
# Keep in sync with frontend lib/pageRanges.js (SPLIT_LIMITS).

_MAX_PAGES = 2000
_MAX_OUTPUTS = 2000
_MAX_OUTPUT_BYTES = 500 * 1024 * 1024  # 500 MB across all outputs
_MAX_RANGES_LENGTH = 1000
_MAX_STEM_LENGTH = 80

SPLIT_MODES = ("ranges", "fixed", "extract", "burst")

# Whitespace is ASCII space/tab only — matches the JS mirror exactly.
_WS = " \t"
# Page numbers are capped at 6 digits (far above _MAX_PAGES) so JS never loses precision.
_TOKEN_RE = re.compile(r"([1-9][0-9]{0,5})[ \t]*(?:-[ \t]*([1-9][0-9]{0,5})?)?")
_EVERY_N_RE = re.compile(r"[0-9]{1,6}")
_UNSAFE_CHARS_RE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
_SPACES_RE = re.compile(r" +")  # controls (incl. \t\n\r) are already stripped by _UNSAFE_CHARS_RE


# ── Input parsing ───────────────────────────────────────────────────────────────

def parse_page_ranges(text: str) -> list[tuple[int, int | None]]:
    """
    Parse "1-3, 5, 8-" into [(1, 3), (5, 5), (8, None)] (1-based, inclusive).
    None marks an open-ended range ("8-" = page 8 to the end). Page-count bounds
    are checked later by plan_split, once the document is open.
    """
    if not text.strip(_WS):
        raise PdfSplitError("MISSING_RANGES", "Enter at least one page range, e.g. 1-3, 5.")
    if len(text) > _MAX_RANGES_LENGTH:
        raise PdfSplitError(
            "INVALID_RANGE_SYNTAX",
            f"Page ranges must be at most {_MAX_RANGES_LENGTH} characters.",
        )

    tokens = text.replace("–", "-").replace("—", "-").split(",")
    if len(tokens) > 1 and not tokens[-1].strip(_WS):
        tokens.pop()  # allow a single trailing comma

    ranges: list[tuple[int, int | None]] = []
    for raw in tokens:
        token = raw.strip(_WS)
        match = _TOKEN_RE.fullmatch(token)
        if not match:
            shown = token or "(empty)"
            raise PdfSplitError(
                "INVALID_RANGE_SYNTAX",
                f"'{shown}' is not a valid page or range. Use e.g. 1-3, 5, 8-.",
            )
        start = int(match.group(1))
        if match.group(2):
            end: int | None = int(match.group(2))
        elif "-" in token:
            end = None
        else:
            end = start
        if end is not None and start > end:
            raise PdfSplitError(
                "REVERSED_RANGE",
                f"Range '{token}' is reversed — write it as {end}-{start}.",
            )
        ranges.append((start, end))
    return ranges


def parse_every_n(text: str | None) -> int:
    """Parse the fixed-mode chunk size: a plain positive integer (max 6 digits)."""
    value = (text or "").strip(_WS)
    if not _EVERY_N_RE.fullmatch(value) or int(value) < 1:
        raise PdfSplitError("INVALID_CHUNK_SIZE", "Pages per file must be a whole number of at least 1.")
    return int(value)


def safe_stem(filename: str) -> str:
    """Derive a filesystem-safe base name from the uploaded filename."""
    stem = filename[:-4] if filename.lower().endswith(".pdf") else filename
    stem = _UNSAFE_CHARS_RE.sub("", stem)
    stem = _SPACES_RE.sub(" ", stem).strip(" ")
    stem = stem[:_MAX_STEM_LENGTH].strip(" ")
    return stem or "document"


# ── Planning ────────────────────────────────────────────────────────────────────

def _part_name(stem: str, first: int, last: int, pad: int) -> str:
    """first/last are 1-based page numbers."""
    if first == last:
        return f"{stem}_p{first:0{pad}d}.pdf"
    return f"{stem}_p{first:0{pad}d}-{last:0{pad}d}.pdf"


def _resolve(ranges: list[tuple[int, int | None]], page_count: int) -> list[tuple[int, int]]:
    resolved: list[tuple[int, int]] = []
    for start, end in ranges:
        end = page_count if end is None else end
        if start > page_count or end > page_count:
            page = start if start > page_count else end
            raise PdfSplitError(
                "PAGE_OUT_OF_RANGE",
                f"Page {page} does not exist — this PDF has {page_count} pages.",
            )
        resolved.append((start, end))
    return resolved


def _nothing_to_split() -> PdfSplitError:
    return PdfSplitError(
        "NOTHING_TO_SPLIT",
        "This selection would produce a copy of the original PDF — choose fewer pages or a smaller chunk size.",
    )


def plan_split(
    mode: str,
    page_count: int,
    stem: str,
    ranges: list[tuple[int, int | None]] | None = None,
    every_n: int | None = None,
) -> list[SplitPart]:
    """Turn the validated request into the list of output files. Pure — no PDF I/O."""
    pad = len(str(page_count))
    parts: list[SplitPart] = []

    if mode == "ranges":
        seen: set[tuple[int, int]] = set()
        for start, end in _resolve(ranges or [], page_count):
            if (start, end) in seen:
                continue
            seen.add((start, end))
            parts.append(SplitPart(_part_name(stem, start, end, pad), list(range(start - 1, end))))
        if len(parts) == 1 and len(parts[0].pages) == page_count:
            raise _nothing_to_split()

    elif mode == "extract":
        selected: set[int] = set()
        for start, end in _resolve(ranges or [], page_count):
            selected.update(range(start - 1, end))
        if len(selected) == page_count:
            raise _nothing_to_split()
        parts.append(SplitPart(f"{stem}_extracted.pdf", sorted(selected)))

    elif mode in ("fixed", "burst"):
        size = 1 if mode == "burst" else (every_n or 0)
        if size >= page_count:
            raise _nothing_to_split()
        for first in range(0, page_count, size):
            last = min(first + size, page_count) - 1
            parts.append(SplitPart(_part_name(stem, first + 1, last + 1, pad), list(range(first, last + 1))))

    else:
        raise PdfSplitError("INVALID_MODE", f"Unknown split mode '{mode}'.")

    if len(parts) > _MAX_OUTPUTS:
        raise PdfSplitError(
            "TOO_MANY_OUTPUTS",
            f"This would create {len(parts)} files — the maximum is {_MAX_OUTPUTS}.",
        )
    return parts


# ── Building ────────────────────────────────────────────────────────────────────

def _runs(pages: list[int]) -> list[tuple[int, int]]:
    """Group sorted-or-not page indices into consecutive (from, to) runs, preserving order."""
    runs: list[tuple[int, int]] = []
    for page in pages:
        if runs and page == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], page)
        else:
            runs.append((page, page))
    return runs


def _remap_toc(toc: list[list], pages: list[int]) -> list[list]:
    """Keep bookmarks that point into this part, renumbered, with levels valid for set_toc."""
    index = {src: out + 1 for out, src in enumerate(pages)}
    remapped: list[list] = []
    prev_level = 0
    for level, title, page in toc:
        if page <= 0 or page - 1 not in index:
            continue
        level = min(level, prev_level + 1)
        remapped.append([level, title, index[page - 1]])
        prev_level = level
    return remapped


def _build_part(src: fitz.Document, src_toc: list[list], part: SplitPart) -> bytes:
    out = fitz.open()
    try:
        try:
            for first, last in _runs(part.pages):
                out.insert_pdf(src, from_page=first, to_page=last)
        except RuntimeError as exc:
            # MuPDF can open (repair) some damaged files but then fail on copy.
            raise PdfSplitError("CORRUPT_PDF", f"The PDF is damaged and could not be split: {exc}") from exc
        out.set_metadata({
            key: src.metadata.get(key) or ""
            for key in ("title", "author", "subject", "keywords", "creator")
        })
        try:
            out.set_toc(_remap_toc(src_toc, part.pages))
        except Exception:
            logger.debug("Could not copy bookmarks into '%s'", part.name, exc_info=True)
        return out.tobytes(garbage=1, deflate=True)
    finally:
        out.close()


def _output_too_large() -> PdfSplitError:
    return PdfSplitError(
        "OUTPUT_TOO_LARGE",
        f"The split output exceeds {_MAX_OUTPUT_BYTES // 1024 // 1024} MB — try fewer pages per request.",
        status_code=413,
    )


def _open(data: bytes) -> fitz.Document:
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise PdfSplitError("CORRUPT_PDF", f"The PDF could not be opened: {exc}") from exc

    # needs_pass (not is_encrypted): owner-password-only PDFs open fine and can be split.
    if doc.needs_pass:
        doc.close()
        raise PdfSplitError("ENCRYPTED_PDF", "Password-protected PDFs are not supported.")
    return doc


def split_pdf(
    filename: str,
    data: bytes,
    mode: str,
    ranges: list[tuple[int, int | None]] | None = None,
    every_n: int | None = None,
) -> SplitResult:
    """
    Split a PDF according to mode.

    Returns a single application/pdf when the plan has one part, otherwise an
    application/zip (stored, not deflated — PDF streams are already compressed).
    """
    doc = _open(data)

    try:
        page_count = doc.page_count
        if page_count == 0:
            raise PdfSplitError("EMPTY_PDF", "The PDF has no pages.")
        if page_count == 1:
            raise PdfSplitError("SINGLE_PAGE_PDF", "This PDF has only one page — there is nothing to split.")
        if page_count > _MAX_PAGES:
            raise PdfSplitError(
                "TOO_MANY_PAGES",
                f"This PDF has {page_count} pages — the maximum is {_MAX_PAGES}.",
            )

        stem = safe_stem(filename)
        parts = plan_split(mode, page_count, stem, ranges=ranges, every_n=every_n)
        src_toc = doc.get_toc(simple=True)

        if len(parts) == 1:
            output = _build_part(doc, src_toc, parts[0])
            if len(output) > _MAX_OUTPUT_BYTES:
                raise _output_too_large()
            download_name = parts[0].name
            media_type = "application/pdf"
        else:
            buf = io.BytesIO()
            total = 0
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
                for part in parts:
                    pdf_bytes = _build_part(doc, src_toc, part)
                    total += len(pdf_bytes)
                    if total > _MAX_OUTPUT_BYTES:
                        raise _output_too_large()
                    zf.writestr(part.name, pdf_bytes)
            output = buf.getvalue()
            download_name = f"{stem}_split.zip"
            media_type = "application/zip"

        logger.info(
            "Split '%s': mode=%s, %d pages -> %d file(s)",
            filename, mode, page_count, len(parts),
        )
        return SplitResult(
            data=output,
            filename=download_name,
            media_type=media_type,
            source_pages=page_count,
            output_count=len(parts),
            output_pages=sum(len(p.pages) for p in parts),
            original_size=len(data),
            output_size=len(output),
        )
    finally:
        doc.close()
