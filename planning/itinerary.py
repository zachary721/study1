"""Rank recommendations and turn approved places into a priced itinerary."""

import hashlib
import json
import math
import re
from datetime import date, timedelta
from functools import lru_cache

from ..adapters.collection import collect
from .ai import invoke, model_enabled
from .models import Place, ScheduleEntry


async def collect_recommendations(request):
    collection = await collect(request)
    candidates, analysis = await recommend(request, collection.places)
    return {
        "candidates": [place.model_dump(mode="json") for place in candidates],
        "analysis": " · ".join(filter(None, [collection.label(), analysis])),
        "status": collection.status,
    }


def rules_rank(request, places):
    allowance = request.budget / request.people / max(2, request.days * 2)
    for place in places:
        rating = re.search(r"评分 ([0-5](?:\.\d+)?)/5", place.reason)
        cost_penalty = 18 if place.cost is not None and place.cost > allowance else 0
        preference_score = 8 * sum(p in place.reason or p in place.name for p in request.preferences)
        if "美食" in request.preferences and place.category == "餐厅":
            preference_score += 8
        place.score = max(0, min(100, 64 + preference_score + (round(float(rating[1])*3) if rating else 0) - cost_penalty))
        place.reason = place.reason.partition(" 偏好：")[0]
        if cost_penalty:
            place.reason = (place.reason + " · 高于参考单项预算。")[:600]
    return sorted(places, key=lambda place: -place.score)


async def recommend(request, places):
    if not places:
        return [], ""
    by_id = {place.id: place for place in places}
    ranked = await invoke(
        "rank_places",
        "按旅行偏好、时间、预算和已有评价对候选地点排序。只使用候选 ID。保留可加入行程的地点，优先兼顾景点、餐厅与活动。提供预估分钟。勿编造评价、价格或地理事实。",
        {"request": request.model_dump(mode="json"), "places": [
            {**p.model_dump(mode="json", exclude={"url", "evidence"}), "evidence": [
                {**record.model_dump(mode="json", exclude={"url"}), "text": record.text[:420]}
                for record in p.evidence[:6]
            ]} for p in places
        ]},
        {"places": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "score": {"type": "integer"}, "minutes": {"type": "integer"}},
            "required": ["id", "score", "minutes"]}}},
    )
    if ranked:
        try:
            selected = {}
            for entry in ranked["places"]:
                place = by_id.get(entry["id"])
                if place and place.id not in selected:
                    selected[place.id] = Place.model_validate({
                        **place.model_dump(), "score": entry["score"], "minutes": entry["minutes"],
                    })
            if selected:
                remaining = [place for place in places if place.id not in selected]
                return sorted(selected.values(), key=lambda place: -(place.score or 0)) + rules_rank(request, remaining), "AI 已分析候选项目"
        except (KeyError, ValueError, TypeError, AttributeError):
            pass
    return rules_rank(request, places), "规则推荐（AI 服务暂不可用）" if model_enabled() else "规则推荐"


def distance(a, b):
    if None in (a.lng, a.lat, b.lng, b.lat):
        return None
    lat1, lat2, dlat, dlng = map(math.radians, (a.lat, b.lat, b.lat-a.lat, b.lng-a.lng))
    arc = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlng/2)**2
    return 6371 * 2 * math.asin(math.sqrt(min(1, arc)))


def estimate_leg(a, b):
    km = distance(a, b)
    if km is None:
        return {"mode": "交通待定", "km": None, "minutes": None, "source": "缺少坐标", "cost": None, "path": []}
    walk = km <= 1.6
    return {
        "mode": "步行" if walk else "驾车 / 打车", "km": round(km, 2),
        "minutes": max(1, round(km / (4 if walk else 23) * 60 * 1.3 + (0 if walk else 6))),
        "source": "直线距离，时间为估算", "cost": 0 if walk else round(max(12, 5 + km * 3)), "path": [],
    }



def trip_entries(trip):
    entries = [ScheduleEntry.model_validate(row) for row in trip["schedule"]["entries"]]
    route = trip.get("route") or {}
    if route.get("schedule_based"):
        return entries
    manual = {entry.place.id for entry in entries}
    for day, itinerary in enumerate(route.get("days", [])):
        for i, stop in enumerate(itinerary["stops"]):
            if stop["id"] in manual:
                continue
            place = Place.model_validate(stop)
            match = re.search(r"(\d{2}):(\d{2})$", stop["time"])
            start = int(match[1])*60 + int(match[2]) if match else 540
            start = min(start, 1440 - place.minutes)
            entries.append(ScheduleEntry(id=f"legacy-{day}-{i}", place=place, day=day,
                                         start=start, end=start+place.minutes))
    return entries


