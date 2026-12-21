# FastAPI 路由注册、CORS 配置、静态文件/入口
from __future__ import annotations

from typing import Optional
from urllib.parse import quote

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

import config
from agents import orchestrator
from database import db
from schemas import (
    PlaceQuestionRequest,
    PlaceQuestionResponse,
    RefineRequest,
    TripDetail,
    TripRequest,
    TripSummary,
    UserProfile,
    UserProfileUpdate,
)
from services.exporter import export_ics, export_markdown

app = FastAPI(title="AI Travel Agent Pro API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

config.IMG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)), name="static")
if config.FRONTEND_ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=str(config.FRONTEND_ASSETS_DIR)), name="assets")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/profile", response_model=UserProfile)
def get_profile():
    return db.get_profile()


@app.put("/api/profile", response_model=UserProfile)
def update_profile(patch: UserProfileUpdate):
    return db.update_profile(patch)


@app.get("/api/trips", response_model=list[TripSummary])
def list_trips():
    return db.list_trips()


@app.post("/api/trips/generate")
def generate_trip(
    req: TripRequest,
    x_deepseek_api_key: Optional[str] = Header(default=None, alias="X-DeepSeek-API-Key"),
):
    return StreamingResponse(
        orchestrator.generate_trip_stream(req, x_deepseek_api_key),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/trips/{trip_id}", response_model=TripDetail)
def get_trip(trip_id: str):
    detail = db.get_trip(trip_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="行程不存在")
    return detail


@app.delete("/api/trips/{trip_id}")
def delete_trip(trip_id: str):
    if not db.delete_trip(trip_id):
        raise HTTPException(status_code=404, detail="行程不存在")
    return {"ok": True, "trip_id": trip_id}


@app.post("/api/trips/{trip_id}/refine")
def refine_trip(
    trip_id: str,
    body: RefineRequest,
    x_deepseek_api_key: Optional[str] = Header(default=None, alias="X-DeepSeek-API-Key"),
):
    return StreamingResponse(
        orchestrator.refine_trip_stream(trip_id, body.message, x_deepseek_api_key),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/trips/{trip_id}/place-qa", response_model=PlaceQuestionResponse)
async def ask_place_question(
    trip_id: str,
    body: PlaceQuestionRequest,
    x_deepseek_api_key: Optional[str] = Header(default=None, alias="X-DeepSeek-API-Key"),
):
    """针对某一站地点的只读咨询：只回答细节，不修改行程、不生成版本。

    与 `/refine` 完全解耦；问答记录写入独立的 place_qa_messages 表。
    """
    try:
        return await orchestrator.ask_place_question(trip_id, body, x_deepseek_api_key)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"地点咨询暂时不可用：{exc}")


@app.post("/api/trips/{trip_id}/rollback/{version_num}")
def rollback_version(trip_id: str, version_num: int):
    detail = db.get_trip(trip_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="行程不存在")
    target = next((v for v in detail.versions if v.version_num == version_num), None)
    if target is None or target.itinerary is None:
        raise HTTPException(status_code=404, detail=f"版本 v{version_num} 不存在")
    updated = db.set_current_version(trip_id, version_num)
    if updated is None:
        raise HTTPException(status_code=404, detail="版本回退失败")
    return {
        "trip_id": trip_id,
        "current_version": updated.current_version,
        "itinerary": updated.itinerary,
    }


@app.get("/api/trips/{trip_id}/export")
def export_trip(trip_id: str, fmt: str = Query(default="ics", alias="format")):
    detail = db.get_trip(trip_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="行程不存在")
    fmt = (fmt or "ics").lower()
    safe_title = (detail.itinerary.trip_title or "itinerary").replace("/", "_").replace("\\", "_")
    if fmt == "ics":
        content = export_ics(detail.itinerary)
        media_type = "text/calendar; charset=utf-8"
        filename = f"{safe_title}.ics"
    elif fmt == "md":
        content = export_markdown(detail)
        media_type = "text/markdown; charset=utf-8"
        filename = f"{safe_title}.md"
    else:
        raise HTTPException(status_code=400, detail="不支持的导出格式，仅支持 ics 或 md")
    encoded = quote(filename)
    headers = {
        "Content-Disposition": f"attachment; filename=\"itinerary.{fmt}\"; filename*=UTF-8''{encoded}",
    }
    return Response(content=content, media_type=media_type, headers=headers)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
