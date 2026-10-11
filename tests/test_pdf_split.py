import io
import zipfile
from urllib.parse import unquote

import fitz
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import pdf_split
from app.services.pdf_split import (
    PdfSplitError,
    parse_every_n,
    parse_page_ranges,
    plan_split,
    safe_stem,
    split_pdf,
)

client = TestClient(app)


# ── Fixtures ────────────────────────────────────────────────────────────────────

def make_pdf(pages: int = 10, **save_kwargs) -> bytes:
    """N-page PDF: text "Page i", page 2 rotated, a URI link, a TOC and metadata."""
    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"Page {i + 1}")
    if pages >= 2:
        doc[1].set_rotation(90)
    doc[0].insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(10, 10, 100, 30), "uri": "https://example.com"})
    toc = [[1, "Intro", 1]]
    if pages >= 4:
        toc += [[2, "Details", 2], [1, "Middle", 4]]
    if pages >= 6:
        toc += [[2, "Deep", 6]]
    doc.set_toc(toc)
    doc.set_metadata({"title": "Test Title", "author": "Test Author"})
    data = doc.tobytes(**save_kwargs)
    doc.close()
    return data


def page_texts(data: bytes) -> list[str]:
    with fitz.open(stream=data, filetype="pdf") as doc:
        return [page.get_text().strip() for page in doc]


def unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def error_code(fn, *args, **kwargs) -> str:
    with pytest.raises(PdfSplitError) as exc_info:
        fn(*args, **kwargs)
    return exc_info.value.code


# ── parse_page_ranges ───────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "text, expected",
    [
        ("1-3,5,8-", [(1, 3), (5, 5), (8, None)]),
        ("1-3, 5, 8-", [(1, 3), (5, 5), (8, None)]),
        (" 1 - 3 ,5 ", [(1, 3), (5, 5)]),
        ("1–3,5", [(1, 3), (5, 5)]),
        ("1—3", [(1, 3)]),
        ("3,", [(3, 3)]),
        ("\t2-\t4", [(2, 4)]),
    ],
)
def test_parse_valid(text, expected):
    assert parse_page_ranges(text) == expected


@pytest.mark.parametrize(
    "text, code",
    [
        ("", "MISSING_RANGES"),
        ("  ", "MISSING_RANGES"),
        ("0", "INVALID_RANGE_SYNTAX"),
        ("a", "INVALID_RANGE_SYNTAX"),
        ("1--2", "INVALID_RANGE_SYNTAX"),
        ("1-2-3", "INVALID_RANGE_SYNTAX"),
        ("-3", "INVALID_RANGE_SYNTAX"),
        ("1,,2", "INVALID_RANGE_SYNTAX"),
        (",1", "INVALID_RANGE_SYNTAX"),
        (",", "INVALID_RANGE_SYNTAX"),
        ("1 0", "INVALID_RANGE_SYNTAX"),
        ("1\n", "INVALID_RANGE_SYNTAX"),
        ("a,5-3", "INVALID_RANGE_SYNTAX"),
        ("1," * 600, "INVALID_RANGE_SYNTAX"),
        ("5-3", "REVERSED_RANGE"),
        ("5-3,a", "REVERSED_RANGE"),
        ("1234567", "INVALID_RANGE_SYNTAX"),
        ("99999999999999999999-99999999999999999998", "INVALID_RANGE_SYNTAX"),
        ("5-3," + "\U0001f600" * 500, "REVERSED_RANGE"),
    ],
)
def test_parse_invalid(text, code):
    assert error_code(parse_page_ranges, text) == code


# ── parse_every_n ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, expected", [("4", 4), (" 4 ", 4), ("123456", 123456)])
def test_every_n_valid(text, expected):
    assert parse_every_n(text) == expected


@pytest.mark.parametrize("text", ["0", "2.5", "+3", "1_0", "５", "", None, "1234567", "4\n", "-1"])
def test_every_n_invalid(text):
    assert error_code(parse_every_n, text) == "INVALID_CHUNK_SIZE"