def nearby_options(entries, candidates):
    ids = {e.place.id for e in entries}
    names = {e.place.name.strip() for e in entries}
    located = [e.place for e in entries if e.place.lat is not None and e.place.lng is not None]
    options = []
    for row in candidates:
        place = Place.model_validate(row)
        if place.id in ids or place.name.strip() in names or not any(
            r.origin == "live" and r.kind == "place" for r in place.evidence
        ):
            continue
        neighbors = [(km, point.name) for point in located if (km := distance(place, point)) is not None]
        if neighbors:
            km, anchor = min(neighbors)
            if km <= 2:
                options.append((km, anchor, place))
    result = []
    for km, anchor, place in sorted(options, key=lambda item: item[0]):
        if place.name.strip() not in names:
            result.append({"place": place.model_dump(mode="json"), "km": round(km, 2), "anchor": anchor})
            names.add(place.name.strip())
        if len(result) == 2:
            break
    return result


def exposure(place):
    description = place.name + " " + place.reason
    if any(word in description for word in ("室内", "博物馆", "美术馆", "展览馆", "剧院", "科技馆", "水族馆")):
        return -1
    if any(word in description for word in ("户外", "露天", "公园", "山峰", "登山", "海滩", "湿地", "徒步")):
        return 1
    return 0


def visit_windows(entry, day):
    if entry.place.event_start:
        return ((entry.start, entry.end, 0),) if day == entry.day else ()
    if entry.place.category == "餐厅":
        return ((690, 840, 1), (1050, 1290, 2))
    if entry.end - entry.start > 240:
        return ((510, 1320, 0),)
    return ((510, 720, 0), (810, 1050, 0), (1110, 1320, 0))


def arrange_day(stops, day, leg_between):
    """Find feasible times for an order, keeping early finishes per meal-window choice."""
    # The mask records whether lunch and dinner are occupied. For a given mask,
    # an earlier finish leaves at least as much room for all remaining stops.
    paths = {0: (0, ())}
    restaurant_count = 0
    previous = None
    for entry in stops:
        windows = visit_windows(entry, day)
        duration = entry.end - entry.start
        leg = leg_between(previous, entry)
        travel = 15 if leg["minutes"] is None else leg["minutes"]
        next_paths = {}
        for mask, (finish, starts) in paths.items():
            for low, high, meal in windows:
                start = max(low, finish + travel)
                end = start + duration
                if end > high:
                    continue
                used = mask | meal
                path = (end, starts + (start,))
                if used not in next_paths or path < next_paths[used]:
                    next_paths[used] = path
        if not next_paths:
            return None
        paths = next_paths
        if entry.place.category == "餐厅" and not entry.place.event_start:
            restaurant_count += 1
        previous = entry
    mask, (_, starts) = min(paths.items(), key=lambda item: (-item[0].bit_count(), item[1]))
    return starts, restaurant_count - mask.bit_count()


def timed_stops(stops, day, starts):
    return [entry.model_copy(update={"day": day, "start": start, "end": start + entry.end - entry.start})
            for entry, start in zip(stops, starts)]


def added_travel(new_legs, old_legs):
    def weight(leg):
        if leg["km"] is None:
            return 15 / 45
        return leg["km"] + leg["minutes"] / 45

    # A route through an unlocated stop cannot be credited as a shortcut.
    if any(leg["km"] is None for leg in new_legs):
        return sum(map(weight, new_legs))
    return sum(map(weight, new_legs)) - sum(map(weight, old_legs))


def improve_day(stops, day, repeated_meals, leg_between):
    """Try a bounded number of feasible reversals to eliminate backtracking."""
    for _ in range(2):
        best_delta = -1e-6
        best = None
        for first in range(len(stops) - 1):
            previous = stops[first-1] if first else None
            for last in range(first+1, len(stops)):
                following = stops[last+1] if last+1 < len(stops) else None
                old_legs = (leg_between(previous, stops[first]), leg_between(stops[last], following))
                new_legs = (leg_between(previous, stops[last]), leg_between(stops[first], following))
                if any(leg["km"] is None for leg in (*old_legs, *new_legs)):
                    continue
                delta = added_travel(new_legs, old_legs)
                if delta >= best_delta:
                    continue
                order = [*stops[:first], *reversed(stops[first:last+1]), *stops[last+1:]]
                result = arrange_day(order, day, leg_between)
                if result is not None and result[1] <= repeated_meals:
                    best_delta = delta
                    best = order, result
        if best is None:
            break
        order, (starts, repeated_meals) = best
        stops = timed_stops(order, day, starts)
    return stops


