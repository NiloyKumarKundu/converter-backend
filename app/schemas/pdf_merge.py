from pydantic import BaseModel


class MergeErrorDetail(BaseModel):
    code: str
    message: str


class MergeErrorResponse(BaseModel):
    success: bool = False
    error: MergeErrorDetail


class MergeSuccessMetadata(BaseModel):
    """Returned as response headers X-Merge-* — not a JSON body (body is binary PDF)."""
    file_count: int
    total_pages: int
    file_name: str
