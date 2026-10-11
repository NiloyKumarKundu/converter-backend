from pydantic import BaseModel


class SplitErrorDetail(BaseModel):
    code: str
    message: str


class SplitErrorResponse(BaseModel):
    """Matches the actual error body: {"detail": {"code": ..., "message": ...}}."""
    detail: SplitErrorDetail


class SplitSuccessMetadata(BaseModel):
    """Returned as response headers X-Split-* — not a JSON body (body is binary PDF or ZIP)."""
    mode: str
    source_pages: int
    output_count: int
    output_pages: int
    original_size: int
    output_size: int
    filename: str