def route_recommendation(trip, selected, forecasts):
    entries = trip_entries(trip)
    if not entries:
        raise ValueError("请先在行程中添加至少一个地点。")
    options = nearby_options(entries, trip["candidates"])
    selected = set(selected)
    if selected - {o["place"]["id"] for o in options}:
        raise ValueError("附近推荐已更新，请重新打开路线推荐。")
    for option in options:
        place = Place.model_validate(option["place"])
        if place.id in selected:
            identifier = hashlib.sha256(("nearby:" + place.id).encode()).hexdigest()[:32]
            while any(e.id == identifier for e in entries):
                identifier = hashlib.sha256(identifier.encode()).hexdigest()[:32]
            entries.append(ScheduleEntry(id=identifier, place=place, day=0, start=0, end=place.minutes))
    if len(entries) > 150:
        raise ValueError("单次行程最多容纳 150 项安排。")
    request = trip["request"]
    dates = [(date.fromisoformat(request["start_date"])+timedelta(days=i)).isoformat() for i in range(request["days"])]
    days = [[] for _ in dates]
    forecasts = [forecasts.get(d, {}) for d in dates]
    wet = [bool(f.get("warnings") or f.get("alerts") or re.search("雨|雪|雷|沙尘|高温", f.get("condition") or "")) for f in forecasts]
    # Seed geographically distinct groups before filling their nearest available day.
    points = [e.place for e in entries if e.place.lat is not None and e.place.lng is not None]
    seeds = points[:1]
    while len(seeds) < min(len(points), len(days)):
        point = max(points, key=lambda p: min(distance(p, s) for s in seeds))
        if min(distance(point, s) for s in seeds) < 0.05:
            break
        seeds.append(point)
    clusters = [[] for _ in seeds]
    for point in points:
        group = min(range(len(seeds)), key=lambda i: distance(point, seeds[i]))
        clusters[group].append(exposure(point))
    order = sorted(range(len(seeds)), key=lambda i: sum(clusters[i])/len(clusters[i]), reverse=True)
    day_order = sorted(range(len(days)), key=lambda i: (wet[i], not bool(forecasts[i])))
    anchors = dict(zip(day_order, (seeds[i] for i in order)))
    places = {entry.id: entry.place for entry in entries}

    @lru_cache(maxsize=None)
    def cached_leg(first, second):
        return estimate_leg(places[first], places[second])

    def leg_between(first, second):
        return cached_leg(*sorted((first.id, second.id))) if first and second else {"km": 0, "minutes": 0}

    repeated_meals = [0] * len(days)
    for entry in sorted(entries, key=lambda e: (not bool(e.place.event_start), e.place.category != "餐厅", -(e.end-e.start))):
        best = None
        best_score = None
        for i, stops in enumerate(days):
            if not visit_windows(entry, i):
                continue
            km = distance(entry.place, anchors[i]) if i in anchors else None
            spatial = min(km, 120) if km is not None else (0 if not points else 4)
            weather_cost = 10 * exposure(entry.place) if wet[i] else 0
            day_cost = spatial + weather_cost + len(stops)*1.4
            for index in range(len(stops)+1):
                previous = stops[index-1] if index else None
                following = stops[index] if index < len(stops) else None
                travel = added_travel((leg_between(previous, entry), leg_between(entry, following)),
                                      (leg_between(previous, following),))
                order = [*stops[:index], entry, *stops[index:]]
                result = arrange_day(order, i, leg_between)
                if result is None:
                    continue
                starts, repeats = result
                score = (day_cost + travel + 12 * (repeats - repeated_meals[i]), abs(i-entry.day), starts[index], i)
                if best_score is None or score < best_score:
                    best_score = score
                    best = i, order, starts, repeats
        if best is None:
            raise ValueError(f"“{entry.place.name}”没有合适时段。请调整停留时长或当天安排后重试。")
        i, order, starts, repeats = best
        days[i] = timed_stops(order, i, starts)
        repeated_meals[i] = repeats
    rows, day_routes = [], []
    transport = 0
    for i, stops in enumerate(days):
        stops = improve_day(stops, i, repeated_meals[i], leg_between)
        rows.extend(e.model_dump(mode="json") for e in stops)
        legs = [dict(estimate_leg(a.place,b.place), from_id=a.place.id,to_id=b.place.id) for a,b in zip(stops,stops[1:])]
        transport += sum((leg["cost"] or 0)*math.ceil(request["people"]/4) for leg in legs)
        note = "已优先为室内项目寻找时段。" if wet[i] and any(exposure(e.place)<0 for e in stops) else ""
        day_routes.append({"date": dates[i], "weather": forecasts[i].get("condition"), "note": note,
                           "title": stops[0].place.name if stops else "自由活动", "legs": legs,
                           "stops": [dict(e.place.model_dump(mode="json"), time=f"{e.start//60:02}:{e.start%60:02}") for e in stops]})
    cost = round(sum(e.place.cost or 0 for e in entries)*request["people"],2)
    route = dict(days=day_routes, schedule_based=True, method="就近路线推荐", item_cost=cost, transport_cost=transport,
                 total=round(cost+transport,2), unknown_costs=sum(e.place.cost is None for e in entries))
    digest = json.dumps([trip["revision"], trip["schedule"]["revision"], rows, route], sort_keys=True)
    return dict(entries=rows, route=route, options=options, token=hashlib.sha256(digest.encode()).hexdigest())
