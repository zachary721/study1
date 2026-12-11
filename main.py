from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import explore, local, trips
from .adapters.map_tiles import MapTiles
from .repository import MissingTrip, RouteRequired, SQLiteTrips, StaleReview, StaleSchedule

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")


@asynccontextmanager
async def lifespan(app):
    app.state.trips = SQLiteTrips()
    app.state.trips.initialize()
    with httpx.Client(timeout=4, headers={"User-Agent": "TravelAI/1.0 (local trip planner)"}) as client:
        app.state.map_tiles = MapTiles(app.state.trips.path.parent, client)
        yield


app = FastAPI(title="TravelAI", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
for router in (trips.router, explore.router, local.visits_router, local.settings_router):
    app.include_router(router)


@app.exception_handler(MissingTrip)
async def missing_trip(_, exc):
    return JSONResponse({"detail": "找不到此旅行或版本"}, status_code=404)


@app.exception_handler(StaleReview)
async def stale_review(_, exc):
    return JSONResponse({"detail": "此旅行已在另一处更新，请从历史记录重新打开后再编辑。"}, status_code=409)


@app.exception_handler(RouteRequired)
async def route_required(_, exc):
    return JSONResponse({"detail": "请先添加一项安排或生成路线。"}, status_code=409)


@app.exception_handler(StaleSchedule)
async def stale_schedule(_, exc):
    return JSONResponse({"detail": "行程已在另一处更新，请重新打开后再编辑。"}, status_code=409)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/about", include_in_schema=False)
def introduction():
    return FileResponse(ROOT / "static" / "intro" / "index.html")


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    if request.url.path.startswith("/api/settings/ai"):
        return JSONResponse({"detail": "设置格式无效，请检查输入。"}, status_code=422)
    return await request_validation_exception_handler(request, exc)
