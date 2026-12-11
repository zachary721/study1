import asyncio
import re
from time import monotonic
from typing import Annotated
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from eviltransform import wgs2gcj
from pydantic import BaseModel, Field, HttpUrl

from ..adapters.ctrip import detail
from ..adapters.ctnews import news
from ..adapters.events import entertainment
from ..adapters.map_tiles import SOURCES, mainland_point
from ..adapters.weather import CITIES, forecast
from ..planning.itinerary import collect_recommendations
from ..planning.models import Place, TripRequest
from ..adapters.locations import clean_address, lookup_location, point
from . import TripRepository

router = APIRouter(prefix="/api", tags=["探索与采集"])


@router.get("/trips/{trip_id}/news")
async def trip_news(repo: TripRepository, trip_id: str):
    return await news(repo.get(trip_id)["request"]["destination"], images=True)


@router.get("/trips/{trip_id}/events")
def trip_events(repo: TripRepository, trip_id: str):
    return _trip_events_snapshot(repo, trip_id)


@router.post("/trips/{trip_id}/events/refresh")
def refresh_events(repo: TripRepository, trip_id: str):
    return _trip_events_snapshot(repo, trip_id, refresh=True)


def _failed_sources(status):
    return [name for name, value in status.items()
            if re.search(r"无法|失败|不可用|超时|error|fail|unavailable", value, re.I)]


def _trip_events_snapshot(repo, trip_id, *, refresh=False, observed_revision=None):
    previous = repo.events_snapshot(trip_id)
    if previous is not None and not refresh:
        return previous
    if observed_revision is None:
        observed_revision = previous["revision"] if previous else 0
    with repo.events_lock(trip_id):
        current = repo.events_snapshot(trip_id)
        if current is not None and (not refresh or current["revision"] != observed_revision):
            return current
        request = TripRequest.model_validate(repo.get(trip_id)["request"])
        try:
            result = entertainment(request, refresh=refresh)
            if not isinstance(result, dict) or not isinstance(result.get("items"), list) or not isinstance(result.get("status"), dict):
                raise ValueError("活动采集响应无效")
            items = [Place.model_validate(item).model_dump(mode="json") for item in result["items"]]
            status = {str(name): str(value) for name, value in result["status"].items()}
            failed = _failed_sources(status)
            if not items and (not status or len(failed) == len(status)):
                state = "failed"
            else:
                state = "partial" if failed else "success"
        except Exception:
            # Persist failure too: ordinary navigation must never create retries.
            items, status, failed, state = [], {"娱乐项目": "采集失败，请点击刷新重试"}, [], "failed"
        return repo.save_events_snapshot(trip_id, items, status, state, failed_sources=failed)