# ── safe_stem ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "filename, expected",
    [
        ("doc.pdf", "doc"),
        ("Report.PDF", "Report"),
        ("Résumé (final).PDF", "Résumé (final)"),
        ('a/b\\c:d*e?f"g<h>i|j.pdf', "abcdefghij"),
        ("  many   spaces  .pdf", "many spaces"),
        ("tab\x00ctrl\x1f.pdf", "tabctrl"),
        ("???.pdf", "document"),
        (".pdf", "document"),
        ("x" * 100 + ".pdf", "x" * 80),
        ("noext", "noext"),
        ("a\u0085b.pdf", "a\u0085b"),
        ("\ufeffbom.pdf", "\ufeffbom"),
        ("a\u00a0 b.pdf", "a\u00a0 b"),
    ],
)
def test_safe_stem(filename, expected):
    assert safe_stem(filename) == expected


# ── plan_split ──────────────────────────────────────────────────────────────────

def names(parts):
    return [p.name for p in parts]


def test_plan_ranges_zip():
    parts = plan_split("ranges", 10, "doc", ranges=parse_page_ranges("1-3, 5, 8-"))
    assert names(parts) == ["doc_p01-03.pdf", "doc_p05.pdf", "doc_p08-10.pdf"]
    assert [len(p.pages) for p in parts] == [3, 1, 3]


def test_plan_ranges_single():
    parts = plan_split("ranges", 10, "doc", ranges=parse_page_ranges("2-4"))
    assert names(parts) == ["doc_p02-04.pdf"]
    assert parts[0].pages == [1, 2, 3]


def test_plan_ranges_overlap_and_duplicates():
    parts = plan_split("ranges", 10, "doc", ranges=parse_page_ranges("1-3,2-5"))
    assert [p.pages for p in parts] == [[0, 1, 2], [1, 2, 3, 4]]
    parts = plan_split("ranges", 10, "doc", ranges=parse_page_ranges("1-3,1-3"))
    assert names(parts) == ["doc_p01-03.pdf"]


def test_plan_extract_dedupes_and_sorts():
    parts = plan_split("extract", 10, "doc", ranges=parse_page_ranges("8,2-3,3"))
    assert names(parts) == ["doc_extracted.pdf"]
    assert parts[0].pages == [1, 2, 7]


def test_plan_fixed():
    parts = plan_split("fixed", 10, "doc", every_n=4)
    assert names(parts) == ["doc_p01-04.pdf", "doc_p05-08.pdf", "doc_p09-10.pdf"]


def test_plan_fixed_last_single_page():
    parts = plan_split("fixed", 9, "doc", every_n=4)
    assert names(parts) == ["doc_p1-4.pdf", "doc_p5-8.pdf", "doc_p9.pdf"]


def test_plan_burst_padding():
    parts = plan_split("burst", 12, "doc")
    assert names(parts)[0] == "doc_p01.pdf" and names(parts)[-1] == "doc_p12.pdf"
    assert len(parts) == 12
    assert plan_split("burst", 120, "doc")[6].name == "doc_p007.pdf"


@pytest.mark.parametrize(
    "mode, kwargs",
    [
        ("fixed", {"every_n": 10}),
        ("fixed", {"every_n": 50}),
        ("ranges", {"ranges": [(1, 10)]}),
        ("ranges", {"ranges": [(1, None)]}),
        ("extract", {"ranges": [(1, None)]}),
        ("extract", {"ranges": [(1, 5), (6, 10)]}),
    ],
)
def test_plan_nothing_to_split(mode, kwargs):
    assert error_code(plan_split, mode, 10, "doc", **kwargs) == "NOTHING_TO_SPLIT"


@pytest.mark.parametrize("text", ["11", "1-11", "11-"])
def test_plan_page_out_of_range(text):
    assert error_code(plan_split, "ranges", 10, "doc", ranges=parse_page_ranges(text)) == "PAGE_OUT_OF_RANGE"


def test_plan_too_many_outputs(monkeypatch):
    monkeypatch.setattr(pdf_split, "_MAX_OUTPUTS", 5)
    assert error_code(plan_split, "burst", 6, "doc") == "TOO_MANY_OUTPUTS"


# ── split_pdf ───────────────────────────────────────────────────────────────────

