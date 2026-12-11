"""Precise, source-backed location resolution; no live network or user data."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

from eviltransform import bd2wgs,gcj2wgs
import httpx

from travelai.adapters import ctrip,ctrip_location,locations
from travelai.planning.models import Place
from travelai.repository import SQLiteTrips

REAL_CTRIP=locations._ctrip


class LocationResolutionTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory();self.addCleanup(directory.cleanup)
        env=patch.dict(os.environ,{'TRAVELAI_DATABASE':str(Path(directory.name)/'fixtures.sqlite3')},clear=True)
        env.start();self.addCleanup(env.stop)
        self.repo=SQLiteTrips();self.repo.initialize()
        locations.amap_candidates.cache_clear();locations.amap_geocode.cache_clear();ctrip_location.clear_cache()
        for method in ('get','post','stream'):
            guard=patch.object(httpx,method,side_effect=AssertionError('Unexpected public HTTP'))
            guard.start();self.addCleanup(guard.stop)
        fallback=patch.object(locations,'_ctrip',return_value={'candidates':[],'message':''})
        fallback.start();self.addCleanup(fallback.stop)

    @staticmethod
    def place(name='测试市场',**changes):
        return Place(name=name,category='景点',**changes)

    @staticmethod
    def row(name='测试市场',address='杭州市上城区南复路59-1号',**changes):
        return {'name':name,'address':address,'lat':30.2,'lng':120.1,'coordinate_datum':'WGS84',
                'source':'携程旅行','city':'杭州','url':'https://you.ctrip.com/sight/14/123.html',**changes}

    def test_narrative_prefixes_are_not_part_of_the_physical_address(self):
        for raw in ['资料显示位于上城区南复路59-1号','杭州陶瓷品市场 / 资料显示位于上城区南复路59-1号',
                    '公开资料标注位于上城区南复路59-1号，建议出发前核实。','**地址：** 上城区南复路59-1号',
                    '地址为上城区南复路59-1号']:
            with self.subTest(raw=raw):
                self.assertEqual(locations.clean_address(raw),'上城区南复路59-1号')
                self.assertEqual(locations.address_from_text(raw),'上城区南复路59-1号')

    def test_precise_address_comparison_keeps_house_and_subnumber(self):
        self.assertTrue(locations.addresses_match('南复路59-1号','浙江省杭州市上城区南复路59-1号'))
        self.assertFalse(locations.addresses_match('南复路59-1号','南复路59号'))
        self.assertFalse(locations.addresses_match('南复路59号','南复路159号'))
        self.assertFalse(locations.addresses_match('城头巷103-9号','城头巷103号'))
        self.assertEqual(locations.address_from_text('四维里2弄1号'),'四维里2弄1号')

    def test_clean_address_preserves_short_real_floor_and_entrance_suffixes(self):
        cases={'资料显示位于南复路59号七厅对面，营业时间08:00-17:00':'南复路59号七厅对面',
               '地址：城头巷103号2楼201室，建议提前预约':'城头巷103号2楼201室',
               '南复路59号1号楼2单元301室 推荐周末来':'南复路59号1号楼2单元301室',
               '南复路59号（北入口），出发前确认':'南复路59号（北入口）'}
        for raw,expected in cases.items():
            with self.subTest(raw=raw):self.assertEqual(locations.clean_address(raw),expected)

    def test_missing_map_key_advice_is_only_shown_after_online_lookup_without_results(self):
        online=locations.lookup_location('杭州','南复路59-1号',repository=self.repo,network=True)
        local=locations.lookup_location('杭州','南复路59-1号',repository=self.repo,network=False)
        self.assertIn('配置高德 Web 服务 Key',online['message'])
        self.assertNotIn('配置高德 Web 服务 Key',local['message'])

    def test_existing_known_point_resolves_an_address_query_without_network(self):
        known=self.place(address='杭州市上城区南复路59-1号',lat=30.2,lng=120.1,source='携程旅行')
        result=locations.lookup_location('杭州','资料显示位于上城区南复路59-1号',repository=self.repo,known=[known])
        self.assertEqual(len(result['candidates']),1)
        self.assertTrue(result['strong_match'])
        self.assertEqual(result['auto_select_index'],0)
        self.assertEqual(result['address'],'杭州市上城区南复路59-1号')

    def test_name_and_branch_and_address_are_matched_together(self):
        point=self.place('测试咖啡（南复路店）',address='杭州市南复路59-1号',lat=30.2,lng=120.1,source='携程旅行')
        result=locations.lookup_location('杭州','南复路59-1号',name='测试咖啡（另一店）',repository=self.repo,known=[point])
        self.assertEqual(result['candidates'],[])
        self.assertFalse(result['strong_match'])
        result=locations.lookup_location('杭州','南复路59-1号',name=point.name,repository=self.repo,known=[point])
        self.assertTrue(result['strong_match'])

    def test_two_known_same_names_at_distinct_points_preserve_choice(self):
        points=[self.place(lat=30.2,lng=120.1,source='携程旅行'),self.place(lat=30.3,lng=120.2,source='携程旅行')]
        result=locations.lookup_location('杭州','测试市场',repository=self.repo,known=points,network=True)
        self.assertEqual(len(result['candidates']),2)
        self.assertFalse(result['strong_match'])
        self.assertIsNone(result['auto_select_index'])

    def test_cross_city_known_point_is_rejected_even_with_matching_name(self):
        point=self.place(address='上海市南复路59-1号',lat=31.2,lng=121.1,source='携程旅行')
        result=locations.lookup_location('杭州','测试市场',repository=self.repo,known=[point])
        self.assertEqual(result['candidates'],[])

    def test_single_coordinate_auto_previews_but_two_orders_do_not(self):
        single=locations.lookup_location('杭州','纬度30.25，经度120.15',repository=self.repo)
        self.assertEqual(single['auto_select_index'],0)
        multiple=locations.lookup_location('杭州','48.850000,2.350000',repository=self.repo)
        self.assertIsNone(multiple['auto_select_index'])

    def test_door_level_amap_geocode_converts_gcj02_and_never_returns_key(self):
        body={'status':'1','geocodes':[{'formatted_address':'浙江省杭州市上城区南复路59-1号',
              'city':'杭州市','level':'门牌号','location':'120.15,30.25'}]}
        response=httpx.Response(200,json=body,request=httpx.Request('GET','https://restapi.amap.com/v3/geocode/geo'))
        with patch.object(httpx,'get',return_value=response) as get:
            rows=locations.amap_geocode('杭州','资料显示位于上城区南复路59-1号','fixture-map-key',1)
        self.assertEqual(get.call_args.args[0],'https://restapi.amap.com/v3/geocode/geo')
        self.assertEqual(get.call_args.kwargs['params']['address'],'上城区南复路59-1号')
        self.assertEqual((rows[0]['lat'],rows[0]['lng']),gcj2wgs(30.25,120.15))
        self.assertNotIn('fixture-map-key',json.dumps(rows))

    def test_geocode_rejects_city_road_center_conflicting_city_and_house(self):
        base={'formatted_address':'浙江省杭州市上城区南复路59-1号','city':'杭州市','level':'门牌号','location':'120.15,30.25'}
        bad=[{**base,'level':level} for level in ('城市','区县','道路','乡镇','村庄')]
        bad.extend([{**base,'formatted_address':'上海市南复路59-1号','city':'上海市'},
                    {**base,'formatted_address':'杭州市南复路59号'}])
        response=httpx.Response(200,json={'status':'1','geocodes':bad},request=httpx.Request('GET','https://restapi.amap.com/v3/geocode/geo'))
        with patch.object(httpx,'get',return_value=response):
            self.assertEqual(locations.amap_geocode('杭州','上城区南复路59-1号','fixture-map-key',1),[])

    def test_address_only_lookup_uses_geocode_and_auto_previews_unique_door(self):
        self.repo.save_setting('amap_web_key','fixture-map-key')
        row=self.row(name='杭州市南复路59-1号',source='高德地理编码',match_method='address',precision='门牌号')
        with patch.object(locations,'amap_geocode',return_value=[row]) as geocode,patch.object(locations,'amap_candidates') as poi:
            result=locations.lookup_location('杭州','资料显示位于上城区南复路59-1号',repository=self.repo,network=True)
        geocode.assert_called_once();poi.assert_not_called()
        self.assertTrue(result['strong_match'])

    def test_keyless_locate_place_reuses_known_point_before_any_http(self):
        known=self.place(address='杭州市南复路59-1号',lat=30.2,lng=120.1,coordinate_datum='WGS84',source='携程旅行')
        result=locations.locate_place(self.place(address='资料显示位于上城区南复路59-1号'),'杭州','',known=[known])
        self.assertEqual(result['lat'],30.2)

    def test_keyless_locate_place_consumes_only_one_strong_ctrip_match(self):
        with patch.object(locations,'_ctrip',return_value={'candidates':[self.row()],'message':''}) as fetch:
            result=locations.locate_place(self.place(address='上城区南复路59-1号'),'杭州','',deadline=monotonic()+2)
        self.assertEqual(result['source'],'携程旅行')
        self.assertLessEqual(fetch.call_args.args[-1],monotonic()+2)
        with patch.object(locations,'_ctrip',return_value={'candidates':[self.row(),self.row(lng=120.2)],'message':''}):
            self.assertIsNone(locations.locate_place(self.place(address='上城区南复路59-1号'),'杭州',''))

    def test_exhausted_deadline_makes_no_new_request(self):
        with patch.object(locations,'_ctrip') as fetch:
            self.assertIsNone(locations.locate_place(self.place(),'杭州','',deadline=monotonic()-1))
        fetch.assert_not_called()

    def test_ctrip_main_detail_declared_datums_are_normalized(self):
        for datum,convert in [('WGS84',lambda a,b:(a,b)),('GCJ02',gcj2wgs),('BD09',bd2wgs)]:
            state={'poiDetail':{'poiName':'测试市场','districtName':'杭州','address':'杭州市南复路59-1号',
                               'coordinate':{'coordinateType':datum,'latitude':30.25,'longitude':120.15}}}
            result=ctrip_location.detail_from_state(state,'https://you.ctrip.com/sight/14/123.html')
            self.assertEqual((result['lat'],result['lng']),convert(30.25,120.15))
            self.assertEqual(result['coordinate_datum'],'WGS84')

    def test_unlabelled_search_or_detail_coordinates_are_never_assumed(self):
        state={'poiDetail':{'poiName':'测试市场','districtName':'杭州','address':'杭州市南复路59-1号','lat':30.25,'lon':120.15}}
        self.assertNotIn('lat',ctrip_location.detail_from_state(state,'https://you.ctrip.com/sight/14/123.html'))
        for value in ({'coordinateType':'UNKNOWN','latitude':30.25,'longitude':120.15},
                      {'coordinateType':'WGS84','latitude':True,'longitude':120.15},
                      {'coordinateType':'WGS84','latitude':0,'longitude':0}):
            state['poiDetail']['coordinate']=value
            self.assertNotIn('lat',ctrip_location.detail_from_state(state,'https://you.ctrip.com/sight/14/123.html'))

    def test_ctrip_html_reads_all_next_scripts_and_only_target_main_entity(self):
        state={'poiDetail':{'poiName':'测试市场','districtName':'杭州','address':'杭州市南复路59-1号',
                           'coordinate':{'coordinateType':'WGS84','latitude':30.25,'longitude':120.15}}}
        html='<title>公开地点</title>'+''.join('<script id="__NEXT_DATA__">'+json.dumps({'props':{'pageProps':{'initialState':s}}})+'</script>' for s in ({'recommendations':[state]},state))
        result=ctrip_location._html_detail(html,'https://you.ctrip.com/sight/14/123.html')
        self.assertEqual(result['name'],'测试市场')
        self.assertEqual(result['lat'],30.25)

    def test_ctrip_search_rejects_hotel_and_wrong_branch_and_conflicting_house(self):
        rows=[{'word':'测试市场附近的酒店','url':'https://hotels.ctrip.com/list','districtName':'杭州'},
              {'word':'测试市场（另一分店）','url':'https://you.ctrip.com/sight/14/456.html','districtName':'杭州'},
              {'word':'测试市场','url':'https://you.ctrip.com/sight/14/123.html','districtName':'杭州'}]
        with patch.object(ctrip_location,'_search',return_value=rows),patch.object(ctrip_location,'_html_detail',return_value=self.row(address='杭州市南复路59号')) as detail, \
             patch.object(ctrip_location,'_request',return_value=b'html'):
            result=ctrip_location.candidates('杭州','测试市场','上城区南复路59-1号',deadline=monotonic()+3)
        self.assertEqual(result['candidates'],[])
        self.assertEqual(detail.call_count,1)

    def test_ctrip_search_and_successful_detail_are_cached(self):
        row={'word':'测试市场','url':'https://you.ctrip.com/sight/14/123.html','districtName':'杭州'}
        with patch.object(ctrip_location,'_search',return_value=[row]) as search,patch.object(ctrip_location,'_html_detail',return_value=self.row()) as detail, \
             patch.object(ctrip_location,'_request',return_value=b'html'):
            first=ctrip_location.candidates('杭州','测试市场',deadline=monotonic()+3)
            second=ctrip_location.candidates('杭州','测试市场',deadline=monotonic()+3)
        self.assertEqual(first,second);self.assertEqual(search.call_count,1);self.assertEqual(detail.call_count,1)

    def test_ctrip_failures_are_short_cached_not_retried_per_place(self):
        with patch.object(ctrip_location,'_search',side_effect=ValueError('source unavailable')) as search:
            first=ctrip_location.candidates('杭州','陌生市场',deadline=monotonic()+3)
            second=ctrip_location.candidates('杭州','陌生市场',deadline=monotonic()+3)
        self.assertEqual(first['candidates'],[]);self.assertEqual(second['candidates'],[])
        self.assertEqual(search.call_count,1)

    def test_missing_detail_none_is_cached_for_only_sixty_seconds(self):
        deadline=monotonic()+3
        with patch.object(ctrip_location,'monotonic',return_value=100),patch.object(ctrip_location,'_html_detail',return_value=None) as detail, \
             patch.object(ctrip_location,'_request',return_value=b'html'):
            ctrip_location._cached(('detail','fixture'),86400,deadline,lambda:ctrip_location._html_detail(b'html','fixture'))
        self.assertEqual(ctrip_location._CACHE[('detail','fixture')][0],160)

    def test_configured_provider_structured_entity_fallback_is_retained(self):
        from travelai.adapters import enrichment
        from travelai.adapters.common import evidence
        self.repo.save_setting('search_provider','deepseek')
        self.repo.save_setting('deepseek_search_api_key','fixture-search-key')
        record=evidence('联网搜索','guide','live',url='https://public.example.org/shop',text='测试市场 · 杭州南复路59-1号')
        facts={'lat':30.2,'lng':120.1,'coordinate_datum':'WGS84','address':'杭州市南复路59-1号'}
        with patch.object(enrichment,'_search_sources',return_value=[record]) as search,patch.object(enrichment,'_read_entity_page',return_value=(facts,str(record.url))):
            result=locations.lookup_location('杭州','上城区南复路59-1号',name='测试市场',repository=self.repo,network=True)
        self.assertEqual(search.call_args.args[2],('deepseek','fixture-search-key'))
        self.assertTrue(result['strong_match'])
        self.assertEqual(result['candidates'][0]['source'],'联网地点资料')

    def test_place_own_ctrip_url_is_read_before_search_even_when_not_in_known(self):
        target=self.place(url='https://you.ctrip.com/sight/14/123.html')
        with patch.object(locations,'_ctrip',REAL_CTRIP),patch.object(ctrip_location,'candidates',return_value={'candidates':[self.row()],'message':''}) as lookup:
            result=locations.locate_place(target,'杭州','',deadline=monotonic()+2)
        self.assertEqual(lookup.call_args.kwargs['known_urls'],[str(target.url)])
        self.assertEqual(result['lat'],30.2)

    def test_ctrip_known_url_precedes_search_and_disallows_other_hosts(self):
        url='https://you.ctrip.com/sight/14/123.html'
        with patch.object(ctrip_location,'_html_detail',return_value=self.row()) as detail,patch.object(ctrip_location,'_search') as search, \
             patch.object(ctrip_location,'_request',return_value=b'html'):
            result=ctrip_location.candidates('杭州','测试市场',known_urls=['http://127.0.0.1/private',url],deadline=monotonic()+3)
        self.assertEqual(len(result['candidates']),1);search.assert_not_called();self.assertEqual(detail.call_count,1)
        for invalid in ['https://you.ctrip.com.evil.example/sight/14/123.html','https://user@you.ctrip.com/sight/14/123.html','file:///etc/passwd']:
            self.assertIsNone(ctrip_location.detail_url(invalid))

    def test_ctrip_shopping_overview_verifies_id_and_keeps_missing_coordinates_explicit(self):
        data={'PoiOverviewInfo':{'PoiId':123,'PoiName':'测试市场','DistrictName':'杭州','PoiAddress':'杭州市南复路59-1号'}}
        with patch.object(ctrip_location,'_request',return_value=json.dumps(data).encode()) as request:
            row=ctrip_location._overview({'poiId':123,'productId':456},'https://you.ctrip.com/shopping/14/456.html',monotonic()+2)
        self.assertNotIn('lat',row)
        self.assertEqual(request.call_args.kwargs['body']['PoiId'],123)
        data['PoiOverviewInfo']['PoiId']=999
        with patch.object(ctrip_location,'_request',return_value=json.dumps(data).encode()):
            self.assertIsNone(ctrip_location._overview({'poiId':123,'productId':456},'https://you.ctrip.com/shopping/14/456.html',monotonic()+2))

    def test_ctrip_detail_existing_adapter_now_exposes_declared_coordinates(self):
        state={'poiDetail':{'poiName':'测试市场','coordinate':{'coordinateType':'WGS84','latitude':30.25,'longitude':120.15}}}
        ctrip.detail.cache_clear();self.addCleanup(ctrip.detail.cache_clear)
        with patch.object(ctrip,'state',return_value=state):
            row=ctrip.detail('https://you.ctrip.com/sight/14/123.html',1)
        self.assertEqual((row['lat'],row['lng']),(30.25,120.15))
        self.assertEqual(row['coordinate_datum'],'WGS84')


if __name__=='__main__':unittest.main()