@router.get("/trips/{trip_id}/weather")
def trip_weather(repo: TripRepository, trip_id: str):
    request = repo.get(trip_id)["request"]
    try:
        return forecast(request["destination"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return {}


@router.get("/trips/{trip_id}/places/{place_id}/detail")
def trip_detail(repo: TripRepository, trip_id: str, place_id: str):
    trip = repo.get(trip_id)
    places = [*trip["candidates"], *(row["place"] for row in trip["schedule"]["entries"])]
    for day in (trip.get("route") or {}).get("days", []):
        places.extend(day["stops"])
    place = next((p for p in places if p["id"] == place_id and
                  any(r.get("origin") == "live" and r.get("platform") == "携程旅行" for r in p.get("evidence", []))), None)
    if place and re.fullmatch(r"https://you\.ctrip\.com/(?:sight|yougourmet/restdetail)/[a-zA-Z0-9]+/\d+\.html", place.get("url") or ""):
        try:
            return detail(place["url"], int(monotonic() // 86400))
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            pass
    return {}


@router.post("/trips/{trip_id}/sources/refresh")
async def refresh_sources(repo: TripRepository, trip_id: str):
    trip = repo.get(trip_id)
    request = TripRequest.model_validate(trip["request"])
    previous = repo.events_snapshot(trip_id)
    result, snapshot = await asyncio.gather(
        collect_recommendations(request),
        asyncio.to_thread(_trip_events_snapshot, repo, trip_id, refresh=True,
                          observed_revision=previous["revision"] if previous else 0),
        return_exceptions=True)
    if isinstance(snapshot, BaseException):
        raise snapshot
    if isinstance(result, BaseException):
        result = {"candidates": trip["candidates"], "analysis": trip["analysis"],
                  "status": {"景点与餐厅": "刷新失败，保留已保存资料"}, "refresh_failed": True}
    elif (not result["candidates"] and result.get("status")
          and len(_failed_sources(result["status"])) == len(result["status"])):
        result = {**result, "candidates": trip["candidates"], "analysis": trip["analysis"], "refresh_failed": True}
    else:
        repo.update_candidates(trip_id, result["candidates"], result["analysis"])
    return {**result, "events_snapshot": snapshot}


class MapPoints(BaseModel):
    destination: str = Field(max_length=60)
    points: list[tuple[Annotated[float, Field(ge=-90, le=90)], Annotated[float, Field(ge=-180, le=180)]]] = Field(max_length=600)


class LocationQuery(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    network: bool = False
    datum: Literal['WGS84', 'GCJ02', 'BD09'] = 'WGS84'
    name: str = Field(default='', max_length=120)


class LocationPoint(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    datum: Literal['WGS84', 'GCJ02', 'BD09'] = 'WGS84'


class PlaceLocation(LocationPoint):
    place_id: str = Field(min_length=1, max_length=120)
    address: str = Field(default='', max_length=400)
    source: str = Field(default='地图选点', max_length=100)
    url: HttpUrl | None = None


@router.post('/map/location/normalize')
def normalize_location(request: LocationPoint):
    try:
        return point(request.lat, request.lng, request.datum)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post('/trips/{trip_id}/places/lookup-location')
async def lookup_place_location(repo: TripRepository, trip_id: str, request: LocationQuery):
    trip = repo.get(trip_id)
    known = [*trip['candidates'], *(row['place'] for row in trip['schedule']['entries']),
             *(place for day in (trip.get('route') or {}).get('days', []) for place in day.get('stops', []))]
    try:
        return await asyncio.to_thread(lookup_location, trip['request']['destination'], request.query.strip(),
            repository=repo, known=[Place.model_validate(row) for row in known], network=request.network, datum=request.datum, name=request.name)
    except (ValueError, httpx.HTTPError, OSError):
        raise HTTPException(422, '暂未取得位置，请完善地址或直接在地图选点。') from None


@router.post('/trips/{trip_id}/places/location')
def save_place_location(repo: TripRepository, trip_id: str, request: PlaceLocation):
    try:
        result = {**point(request.lat, request.lng, request.datum), 'location_source':request.source}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if request.address.strip():
        result['address'] = clean_address(request.address)
    if request.url:
        result['location_url'] = str(request.url)
    return repo.save_place_location(trip_id, request.place_id, result)


@router.post("/map/coordinates")
def map_coordinates(view: MapPoints):
    # Domestic street tiles use GCJ-02. Keep itinerary and distance data in WGS84.
    domestic = mainland_point(*view.points[0]) if view.points else view.destination.removesuffix("市") in CITIES
    return {"domestic": domestic, "points": [wgs2gcj(lat, lng) for lat, lng in view.points] if domestic else view.points}


@router.get("/map/tiles/{source}/{z}/{x}/{y}")
def map_tile(request: Request, source: str, z: int, x: int, y: int):
    if source not in SOURCES or not (0 <= z <= 19 and 0 <= x < 2**z and 0 <= y < 2**z):
        raise HTTPException(404)
    tile = request.app.state.map_tiles.get(source, z, x, y)
    if tile is None:
        return Response(status_code=503, headers={"Cache-Control": "no-store"})
    image, detail, ttl = tile
    return Response(image, media_type="image/png", headers={
        "Cache-Control": f"private, max-age={ttl}" if ttl else "no-store",
        "X-Map-Detail": detail,
    })
