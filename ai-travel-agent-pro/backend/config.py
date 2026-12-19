# 环境变量与 DeepSeek 模型配置
from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except Exception:  # pragma: no cover
    load_dotenv = None  # type: ignore

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
FRONTEND_ASSETS_DIR = FRONTEND_DIR / "assets"
STATIC_DIR = BASE_DIR / "static"
IMG_CACHE_DIR = STATIC_DIR / "img_cache"

if load_dotenv is not None:
    load_dotenv(BASE_DIR / ".env")

IMG_CACHE_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.getenv("TRAVEL_DB_PATH", str(BASE_DIR / "travel_agent.db")))

DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")

CORS_ORIGINS = ["*"]

# 配图服务参数
IMAGE_REQUEST_TIMEOUT = 3.5
IMAGE_CONCURRENCY = 4
