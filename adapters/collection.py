"""Normalize platform records before passing them to the itinerary or AI."""
import asyncio
from datetime import datetime, timezone
from dataclasses import dataclass
from time import monotonic

from ..planning.models import Evidence, Place
from .common import normalized
from .ctrip import attractions, restaurants


@dataclass
class Collection:
    places: list[Place]
    materials: list[Evidence]
    status: dict[str, str]

    def label(self):
        statuses = " · ".join(f"{name} {status}" for name, status in self.status.items())
        return statuses if self.places else "暂无有效地点 · " + statuses


def compatible(a, b):
    if a.id == b.id:
        return True
    if normalized(a.name) != normalized(b.name) or a.category != b.category:
        return False
    if all(x is not None for x in (a.lng, a.lat, b.lng, b.lat)):
        return abs(a.lng - b.lng) < .002 and abs(a.lat - b.lat) < .002
    if a.address and b.address:
        first, second = normalized(a.address), normalized(b.address)
        return bool(first and second and (first in second or second in first))
    return False


def merge(places):
    output = []
    for place in places:
        place.evidence = [record for record in place.evidence if record.origin != "mock" and record.kind != "reference"]
        if not place.evidence:
            continue
        existing = next((item for item in output if compatible(item, place)), None)
        if existing is None:
            output.append(place)
            continue
        records = {item.id: item for item in existing.evidence}
        records.update({item.id: item for item in place.evidence})
        existing.evidence = list(records.values())[:40]
        if not existing.address:
            existing.address = place.address
        if existing.lng is None:
            existing.lng, existing.lat = place.lng, place.lat
        platforms = list(dict.fromkeys(item.platform for item in existing.evidence))
        existing.source = "、".join(platforms)
    return output


async def collect(request):
    places, status = [], {}
    period = int(monotonic() // 900)
    results = await asyncio.gather(*(asyncio.to_thread(fetch, request.destination, period)
                                     for fetch in (attractions, restaurants)), return_exceptions=True)
    for category, result in zip(("景点", "餐厅"), results):
        label = "携程" + category
        if isinstance(result, BaseException):
            status[label] = "暂时无法读取"
        else:
            places.extend(item.model_copy(deep=True) for item in result)
            status[label] = "已采集" if result else "暂无匹配"
    return Collection(merge(places), [], status)


async def collect_for_assistant(trip):
    """Reuse recently crawled evidence instead of crawling 100 listings per turn."""
    now = datetime.now(timezone.utc)
    places = []
    for data in trip["candidates"]:
        place = Place.model_validate(data)
        if any(r.origin == "live" and r.kind == "place" and
               -60 <= (now - r.collected_at.replace(tzinfo=r.collected_at.tzinfo or timezone.utc)).total_seconds() <= 900
               for r in place.evidence):
            places.append(place)
    if len(places) == len(trip["candidates"]) and places:
        return Collection(places, [], {"目的地资料": "复用15分钟内的采集记录"})
    from ..planning.models import TripRequest
    return await collect(TripRequest.model_validate(trip["request"]))
