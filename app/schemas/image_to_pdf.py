from pydantic import BaseModel


class ConvertErrorDetail(BaseModel):
    code: str
    message: str


class ConvertErrorResponse(BaseModel):
    success: bool = False
    error: ConvertErrorDetail
