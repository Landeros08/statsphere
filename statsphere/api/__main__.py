import uvicorn

from statsphere.config import settings

if __name__ == "__main__":
    uvicorn.run("statsphere.api.app:app", host=settings.api_host, port=settings.api_port, log_level="info")
