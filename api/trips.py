import json

import httpx
from pydantic import BaseModel, Field

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ..adapters.weather import forecast
from ..adapters.webpages import extract_urls
from ..planning.ai import AIServiceError, assist, model_enabled, prepare_advice
from ..planning.itinerary import collect_recommendations, route_recommendation
from ..planning.models import AssistantRequest, ScheduleUpdate, TripRequest
from ..planning.models import Place
from ..planning.supplement import supplement_advice
from ..planning.export_copy import ExportCopyRequest, polish_export_copy
from ..adapters.enrichment import enrich_places
from . import TripRepository

router = APIRouter(prefix="/api", tags=["旅行与行程"])


@router.get("/trips")
def list_trips(repo: TripRepository):
    return repo.list_saved()


@router.post("/trips", status_code=201)
async def create_trip(repo: TripRepository, request: TripRequest):
    result = await collect_recommendations(request)
    return repo.create(
        request.model_dump(mode="json"), result["candidates"], result["analysis"],
    )


@router.get("/trips/{trip_id}")
def get_trip(repo: TripRepository, trip_id: str):
    return repo.get(trip_id)


@router.put("/trips/{trip_id}/schedule")
def update_schedule(repo: TripRepository, trip_id: str, update: ScheduleUpdate):
    try:
        entries = [entry.model_dump(mode="json") for entry in update.entries]
        return repo.update_schedule(trip_id, update.revision, entries)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/trips/{trip_id}/assistant")
async def ask_assistant(repo: TripRepository, trip_id: str, request: AssistantRequest):
    trip = repo.get(trip_id)
    if not model_enabled(attachments=request.attachments):
        raise HTTPException(503, "请先在侧栏的 AI API 设置中配置服务。")
    collection, search, context = await prepare_advice(trip, request)
    try:
        result = await assist(trip, request, collection, search, context)
        result = await supplement_advice(trip, request, result, collection, repo)
    except AIServiceError as exc:
        raise HTTPException(502, str(exc)) from None
    if result is None:
        raise HTTPException(502, "AI 服务暂未返回有效回复，请检查 API 设置后重试。")
    return result


@router.post("/trips/{trip_id}/assistant/stream")
async def stream_assistant(repo: TripRepository, trip_id: str, request: AssistantRequest):
    trip = repo.get(trip_id)
    if not model_enabled(attachments=request.attachments):
        raise HTTPException(503, "请先在侧栏的 AI API 设置中配置服务。")

    async def events():
        def event(kind, data):
            return "data: " + json.dumps({"type": kind, **data}, ensure_ascii=False) + "\n\n"

        try:
            linked = bool(extract_urls(request.message))
            label = "正在读取已保存的行程资料"
            if request.external_search:
                label = ("正在读取网页正文与行程资料" if request.fetch_pages else "正在检查网页读取选项") if linked else "正在并行检索目的地资料与联网结果"
            yield event("progress", {"label": label})
            collection, search, context = await prepare_advice(trip, request)
            if search:
                yield event("progress", {"label": search["status"]})
            failed_page = linked and search is not None and not search.get("sources")
            yield event("progress", {"label": "正在整理网页读取状态" if failed_page else "正在结合行程整理建议"})
            result = await assist(trip, request, collection, search, context)
            if result and result.get('places') and request.enrich_places and request.external_search:
                yield event("progress", {"label": "正在补充地点位置、介绍、图片与参考价格"})
                result = await supplement_advice(trip, request, result, collection, repo)
            if result is None:
                yield event("error", {"message": "AI 服务暂未返回有效回复，请稍后重试。"})
            else:
                yield event("result", result)
        except AIServiceError as exc:
            yield event("error", {"message": str(exc)})
        except (httpx.HTTPError, ValueError, TypeError):
            yield event("error", {"message": "资料处理暂时失败，请稍后重试。"})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class RouteChoices(BaseModel):
    selected: list[str] = Field(default_factory=list, max_length=2)
    token: str | None = Field(default=None, max_length=64)


class EnrichRequest(BaseModel):
    places: list[Place] = Field(min_length=1, max_length=4)


@router.post("/trips/{trip_id}/export/copy")
async def export_copy(repo: TripRepository, trip_id: str, request: ExportCopyRequest):
    trip = repo.get(trip_id)
    try:
        return await polish_export_copy(trip, request)
    except AIServiceError as exc:
        raise HTTPException(502, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/trips/{trip_id}/places/enrich")
async def enrich_trip_places(repo: TripRepository, trip_id: str, request: EnrichRequest):
    trip = repo.get(trip_id)
    known = [*trip['candidates'], *(row['place'] for row in trip['schedule']['entries'])]
    places = await enrich_places(request.places, trip['request']['destination'], repository=repo, known_places=known)
    return {'places': [place.model_dump(mode='json') for place in places]}


@router.post("/trips/{trip_id}/route/recommend")
def recommend_route(repo: TripRepository, trip_id: str, choices: RouteChoices):
    trip = repo.get(trip_id)
    try:
        weather = forecast(trip["request"]["destination"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        weather = {}
    try:
        plan = route_recommendation(trip, choices.selected, weather)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if choices.token is None:
        return plan
    if choices.token != plan["token"]:
        raise HTTPException(409, "行程或天气已更新，请重新预览路线。")
    snapshot = {"revision": trip["revision"], "items": [e["place"] for e in plan["entries"]], "feedback": "按已添加地点推荐路线"}
    return repo.confirm(trip_id, snapshot, plan["route"], trip["schedule"]["revision"], plan["entries"])


@router.post("/trips/{trip_id}/save")
def save_trip(repo: TripRepository, trip_id: str):
    return repo.set_saved(trip_id)


@router.post("/trips/{trip_id}/favorite")
def favorite_trip(repo: TripRepository, trip_id: str):
    return repo.set_saved(trip_id, favorite=True)


@router.get("/trips/{trip_id}/versions")
def list_versions(repo: TripRepository, trip_id: str):
    return repo.versions(trip_id)


@router.get("/trips/{trip_id}/versions/{number}")
def get_version(repo: TripRepository, trip_id: str, number: int):
    return repo.version(trip_id, number)
