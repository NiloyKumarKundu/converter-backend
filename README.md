# Converter API — Backend

A FastAPI backend that provides PDF merging and image-to-PDF conversion as a REST API.

## Features

| Feature | Description |
|---|---|
| **PDF Merge** | Merge 2–20 PDF files into a single PDF (up to 200 MB combined) |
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
| PDF processing | [pypdf](https://pypdf.readthedocs.io/) |
| Image processing | [Pillow](https://pillow.readthedocs.io/) |
| Config | [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) |
| Runtime | Python 3.13 |
| Package manager | [uv](https://docs.astral.sh/uv/) |

---

## Project Structure

```
backend/
├── main.py                     # Entry point (uvicorn runner)
├── pyproject.toml
├── .env.example
├── .python-version
└── app/
    ├── main.py                 # FastAPI app, CORS, lifespan
    ├── api/
    │   └── v1/
    │       ├── router.py       # Aggregates all routers under /api/v1
    │       └── routers/
    │           ├── health.py          # GET  /api/v1/health
    │           ├── pdf_merge.py       # POST /api/v1/pdf-merge/merge
    │           └── image_to_pdf.py    # POST /api/v1/image-to-pdf/convert/*
    ├── core/
    │   ├── config.py           # Settings (pydantic-settings, reads .env)
    │   └── logging.py          # Structured logging setup
    ├── schemas/
    │   ├── health.py
    │   ├── pdf_merge.py
    │   └── image_to_pdf.py
    └── services/
        ├── pdf_merge.py        # pypdf merge logic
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

Common error codes: `NO_FILES`, `TOO_MANY_FILES`, `TOO_FEW_FILES`, `FILE_TOO_LARGE`, `TOTAL_SIZE_EXCEEDED`, `INVALID_CONTENT_TYPE`, `NOT_A_PDF`, `NOT_AN_IMAGE`, `CORRUPT_PDF`, `CORRUPT_IMAGE`, `CONVERSION_FAILED`, `MERGE_FAILED`.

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
