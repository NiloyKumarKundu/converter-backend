import uvicorn
from app.main import app  # noqa: F401 — exposes `app` for `fastapi dev main.py`
from app.core.config import settings

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.DEBUG,
    )
