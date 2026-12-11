"""Manage local travel footprints and AI settings."""

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Literal

from ..planning.ai import AIModelInput, AISettingsInput, current_settings, environment_settings, public_settings
from ..planning.models import VisitInput
from ..repository import MissingAIModel
from ..adapters.search import expanded_search
from . import TripRepository


visits_router = APIRouter(prefix="/api", tags=["旅行足迹"])


@visits_router.get("/visits")
def list_visits(repo: TripRepository):
    return repo.visits()


@visits_router.post("/visits", status_code=201)
def add_visit(repo: TripRepository, visit: VisitInput):
    return repo.add_visit(visit)


@visits_router.get("/visits/lookup")
async def lookup_visit(repo: TripRepository, name: str = Query(min_length=2, max_length=120)):
    return [row for row in repo.visits() if name.strip() in row["name"]][:5]


@visits_router.delete("/visits/{visit_id}", status_code=204)
def delete_visit(repo: TripRepository, visit_id: str):
    if not repo.delete_visit(visit_id):
        raise HTTPException(404, "找不到这条足迹。")
    return Response(status_code=204)


settings_router = APIRouter(prefix="/api", tags=["AI 设置"])


class ReaderSessionInput(BaseModel):
    url: str | None = Field(default=None, max_length=2048)


@settings_router.get("/readers/sessions")
def get_reader_sessions():
    from ..adapters.reader_sessions import session_status
    return JSONResponse(session_status(), headers={"Cache-Control": "no-store"})


@settings_router.post("/readers/sessions/{platform}/open")
def open_reader_session(platform: Literal["xiaohongshu", "dianping"], request: ReaderSessionInput):
    from ..adapters.reader_sessions import open_session
    try:
        return JSONResponse(open_session(platform, request.url), headers={"Cache-Control": "no-store"})
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except (OSError, RuntimeError):
        raise HTTPException(503, "独立阅读窗口未能启动，请检查爬虫环境和浏览器安装。") from None


@settings_router.get("/settings/ai")
def get_ai_settings(repo: TripRepository):
    return JSONResponse(public_settings(repo), headers={"Cache-Control": "no-store"})


@settings_router.put("/settings/ai")
def update_ai_settings(repo: TripRepository, settings: AISettingsInput):
    try:
        settings.validate_search_keys()
        if {"base_url", "model", "api_key"} & settings.model_fields_set:
            current, _ = current_settings(repo)
            repo.save_ai_settings(*settings.normalized(current), fallback=environment_settings())
        if settings.search_api_key and settings.search_api_key.get_secret_value().strip():
            repo.save_setting("search_api_key", settings.search_api_key.get_secret_value().strip())
        if settings.deepseek_search_api_key and settings.deepseek_search_api_key.get_secret_value().strip():
            repo.save_setting("deepseek_search_api_key", settings.deepseek_search_api_key.get_secret_value().strip())
        if settings.search_provider is not None:
            repo.save_setting("search_provider", settings.search_provider)
        if settings.amap_web_key and settings.amap_web_key.get_secret_value().strip():
            repo.save_setting("amap_web_key", settings.amap_web_key.get_secret_value().strip())
        expanded_search.cache_clear()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return get_ai_settings(repo)


@settings_router.post("/settings/ai/models", status_code=201)
def create_ai_model(repo: TripRepository, settings: AIModelInput):
    try:
        repo.save_ai_model(*settings.normalized())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    expanded_search.cache_clear()
    return JSONResponse(public_settings(repo), status_code=201, headers={"Cache-Control": "no-store"})


@settings_router.put("/settings/ai/models/{model_id}")
def update_ai_model(repo: TripRepository, model_id: str, settings: AIModelInput):
    try:
        repo.save_ai_model(*settings.normalized(), model_id=model_id)
    except MissingAIModel:
        raise HTTPException(404, "找不到这项模型配置。") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    expanded_search.cache_clear()
    return get_ai_settings(repo)


@settings_router.delete("/settings/ai/models/{model_id}")
def delete_ai_model(repo: TripRepository, model_id: str):
    try:
        repo.delete_ai_model(model_id)
    except MissingAIModel:
        raise HTTPException(404, "找不到这项模型配置。") from None
    expanded_search.cache_clear()
    return get_ai_settings(repo)


@settings_router.put("/settings/ai/models/{model_id}/activate")
def activate_ai_model(repo: TripRepository, model_id: str):
    try:
        repo.activate_ai_model(model_id)
    except MissingAIModel:
        raise HTTPException(404, "找不到这项模型配置。") from None
    expanded_search.cache_clear()
    return get_ai_settings(repo)


@settings_router.delete("/settings/ai")
def reset_ai_settings(repo: TripRepository):
    repo.reset_ai_settings()
    repo.save_setting("search_api_key", "")
    repo.save_setting("deepseek_search_api_key", "")
    repo.save_setting("search_provider", "")
    repo.save_setting("amap_web_key", "")
    expanded_search.cache_clear()
    return get_ai_settings(repo)
