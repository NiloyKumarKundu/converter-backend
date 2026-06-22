from pydantic import BaseModel


class CompressErrorDetail(BaseModel):
    code: str
    message: str


class CompressErrorResponse(BaseModel):
    success: bool = False
    error: CompressErrorDetail


class CompressSuccessMetadata(BaseModel):
    """Returned as response headers X-Compress-* — not a JSON body (body is binary PDF)."""
    original_size: int
    output_size: int
    page_count: int
    target_reached: bool