def test_split_ranges_contents_and_preservation():
    result = split_pdf("doc.pdf", make_pdf(10), "ranges", ranges=parse_page_ranges("1-3, 5, 8-"))
    assert result.media_type == "application/zip"
    assert result.filename == "doc_split.zip"
    assert (result.source_pages, result.output_count, result.output_pages) == (10, 3, 7)
    assert result.output_size == len(result.data)

    files = unzip(result.data)
    assert list(files) == ["doc_p01-03.pdf", "doc_p05.pdf", "doc_p08-10.pdf"]
    assert page_texts(files["doc_p01-03.pdf"]) == ["Page 1", "Page 2", "Page 3"]
    assert page_texts(files["doc_p05.pdf"]) == ["Page 5"]
    assert page_texts(files["doc_p08-10.pdf"]) == ["Page 8", "Page 9", "Page 10"]

    with fitz.open(stream=files["doc_p01-03.pdf"], filetype="pdf") as first:
        assert first[1].rotation == 90
        assert any(link.get("uri") == "https://example.com" for link in first[0].get_links())
        assert first.get_toc() == [[1, "Intro", 1], [2, "Details", 2]]
        assert first.metadata["title"] == "Test Title"
        assert first.metadata["author"] == "Test Author"


def test_split_toc_levels_normalised():
    # Part 6-10 contains only the level-2 "Deep" bookmark → must be promoted to level 1.
    result = split_pdf("doc.pdf", make_pdf(10), "ranges", ranges=parse_page_ranges("6-10"))
    with fitz.open(stream=result.data, filetype="pdf") as doc:
        assert doc.get_toc() == [[1, "Deep", 1]]


def test_split_single_pdf_output():
    result = split_pdf("doc.pdf", make_pdf(10), "ranges", ranges=parse_page_ranges("2-4"))
    assert result.media_type == "application/pdf"
    assert result.filename == "doc_p02-04.pdf"
    assert page_texts(result.data) == ["Page 2", "Page 3", "Page 4"]


def test_split_extract_document_order():
    result = split_pdf("doc.pdf", make_pdf(10), "extract", ranges=parse_page_ranges("8,2-3,3"))
    assert result.filename == "doc_extracted.pdf"
    assert page_texts(result.data) == ["Page 2", "Page 3", "Page 8"]


def test_split_fixed_and_burst():
    fixed = unzip(split_pdf("doc.pdf", make_pdf(10), "fixed", every_n=4).data)
    assert [len(page_texts(b)) for b in fixed.values()] == [4, 4, 2]

    burst = split_pdf("doc.pdf", make_pdf(12), "burst")
    files = unzip(burst.data)
    assert len(files) == 12
    assert page_texts(files["doc_p12.pdf"]) == ["Page 12"]


def test_split_owner_password_only_is_allowed():
    data = make_pdf(4, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="")
    result = split_pdf("doc.pdf", data, "burst")
    assert result.output_count == 4
    with fitz.open(stream=unzip(result.data)["doc_p1.pdf"], filetype="pdf") as part:
        assert not part.is_encrypted


