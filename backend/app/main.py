import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="Cosmic Backend API", description="Personal Backend-as-a-Service API", version="0.1.0")
origins = [x.strip() for x in os.getenv("FRONTEND_ORIGINS", "*").split(",") if x.strip()]
wildcard = origins == ["*"]
app.add_middleware(CORSMiddleware, allow_origins=["*"] if wildcard else origins, allow_credentials=not wildcard, allow_methods=["GET", "OPTIONS"], allow_headers=["*"])

@app.get("/")
async def root():
    return {"name": "Cosmic Backend", "status": "running", "version": app.version, "docs": "/docs"}

@app.get("/health")
async def health():
    return {"status": "ok", "service": "cosmic-backend-api", "version": app.version}
