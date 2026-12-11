"""Opt-in enrichment after a grounded assistant response."""
from ..adapters.enrichment import enrich_places
from .models import Place


async def supplement_advice(trip, request, answer, collection, repository=None):
    if not answer or not request.external_search or not getattr(request, 'enrich_places', False):
        return answer
    if not answer.get('places'):
        return answer
    originals = [Place.model_validate(row) for row in answer['places']]
    places = await enrich_places(originals, trip['request']['destination'],
                                 repository=repository,
                                 known_places=[*trip['candidates'], *collection.places])
    updated = {**answer, 'places': [place.model_dump(mode='json') for place in places]}
    count = sum(place.enrichment_status in {'complete', 'partial'} for place in places)
    updated['enrichment_status'] = f'已补充 {count} 个项目，未确认的信息保留待核实' if count else '暂未找到可确认的补充资料'
    return updated