def test_split_user_password_rejected():
    data = make_pdf(4, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")
    assert error_code(split_pdf, "doc.pdf", data, "burst") == "ENCRYPTED_PDF"


@pytest.mark.parametrize("data", [b"%PDF-1.4 garbage", b"%PDF"])
def test_split_corrupt(data):
    assert error_code(split_pdf, "doc.pdf", data, "burst") == "CORRUPT_PDF"


def test_split_truncated():
    data = make_pdf(10)
    # MuPDF repairs enough to open this, then fails while copying pages.
    assert error_code(split_pdf, "doc.pdf", data[: len(data) // 3], "burst") == "CORRUPT_PDF"


def test_endpoint_truncated_maps_to_422():
    data = make_pdf(10)
    res = post(data[: len(data) // 3], mode="burst")
    assert res.status_code == 422
    assert res.json()["detail"]["code"] == "CORRUPT_PDF"


def test_split_single_page():
    assert error_code(split_pdf, "doc.pdf", make_pdf(1), "burst") == "SINGLE_PAGE_PDF"


def test_split_too_many_pages(monkeypatch):
    monkeypatch.setattr(pdf_split, "_MAX_PAGES", 5)
    assert error_code(split_pdf, "doc.pdf", make_pdf(6), "burst") == "TOO_MANY_PAGES"


def test_split_output_too_large(monkeypatch):
    monkeypatch.setattr(pdf_split, "_MAX_OUTPUT_BYTES", 100)
    with pytest.raises(PdfSplitError) as exc_info:
        split_pdf("doc.pdf", make_pdf(4), "burst")
    assert exc_info.value.code == "OUTPUT_TOO_LARGE"
    assert exc_info.value.status_code == 413


# ── Endpoint ────────────────────────────────────────────────────────────────────

URL = "/api/v1/pdf-split/split"


def post(data: bytes, filename: str = "doc.pdf", content_type: str = "application/pdf", **form):
    return client.post(URL, files={"file": (filename, data, content_type)}, data=form)


def test_endpoint_zip_response():
    res = post(make_pdf(10), mode="ranges", ranges="1-3, 5, 8-")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/zip"
    assert res.headers["x-split-mode"] == "ranges"
    assert res.headers["x-split-source-pages"] == "10"
    assert res.headers["x-split-output-count"] == "3"
    assert res.headers["x-split-output-pages"] == "7"
    assert res.headers["x-split-output-size"] == str(len(res.content))
    assert unquote(res.headers["x-split-filename"]) == "doc_split.zip"
    assert list(unzip(res.content)) == ["doc_p01-03.pdf", "doc_p05.pdf", "doc_p08-10.pdf"]


def test_endpoint_single_pdf_response():
    res = post(make_pdf(10), mode="extract", ranges="8,2-3,3")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert unquote(res.headers["x-split-filename"]) == "doc_extracted.pdf"


def test_endpoint_fixed_and_burst():
    assert post(make_pdf(10), mode="fixed", every_n="4").headers["x-split-output-count"] == "3"
    assert post(make_pdf(5), mode="burst").headers["x-split-output-count"] == "5"


def test_endpoint_non_ascii_filename():
    res = post(make_pdf(4), filename="Résumé (final).PDF", mode="burst")
    assert res.status_code == 200
    assert unquote(res.headers["x-split-filename"]) == "Résumé (final)_split.zip"
    disposition = res.headers["content-disposition"]
    assert "filename*=UTF-8''R%C3%A9sum%C3%A9%20%28final%29_split.zip" in disposition
    assert 'filename="split.zip"' in disposition


def test_endpoint_ascii_filename_fallback():
    res = post(make_pdf(4), filename="plain.pdf", mode="ranges", ranges="2-3")
    assert 'filename="plain_p2-3.pdf"' in res.headers["content-disposition"]


@pytest.mark.parametrize(
    "kwargs, status, code",
    [
        ({"data": b"hello", "mode": "burst"}, 415, "NOT_A_PDF"),
        ({"content_type": "image/png", "mode": "burst"}, 415, "INVALID_CONTENT_TYPE"),
        ({"mode": "nope"}, 422, "INVALID_MODE"),
        ({}, 422, "INVALID_MODE"),
        ({"mode": "ranges"}, 422, "MISSING_RANGES"),
        ({"mode": "ranges", "ranges": "5-3"}, 422, "REVERSED_RANGE"),
        ({"mode": "ranges", "ranges": "11"}, 422, "PAGE_OUT_OF_RANGE"),
        ({"mode": "fixed"}, 422, "INVALID_CHUNK_SIZE"),
        ({"mode": "fixed", "every_n": "2.5"}, 422, "INVALID_CHUNK_SIZE"),
        ({"mode": "fixed", "every_n": "10"}, 422, "NOTHING_TO_SPLIT"),
    ],
)
def test_endpoint_errors(kwargs, status, code):
    data = kwargs.pop("data", None) or make_pdf(10)
    res = post(data, **kwargs)
    assert res.status_code == status
    assert res.json()["detail"]["code"] == code


def test_endpoint_file_too_large(monkeypatch):
    from app.api.v1.routers import pdf_split as router_module

    monkeypatch.setattr(router_module, "_MAX_FILE_BYTES", 100)
    res = post(make_pdf(4), mode="burst")
    assert res.status_code == 413
    assert res.json()["detail"]["code"] == "FILE_TOO_LARGE"


def test_endpoint_output_too_large_maps_to_413(monkeypatch):
    monkeypatch.setattr(pdf_split, "_MAX_OUTPUT_BYTES", 100)
    res = post(make_pdf(4), mode="burst")
    assert res.status_code == 413
    assert res.json()["detail"]["code"] == "OUTPUT_TOO_LARGE"


def test_endpoint_cors_exposes_split_headers():
    res = client.post(
        URL,
        files={"file": ("doc.pdf", make_pdf(4), "application/pdf")},
        data={"mode": "burst"},
        headers={"Origin": "http://localhost:3000"},
    )
    exposed = {h.strip().lower() for h in res.headers["access-control-expose-headers"].split(",")}
    for header in (
        "X-Split-Mode", "X-Split-Source-Pages", "X-Split-Output-Count", "X-Split-Output-Pages",
        "X-Split-Original-Size", "X-Split-Output-Size", "X-Split-Filename",
    ):
        assert header.lower() in exposed
