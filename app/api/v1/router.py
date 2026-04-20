from fastapi import APIRouter
from app.api.v1.routers import health, image_to_pdf, pdf_merge

api_router = APIRouter()

api_router.include_router(health.router, tags=["health"])
api_router.include_router(pdf_merge.router, prefix="/pdf-merge", tags=["pdf-merge"])
api_router.include_router(image_to_pdf.router, prefix="/image-to-pdf", tags=["image-to-pdf"])
