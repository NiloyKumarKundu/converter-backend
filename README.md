# Converter API — Backend

A FastAPI backend that provides PDF merging, compression, splitting and image-to-PDF conversion as a REST API.

## Features

| Feature | Description |
|---|---|
| **PDF Merge** | Merge 2–20 PDF files into a single PDF (up to 200 MB combined) |
| **PDF Compress** | Shrink a PDF (up to 100 MB) to a target size — lossless first, then rasterised as needed |
| **PDF Split** | Split a PDF (up to 100 MB / 2000 pages) by custom ranges, fixed-size chunks, extracted pages, or one file per page |
| **Image → Combined PDF** | Convert up to 50 images into one multi-page PDF |
| **Image → Individual PDFs** | Convert up to 50 images, each to its own PDF, returned as a ZIP |
| **Health Check** | Liveness endpoint for monitoring / container orchestration |

**Supported image formats:** JPEG, PNG, WebP, GIF, BMP, TIFF

---

## Tech Stack

| Layer | Library |
|---|---|
| Framework | [FastAPI](https://fastapi.tiangolo.com/) 0.136+ |
| ASGI server | [Uvicorn](https://www.uvicorn.org/) |
| PDF processing | [pypdf](https://pypdf.readthedocs.io/) (merge), [PyMuPDF](https://pymupdf.readthedocs.io/) (compress, split) |
| Image processing | [Pillow](https://pillow.readthedocs.io/) |
| Config | [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) |
| Runtime | Python 3.13 |
| Package manager | [uv](https://docs.astral.sh/uv/) |
| Tests | [pytest](https://docs.pytest.org/) |

---

## Project Structure

```
backend/
├── main.py                     # Entry point (uvicorn runner)
├── pyproject.toml
├── .env.example
├── .python-version
├── tests/
│   └── test_pdf_split.py       # pytest suite for PDF Split
└── app/
    ├── main.py                 # FastAPI app, CORS, lifespan
    ├── api/
    │   └── v1/
    │       ├── router.py       # Aggregates all routers under /api/v1
    │       └── routers/
    │           ├── health.py          # GET  /api/v1/health
    │           ├── pdf_merge.py       # POST /api/v1/pdf-merge/merge
    │           ├── pdf_compress.py    # POST /api/v1/pdf-compress/compress
    │           ├── pdf_split.py       # POST /api/v1/pdf-split/split
    │           └── image_to_pdf.py    # POST /api/v1/image-to-pdf/convert/*
    ├── core/
    │   ├── config.py           # Settings (pydantic-settings, reads .env)
    │   └── logging.py          # Structured logging setup
    ├── schemas/
    │   ├── health.py
    │   ├── pdf_merge.py
    │   ├── pdf_compress.py
    │   ├── pdf_split.py
    │   └── image_to_pdf.py
    └── services/
        ├── pdf_merge.py        # pypdf merge logic
        ├── pdf_compress.py     # PyMuPDF lossless + rasterise compression
        ├── pdf_split.py        # Page-range parser + PyMuPDF splitter
        └── image_to_pdf.py     # Pillow conversion logic
```

---

## API Reference

All routes are prefixed with `/api/v1`. Interactive docs are available at `/api/docs` (Swagger UI) and `/api/redoc`.

### Health

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/v1/health` | Returns `{"status": "ok", "version": "..."}` |

### PDF Merge

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/pdf-merge/merge` | Merge 2–20 PDFs → returns a single PDF |

**Request:** `multipart/form-data` — field name `files`, multiple PDF uploads.

**Response headers:**

| Header | Value |
|---|---|
| `X-Merge-File-Count` | Number of input files |
| `X-Merge-Total-Pages` | Total pages in merged output |

**Limits:**
- Minimum 2 files, maximum 20 files
- 50 MB per file, 200 MB combined

### PDF Compress

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/pdf-compress/compress` | Compress one PDF down to a target size → returns a PDF |

**Request:** `multipart/form-data` — `file` (one PDF), `target_size_bytes` (integer, ≥ 10 KB and smaller than the file).

**Response headers:**

| Header | Value |
|---|---|
| `X-Compress-Original-Size` | Input size in bytes |
| `X-Compress-Output-Size` | Output size in bytes |
| `X-Compress-Page-Count` | Number of pages |
| `X-Compress-Target-Reached` | `true` / `false` — `false` means the smallest achievable result was returned |

**Limits:** 100 MB per file. Password-protected PDFs are rejected (`ENCRYPTED_PDF`).

### PDF Split

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/pdf-split/split` | Split one PDF → returns a PDF (one output) or a ZIP (several outputs) |

**Request:** `multipart/form-data`

| Field | Required | Description |
|---|---|---|
| `file` | always | One PDF |
| `mode` | always | `ranges`, `fixed`, `extract` or `burst` |
| `ranges` | `ranges` / `extract` | Page ranges, e.g. `1-3, 5, 8-` (`8-` = page 8 to the end) |
| `every_n` | `fixed` | Pages per output file (positive integer) |

**Modes:**

| Mode | Output |
|---|---|
| `ranges` | One file per range, in the order given. Overlaps allowed; exact duplicates dropped |
| `fixed` | A file every N pages; the last file may be shorter |
| `extract` | One PDF with the selected pages, de-duplicated, in document order |
| `burst` | One file per page |

**Output names:** `{stem}_p01-03.pdf` / `{stem}_p05.pdf` (page numbers zero-padded to the document's page-count width), `{stem}_extracted.pdf`; ZIP download `{stem}_split.zip`.

**Response headers:**

| Header | Value |
|---|---|
| `X-Split-Mode` | Mode used |
| `X-Split-Source-Pages` | Pages in the input |
| `X-Split-Output-Count` | Number of output files |
| `X-Split-Output-Pages` | Total pages across outputs |
| `X-Split-Original-Size` | Input size in bytes |
| `X-Split-Output-Size` | Response body size in bytes |
| `X-Split-Filename` | URL-encoded download filename |

**Limits:** 100 MB per file, 2–2000 pages, 2000 output files, 500 MB total output. Rotation, annotations, URI links, bookmarks (remapped) and document metadata are preserved. PDFs with only an owner (permissions) password are split; PDFs that need a user password are rejected.

### Image to PDF

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/image-to-pdf/convert/combined` | All images → one multi-page PDF |
| `POST` | `/api/v1/image-to-pdf/convert/individual` | Each image → its own PDF; multiple files returned as ZIP |

**Request:** `multipart/form-data` — field name `files`, multiple image uploads.

**Response headers (combined):**

| Header | Value |
|---|---|
| `X-Convert-File-Count` | Number of input images |
| `X-Convert-Page-Count` | Number of pages in output PDF |

**Limits:**
- Maximum 50 images per request
- 20 MB per image, 150 MB combined

### Error Response Shape

All error responses return a JSON body:

```json
{
  "detail": {
    "code": "ERROR_CODE",
    "message": "Human-readable description."
  }
}
```

Common error codes: `NO_FILES`, `TOO_MANY_FILES`, `TOO_FEW_FILES`, `FILE_TOO_LARGE`, `TOTAL_SIZE_EXCEEDED`, `INVALID_CONTENT_TYPE`, `NOT_A_PDF`, `NOT_AN_IMAGE`, `CORRUPT_PDF`, `CORRUPT_IMAGE`, `ENCRYPTED_PDF`, `CONVERSION_FAILED`, `MERGE_FAILED`.

Compress: `TARGET_TOO_SMALL`, `TARGET_NOT_SMALLER`, `COMPRESS_FAILED`.

Split: `INVALID_MODE`, `MISSING_RANGES`, `INVALID_RANGE_SYNTAX`, `REVERSED_RANGE`, `PAGE_OUT_OF_RANGE`, `INVALID_CHUNK_SIZE`, `EMPTY_PDF`, `SINGLE_PAGE_PDF`, `TOO_MANY_PAGES`, `NOTHING_TO_SPLIT`, `TOO_MANY_OUTPUTS`, `OUTPUT_TOO_LARGE` (413), `SPLIT_FAILED`.

---

## Getting Started

### Prerequisites

- Python 3.13+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) package manager

### Setup

```bash
# Clone and enter the backend directory
cd backend

# Install dependencies (uv creates .venv automatically)
uv sync

# Copy environment template and adjust as needed
cp .env.example .env
```

### Running

```bash
# Development (auto-reload enabled when DEBUG=true)
uv run fastapi dev main.py

# Production
uv run python main.py
```

The API will be available at `http://localhost:8000`.  
Swagger UI: `http://localhost:8000/api/docs`

### Running tests

```bash
uv sync            # installs the dev group (pytest) too
uv run pytest -q
```

---

## Configuration

All settings are read from environment variables or a `.env` file.

| Variable | Default | Description |
|---|---|---|
| `APP_NAME` | `Converter API` | Application name shown in docs |
| `APP_VERSION` | `0.1.0` | Version string |
| `DEBUG` | `false` | Enable debug logging and uvicorn auto-reload |
| `HOST` | `0.0.0.0` | Bind address |
| `PORT` | `8000` | Bind port |
| `ALLOWED_ORIGINS` | `["http://localhost:3000"]` | CORS allowed origins (JSON list) |

See [.env.example](.env.example) for a ready-to-copy template.
