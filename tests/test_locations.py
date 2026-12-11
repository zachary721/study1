"""Location parsing, provider provenance and durable map points; all HTTP mocked."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from eviltransform import gcj2wgs,bd2wgs
import httpx

from travelai.adapters import locations as module,enrichment
from travelai.api import explore,local
from travelai.planning.ai import AISettingsInput,public_settings
from travelai.planning.models import Place
from travelai.repository import SQLiteTrips,StaleSchedule


class LocationTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        env=patch.dict(os.environ,{'TRAVELAI_DATABASE':str(Path(directory.name)/'test.sqlite3')},clear=True);env.start();self.addCleanup(env.stop)
        self.repo=SQLiteTrips();self.repo.initialize();module.amap_candidates.cache_clear()
        for method in ('get','post','stream'):
            mock=patch.object(httpx,method,side_effect=AssertionError('Unexpected external HTTP'));mock.start();self.addCleanup(mock.stop)

    def place(self,**updates):
        return Place(id='coffee',name='测试咖啡（城头巷店）',category='餐厅',**updates)

    def trip(self):
        return self.repo.create({'destination':'杭州','start_date':'2026-12-31','days':2},[self.place().model_dump(mode='json')],'')

    def test_coordinate_datums_and_bounds(self):
        for datum,fn in [('GCJ02',gcj2wgs),('BD09',bd2wgs)]:
            result=module.point(30.25,120.15,datum)
            self.assertEqual((result['lat'],result['lng']),fn(30.25,120.15))
            self.assertEqual(result['coordinate_datum'],'WGS84')
        for lat,lng in [(float('nan'),120),(30,float('inf')),(91,120),(30,181),(0,0)]:
            with self.assertRaises(ValueError):module.point(lat,lng)

    def test_coordinates_and_map_shares_are_not_plain_door_numbers(self):
        self.assertEqual(module.coordinates_from_text('城头巷103-9号'),[])
        self.assertEqual(module.address_from_text('城头巷103-9号，满院绿植'),'城头巷103-9号')
        self.assertEqual(module.address_from_text('四维里2弄1号，桌椅在树下'),'四维里2弄1号')
        self.assertEqual(len(module.coordinates_from_text('48.850000,2.350000')),2)
        self.assertEqual(len(module.coordinates_from_text('30.250000,120.150000')),1)
        shared=module.coordinates_from_text('https://uri.amap.com/marker?position=120.150000,30.250000&name=coffee')[0]
        self.assertEqual((shared['lat'],shared['lng']),gcj2wgs(30.25,120.15))
        gps=module.coordinates_from_text('https://uri.amap.com/marker?position=120.150000,30.250000&coordinate=wgs84')[0]
        self.assertEqual((gps['lat'],gps['lng']),(30.25,120.15))
        osm=module.coordinates_from_text('https://www.openstreetmap.org/?mlat=30.250000&mlon=120.150000')[0]
        self.assertEqual((osm['lat'],osm['lng']),(30.25,120.15))

    def test_exact_branch_and_address_required_for_automatic_assignment(self):
        good={'name':'测试咖啡（城头巷店）','address':'杭州市城头巷103号','lat':30.25,'lng':120.15}
        self.assertEqual(module.exact_candidate(self.place(),[good]),good)
        self.assertIsNone(module.exact_candidate(self.place(),[good,{**good,'address':'杭州市其他路8号'}]))
        self.assertIsNone(module.exact_candidate(self.place(address='杭州市西湖路8号'),[good]))
        self.assertIsNone(module.exact_candidate(self.place(),[{**good,'name':'测试咖啡（西湖店）'}]))

    def test_amap_coordinates_are_converted_and_key_never_returned(self):
        response=httpx.Response(200,json={'status':'1','pois':[
            {'id':'B123','name':self.place().name,'location':'120.15,30.25','cityname':'杭州市','adname':'上城区','address':'城头巷103号','photos':[{'url':'https://images.example.org/shop.jpg'}]},
            {'id':'B456','name':self.place().name,'location':'121.4,31.2','cityname':'上海市'}]},request=httpx.Request('GET','https://restapi.amap.com/v3/place/text'))
        with patch.object(httpx,'get',return_value=response):rows=module.amap_candidates('杭州','测试咖啡','fixture-map-key',1)
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['lat'],rows[0]['lng']),gcj2wgs(30.25,120.15))
        self.assertNotIn('fixture-map-key',json.dumps(rows))
        self.assertIn('coordinate=gaode',rows[0]['url'])

    def test_lookup_local_never_uses_network_and_preserves_ambiguity(self):
        result=module.lookup_location('杭州','48.850000,2.350000',repository=self.repo,network=False)
        self.assertEqual(len(result['candidates']),2)
        result=module.lookup_location('杭州','杭州市城头巷103-9号',repository=self.repo,network=False)
        self.assertEqual(result['candidates'],[])
        self.assertIn('城头巷103-9号',result['address'])

    def test_missing_map_key_does_not_fabricate_coordinates_from_address(self):
        with patch.object(enrichment,'_search_sources',return_value=[]),patch.object(module,'_ctrip',return_value={'candidates':[],'message':''}):
            result=module.lookup_location('杭州','城头巷103-9号',repository=self.repo,network=True)
        self.assertEqual(result['candidates'],[])

    def test_map_key_is_independent_and_blank_edit_retains_it(self):
        local.update_ai_settings(self.repo,AISettingsInput(amap_web_key='fixture-map-key',search_provider='deepseek'))
        local.update_ai_settings(self.repo,AISettingsInput(amap_web_key=''))
        data=public_settings(self.repo)
        self.assertTrue(data['has_amap_key']);self.assertNotIn('fixture-map-key',json.dumps(data))
        self.assertEqual(self.repo.setting('search_provider'),'deepseek')
        self.assertEqual(self.repo.setting('amap_web_key'),'fixture-map-key')

    def test_enrichment_resolves_exact_map_entity_before_returning(self):
        original=self.place(cost=30,description='社区咖啡馆')
        candidate={'name':original.name,'lat':30.25,'lng':120.15,'coordinate_datum':'WGS84','address':'杭州市城头巷103号','source':'高德地图','url':'https://uri.amap.com/marker?position=120.15,30.25','image':'https://images.example.org/shop.jpg'}
        with patch.object(module,'locate_place',return_value=candidate):
            result=enrichment._enrich_one(original,'杭州',[],('serper',''),monotonic()+5,'fixture-map-key')
        self.assertEqual(result.lat,30.25);self.assertEqual(result.location_source,'高德地图')
        self.assertEqual(result.enrichment_status,'complete');self.assertIsNone(original.lat)

    def test_confirmed_position_persists_across_reload_without_altering_versions(self):
        trip=self.trip();identity=trip['id'];place=self.place().model_dump(mode='json')
        route={'days':[{'stops':[place],'legs':[{'from_id':'coffee','to_id':'next','km':1}]}]}
        with self.repo.connection() as db:
            db.execute('INSERT INTO version VALUES (?,1,?,?,?,?)',(identity,'2026-12-01','{}',json.dumps(route),'test'))
            db.execute('UPDATE trip SET revision=1 WHERE id=?',(identity,))
        self.repo.update_schedule(identity,0,[{'id':'entry','day':0,'start':600,'end':660,'place':place}])
        saved={'lat':30.25,'lng':120.15,'coordinate_datum':'WGS84','location_source':'地图选点','address':'城头巷103号'}
        self.repo.save_place_location(identity,'coffee',saved)
        refreshed=SQLiteTrips().get(identity)
        self.assertEqual(refreshed['schedule']['revision'],2)
        for item in [refreshed['candidates'][0],refreshed['route']['days'][0]['stops'][0],refreshed['schedule']['entries'][0]['place']]:
            self.assertEqual((item['lat'],item['lng']),(30.25,120.15))
        self.assertEqual(refreshed['route']['days'][0]['legs'],[])
        with self.repo.connection() as db:
            original=json.loads(db.execute('SELECT route FROM version WHERE trip_id=?',(identity,)).fetchone()[0])
        self.assertIsNone(original['days'][0]['stops'][0]['lat'])
        with self.assertRaises(StaleSchedule):self.repo.update_schedule(identity,1,[])

    def test_saving_new_custom_entry_also_saves_location_override(self):
        trip=self.trip();value=self.place(lat=30.3,lng=120.2,coordinate_datum='WGS84',location_source='粘贴坐标').model_dump(mode='json')
        self.repo.update_schedule(trip['id'],0,[{'id':'entry','day':0,'start':600,'end':660,'place':value}])
        self.assertEqual(self.repo.get(trip['id'])['candidates'][0]['lat'],30.3)

    def test_http_lookup_and_confirmation(self):
        trip=self.trip();app=FastAPI();app.state.trips=self.repo;app.include_router(explore.router)
        with TestClient(app) as client:
            result=client.post(f"/api/trips/{trip['id']}/places/lookup-location",json={'query':'纬度30.25，经度120.15'})
            self.assertEqual(result.status_code,200);self.assertEqual(result.json()['candidates'][0]['lat'],30.25)
            saved=client.post(f"/api/trips/{trip['id']}/places/location",json={'place_id':'coffee','lat':30.25,'lng':120.15,'source':'粘贴坐标','address':'资料显示位于上城区南复路59-1号，出发前请核实。'})
            self.assertEqual(saved.status_code,200)
            self.assertEqual(self.repo.get(trip['id'])['candidates'][0]['lng'],120.15)
            self.assertEqual(self.repo.get(trip['id'])['candidates'][0]['address'],'上城区南复路59-1号')
            self.assertEqual(client.post('/api/map/location/normalize',json={'lat':91,'lng':120}).status_code,422)
