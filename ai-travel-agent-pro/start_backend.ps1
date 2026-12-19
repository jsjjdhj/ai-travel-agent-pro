$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\backend"

if (-not (Test-Path ".venv")) {
    Write-Host "[1/4] Creating Python virtual environment (.venv)..." -ForegroundColor Cyan
    python -m venv .venv
}

Write-Host "[2/4] Installing dependencies..." -ForegroundColor Cyan
& ".\.venv\Scripts\python.exe" -m pip install -r requirements.txt -q

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "[Notice] Created backend\.env from .env.example (you can fill DEEPSEEK_API_KEY in .env or in the frontend UI)." -ForegroundColor Yellow
}

Write-Host "[3/4] Seeding 3 demo trips (Chengdu / Kyoto / Qingdao) into SQLite..." -ForegroundColor Cyan
& ".\.venv\Scripts\python.exe" seed_demo.py

Write-Host "[4/4] Starting FastAPI server at http://127.0.0.1:8000 (Swagger: /docs)..." -ForegroundColor Green
& ".\.venv\Scripts\uvicorn.exe" main:app --reload --port 8000
