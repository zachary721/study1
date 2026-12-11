"""Opt-in advice enrichment and serialized itinerary fields, without network."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from travelai.api import trips
from travelai.planning import supplement
from travelai.planning.models import AssistantRequest, Place, ScheduleUpdate


class SupplementTests(unittest.TestCase):
    def setUp(self):
        self.trip={'request':{'destination':'杭州'},'candidates':[],'schedule':{'entries':[]}}
        self.collection=MagicMock();self.collection.places=[]
        self.place=Place(id='fixture-poi',name='合成面包店',category='餐厅',external=True)
        self.answer={'reply':'合成建议','places':[self.place.model_dump(mode='json')],'sources':[]}

    def test_disabled_enrichment_never_calls_provider(self):
        request=AssistantRequest(message='推荐面包店',enrich_places=False)
        with patch.object(supplement,'enrich_places',new=AsyncMock()) as enrich:
            answer=asyncio.run(supplement.supplement_advice(self.trip,request,self.answer,self.collection))
        enrich.assert_not_awaited();self.assertIs(answer,self.answer)

    def test_offline_mode_disables_enrichment(self):
        request=AssistantRequest(message='推荐面包店',external_search=False,enrich_places=True)
        self.assertFalse(request.enrich_places)

    def test_enrichment_preserves_response_and_added_fields(self):
        enriched=self.place.model_copy(update={'description':'有来源的面包店介绍','lat':30.2,'lng':120.1,
            'coordinate_datum':'WGS84','enrichment_status':'partial','price_kind':'estimated',
            'cost':30,'price_estimate_range':(20,40),'price_basis':'同城三家面包店样本参考'})
        request=AssistantRequest(message='推荐面包店',enrich_places=True)
        with patch.object(supplement,'enrich_places',new=AsyncMock(return_value=[enriched])) as enrich:
            answer=asyncio.run(supplement.supplement_advice(self.trip,request,self.answer,self.collection))
        self.assertEqual(answer['reply'],self.answer['reply'])
        self.assertEqual(answer['places'][0]['lat'],30.2)
        self.assertEqual(answer['places'][0]['price_estimate_range'],[20,40])
        self.assertIn('1',answer['enrichment_status'])
        self.assertEqual(enrich.call_args.kwargs['known_places'],[])

    def test_scheduling_serializes_enrichment_without_losing_price_label(self):
        place=self.place.model_copy(update={'lat':30.2,'lng':120.1,'description':'来源介绍',
            'price_kind':'estimated','cost':30,'price_basis':'同类样本','price_estimate_range':(20,40)})
        update=ScheduleUpdate(revision=0,entries=[{'id':'entry-1','day':0,'start':600,'end':660,'place':place}])
        saved=update.model_dump(mode='json')['entries'][0]['place']
        self.assertEqual(saved['description'],'来源介绍')
        self.assertEqual(saved['price_kind'],'estimated')
        self.assertEqual(saved['price_estimate_range'],[20,40])

    def test_single_place_endpoint_passes_repository_and_known_schedule(self):
        repo=MagicMock();repo.get.return_value=self.trip
        with patch.object(trips,'enrich_places',new=AsyncMock(return_value=[self.place])) as enrich:
            response=asyncio.run(trips.enrich_trip_places(repo,'fixture-trip',trips.EnrichRequest(places=[self.place])))
        self.assertEqual(response['places'][0]['id'],'fixture-poi')
        self.assertIs(enrich.call_args.kwargs['repository'],repo)

    def test_stream_announces_enrichment_before_final_result(self):
        repo=MagicMock();repo.get.return_value=self.trip
        request=AssistantRequest(message='推荐面包店',enrich_places=True)
        async def collect():
            response=await trips.stream_assistant(repo,'fixture-trip',request)
            return [json.loads(packet.strip().removeprefix('data: ')) async for packet in response.body_iterator]
        with patch.object(trips,'model_enabled',return_value=True), patch.object(
            trips,'prepare_advice',new=AsyncMock(return_value=(self.collection,None,({},{})))), patch.object(
            trips,'assist',new=AsyncMock(return_value=self.answer)), patch.object(
            trips,'supplement_advice',new=AsyncMock(return_value={**self.answer,'enrichment_status':'已补充'})) as enrich:
            events=asyncio.run(collect())
        self.assertEqual(events[-1]['type'],'result')
        self.assertTrue(any(event.get('label','').startswith('正在补充') for event in events[:-1]))
        enrich.assert_awaited_once()


if __name__=='__main__':unittest.main()
