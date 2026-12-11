"""Offline entity enrichment: identity, provenance, estimates and budgets."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from threading import Event, Lock
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from travelai.adapters import enrichment as module
from travelai.adapters.common import evidence
from travelai.planning.models import AssistantRequest, Place


class EnrichmentTests(unittest.TestCase):
    def setUp(self):
        config = patch.object(module, "search_configuration", return_value=("serper", ""))
        config.start()
        self.addCleanup(config.stop)
        reader = patch.object(module, "read_http", side_effect=AssertionError("Unexpected public HTTP"))
        reader.start()
        self.addCleanup(reader.stop)
        locations = patch('travelai.adapters.locations.locate_place', return_value=None)
        locations.start()
        self.addCleanup(locations.stop)
        environment = patch.dict(os.environ, {}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        module._GEOCODE_CACHE.clear()
        module._GEOCODE_LAST = 0

    @staticmethod
    def place(name="测试面包店", **kwargs):
        return Place(name=name, category="餐厅", external=True, **kwargs)

    @staticmethod
    def known(name="测试面包店", **kwargs):
        url = kwargs.pop("url", "https://you.ctrip.com/yougourmet/restdetail/hangzhou14/123.html")
        facts = {"address": "杭州市中山北路123号", "reason": "杭州 · 手工面包店", "source": "携程旅行",
                 "url": url, "evidence": [evidence("携程旅行", "place", "live", url=url, text="杭州 · 公开实体资料")]}
        facts.update(kwargs)
        return Place(name=name, category="餐厅", **facts)

    @staticmethod
    def html(node, extra=""):
        data = json.dumps(node, ensure_ascii=False).replace("<", "\\u003c")
        return '<html><head><title>公开商家详情</title><script type="application/ld+json">'+data+'</script></head><body>'+extra+'</body></html>'

    def test_old_models_remain_valid_and_opt_in_defaults_false(self):
        item = self.place()
        self.assertEqual(item.enrichment_status, "not_requested")
        self.assertEqual(item.price_kind, "unknown")
        self.assertIsNone(item.price_estimate_range)
        self.assertFalse(AssistantRequest(message="你好").enrich_places)
        self.assertFalse(AssistantRequest(message="你好", external_search=False, enrich_places=True).enrich_places)
        with self.assertRaises(ValidationError):
            self.place(price_estimate_range=[50, 10])

    def test_reuses_same_city_exact_entity_without_mutating_input(self):
        target = self.place(id="original")
        known = self.known(cost=35, lat=30.24, lng=120.14,
                           description="杭州市中山北路的手工面包店。", image="https://photos.example.org/bakery.jpg")
        result = asyncio.run(module.enrich_places([target], "杭州", known_places=[known]))[0]
        self.assertEqual(result.id, "original")
        self.assertEqual(result.cost, 35)
        self.assertEqual(result.coordinate_datum, "WGS84")
        self.assertEqual(result.enrichment_status, "complete")
        self.assertTrue(result.external)
        self.assertEqual(result.price_kind, "source")
        self.assertTrue(any("WGS84" in record.text for record in result.evidence))
        self.assertIsNone(target.lat)
        self.assertIsNone(target.cost)

    def test_public_location_fallback_without_map_key_cleans_address_and_preserves_source(self):
        target = self.place(address='资料显示位于杭州市中山北路123号，营业时间请核实。',cost=35)
        candidate = {'name':target.name,'address':'杭州市中山北路123号','lat':30.24,'lng':120.14,
                     'coordinate_datum':'WGS84','source':'携程旅行','url':'https://you.ctrip.com/sight/14/123.html',
                     'description':'手工面包店','image':'https://photos.example.org/bakery.jpg'}
        with patch('travelai.adapters.locations.locate_place',return_value=candidate) as locate:
            result = module._enrich_one(target,'杭州',[],('serper',''),monotonic()+5)
        self.assertEqual(locate.call_args.args[0].address,'杭州市中山北路123号')
        self.assertEqual(result.location_source,'携程旅行')
        self.assertEqual(result.coordinate_datum,'WGS84')
        self.assertEqual(result.lat,30.24)
        self.assertIsNone(target.lat)

    def test_new_address_from_detail_page_is_resolved_before_return(self):
        target = self.place(url='https://public.example.org/shop',cost=35)
        candidate = {'lat':30.24,'lng':120.14,'coordinate_datum':'WGS84','source':'高德地图',
                     'url':'https://uri.amap.com/marker?position=120.14,30.24'}
        with patch('travelai.adapters.locations.locate_place',side_effect=[None,candidate]) as locate, \
             patch.object(module,'_read_entity_page',return_value=({'address':'资料显示位于杭州市中山北路123号','description':'手工面包店'},str(target.url))):
            result = module._enrich_one(target,'杭州',[],('serper',''),monotonic()+5)
        self.assertEqual(locate.call_count,2)
        self.assertEqual(result.address,'杭州市中山北路123号')
        self.assertEqual(result.lat,30.24)

    def test_branch_and_cross_city_and_ambiguous_candidates_rejected(self):
        target = self.place()
        cases = [
            [self.known(name="测试面包店（西湖店）", lat=30.2, lng=120.1)],
            [self.known(address="上海市中山北路123号", reason="上海", lat=31.2, lng=121.4)],
            [self.known(address="杭州市中山北路123号", lat=30.2, lng=120.1),
             self.known(address="杭州市湖滨路456号", lat=30.3, lng=120.2)],
        ]
        for candidates in cases:
            with self.subTest(candidates=[p.name for p in candidates]):
                result = asyncio.run(module.enrich_places([target], "杭州", known_places=candidates))[0]
                self.assertIsNone(result.lat)
                self.assertEqual(result.address, "")

    def test_known_entity_page_precedes_original_roundup_for_missing_description(self):
        roundup = "https://public.example.org/bakery-guide"
        target = self.place(url=roundup)
        known = self.known(cost=35, lat=30.24, lng=120.14,
                           image="https://photos.example.org/bakery.jpg")
        canonical = str(known.url)

        def read(url, place, city, deadline, *, trusted_entity=False):
            if url == canonical:
                self.assertTrue(trusted_entity)
                return {"description": "杭州市中山北路的手工面包店。"}, url
            self.assertEqual(url, roundup)
            self.assertFalse(trusted_entity)
            return {}, url

        with patch.object(module, "_read_entity_page", side_effect=read) as reader:
            result = asyncio.run(module.enrich_places([target], "杭州", known_places=[known]))[0]
        self.assertEqual(reader.call_args_list[0].args[0], canonical)
        self.assertEqual(result.description, "杭州市中山北路的手工面包店。")
        self.assertEqual(result.enrichment_status, "complete")
        self.assertEqual(str(result.url), roundup)
        self.assertEqual(target.description, "")

    def test_address_disambiguates_equal_names_without_changing_identity(self):
        target = self.place(address="杭州市中山北路123号")
        a = self.known(lat=30.2, lng=120.1)
        b = self.known(address="杭州市湖滨路456号", lat=30.3, lng=120.2)
        match = module._known_match(target, "杭州", [a, b])
        self.assertIs(match, a)

    def test_unknown_coordinate_datum_is_not_relabelled_wgs84(self):
        target = self.place()
        known = self.known(source="导入资料", lat=30.2, lng=120.1)
        module._reuse(target, known)
        self.assertIsNone(target.lat)
        self.assertIsNone(target.coordinate_datum)

    def test_amap_known_coordinates_are_converted_before_reuse(self):
        from eviltransform import gcj2wgs
        target = self.place()
        known = self.known(source="高德地图", lat=30.2, lng=120.1)
        module._reuse(target, known)
        self.assertEqual((target.lat, target.lng), gcj2wgs(30.2, 120.1))
        self.assertEqual(target.coordinate_datum, "WGS84")

    def test_exact_jsonld_entity_supplies_only_its_photo_and_geo(self):
        node = {"@context": "https://schema.org", "@graph": [
            {"@type": "Bakery", "name": "另外面包店", "address": "杭州市湖滨路8号", "image": "https://photos.example.org/wrong.jpg"},
            {"@type": "Bakery", "name": "测试面包店", "address": {"addressLocality": "杭州市", "streetAddress": "中山北路123号"},
             "description": "手工烘焙的社区面包店。", "image": {"contentUrl": "/shop.jpg"},
             "geo": {"@type": "GeoCoordinates", "latitude": 30.24, "longitude": 120.14}, "priceRange": "人均 ¥35"}]}
        facts = module._extract_entity(self.html(node), "https://public.example.org/shop", self.place(), "杭州")
        self.assertEqual(facts["image"], "https://public.example.org/shop.jpg")
        self.assertEqual(facts["address"], "杭州市 中山北路123号")
        self.assertEqual(facts["cost"], 35)
        self.assertEqual(facts["coordinate_datum"], "WGS84")

    def test_schema_brand_city_branch_and_conflicting_address_do_not_match(self):
        base = {"@type": "Bakery", "name": "测试面包店", "address": "杭州市中山北路123号", "image": "https://photos.example.org/shop.jpg"}
        for update in ({"name": "测试面包店（西湖店）"}, {"address": "上海市中山北路123号"}):
            self.assertEqual(module._extract_entity(self.html({**base, **update}), "https://public.example.org/shop", self.place(), "杭州"), {})
        self.assertEqual(module._extract_entity(self.html(base), "https://public.example.org/shop",
                                                self.place(address="杭州市湖滨路456号"), "杭州"), {})

    def test_article_and_unrelated_og_image_are_not_shop_photos(self):
        article = {"@type": "Article", "name": "杭州面包店合集", "description": "测试面包店", "image": "https://photos.example.org/article.jpg"}
        self.assertEqual(module._extract_entity(self.html(article, '<h1>杭州面包店合集</h1>'), "https://public.example.org/guide", self.place(), "杭州"), {})
        bakery = {"@type": "Bakery", "name": "测试面包店", "address": "杭州市中山北路123号"}
        html = self.html(bakery, '<h1>杭州面包店合集</h1><meta property="og:image" content="https://photos.example.org/city.jpg">')
        self.assertNotIn("image", module._extract_entity(html, "https://public.example.org/guide", self.place(), "杭州"))

    def test_matching_dedicated_heading_can_use_og_image(self):
        node = {"@type": "Bakery", "name": "测试面包店", "address": "杭州市中山北路123号"}
        html = self.html(node, '<h1>测试面包店</h1><meta property="og:image" content="https://photos.example.org/shop.jpg">')
        facts = module._extract_entity(html, "https://public.example.org/shop", self.place(), "杭州")
        self.assertEqual(facts["image"], "https://photos.example.org/shop.jpg")

    def test_private_images_and_non_wgs84_coordinates_not_accepted(self):
        node = {"@type": "Bakery", "name": "测试面包店", "address": "杭州市中山北路123号", "image": "http://127.0.0.1/pic",
                "geo": {"@type": "GeoCoordinates", "latitude": 30.2, "longitude": 120.1, "datum": "GCJ02"}}
        facts = module._extract_entity(self.html(node), "https://public.example.org/shop", self.place(), "杭州")
        self.assertNotIn("image", facts)
        self.assertNotIn("lat", facts)

    def test_scripts_are_data_and_markup_in_description_is_text(self):
        node = {"@type": "Bakery", "name": "测试面包店", "address": "杭州市中山北路123号",
                "description": '<b>手工面包</b><script>not_executed()</script>', "image": "javascript:alert(1)"}
        facts = module._extract_entity(self.html(node), "https://public.example.org/shop", self.place(), "杭州")
        self.assertEqual(facts["description"], "手工面包")
        self.assertNotIn("image", facts)

    def test_captcha_title_is_not_treated_as_an_entity_page(self):
        node = {"@type": "Bakery", "name": "测试面包店", "address": "杭州市中山北路123号"}
        html = self.html(node).replace("公开商家详情", "安全验证")
        self.assertEqual(module._extract_entity(html, "https://public.example.org/shop", self.place(), "杭州"), {})

    def test_ctrip_hydration_requires_preconfirmed_identical_entity_url(self):
        node = {"props": {"pageProps": {"initialState": {"restaurantDetail": {
            "address": "杭州市中山北路123号", "introduction": "真实的面包店介绍。",
            "images": ["https://photos.example.org/bakery.jpg"], "baiduCoord": {"lat": 30.2, "lon": 120.1}}}}}}
        html = '<title>测试面包店</title><script id="__NEXT_DATA__">'+json.dumps(node)+'</script>'
        url = "https://you.ctrip.com/yougourmet/restdetail/hangzhou14/123.html"
        self.assertEqual(module._extract_entity(html, url, self.place(), "杭州"), {})
        facts = module._extract_entity(html, url, self.place(), "杭州", trusted_entity=True)
        self.assertEqual(facts["description"], "真实的面包店介绍。")
        self.assertEqual(facts["coordinate_datum"], "WGS84")

    def test_prices_need_correct_kind_not_menu_item_or_dollar_band(self):
        self.assertEqual(module._price("可颂价格 ¥18，咖啡 ¥25，$$$", "餐厅"), {})
        self.assertEqual(module._price("门票¥50", "餐厅"), {})
        self.assertEqual(module._price("人均¥50", "景点"), {})
        self.assertEqual(module._price("免费入园", "景点")["cost"], 0)
        facts = module._price("人均：50至70元", "餐厅")
        self.assertEqual(facts["price_estimate_range"], (50, 70))
        self.assertNotIn("cost", facts)
        self.assertEqual(facts["price_kind"], "estimated")

    def test_estimation_needs_three_same_city_same_subtype_sources(self):
        target = self.place()
        candidates = [self.known(name=f"样本{i}面包店", cost=price,
                      url=f"https://public.example.org/shop{i}") for i, price in enumerate((20, 30, 50))]
        candidates.append(self.known(name="绿茶餐厅", cost=100, reason="杭州 · 面包诱惑"))
        module._estimate_price(target, "杭州", candidates)
        self.assertEqual(target.cost, 30)
        self.assertEqual(target.price_estimate_range, (20, 50))
        self.assertEqual(target.price_kind, "estimated")
        self.assertIn("3个", target.price_basis)
        self.assertTrue(all(record.url for record in target.evidence))
        self.assertEqual(len(target.evidence), 3)
        other = self.place()
        module._estimate_price(other, "杭州", candidates[:2])
        self.assertIsNone(other.cost)

    def test_price_samples_cross_city_estimates_and_other_subtypes_rejected(self):
        candidates = [self.known(name="甲面包店", cost=30), self.known(name="乙面包店", cost=40),
                      self.known(name="丙咖啡馆", cost=80), self.known(name="丁面包店", cost=50, price_kind="estimated"),
                      self.known(name="戊面包店", cost=60, reason="上海", address="上海市湖滨路123号")]
        target = self.place()
        module._estimate_price(target, "杭州", candidates)
        self.assertIsNone(target.cost)

    def test_search_only_uses_configured_provider_and_exact_entity_title(self):
        source = evidence("联网搜索", "guide", "live", url="https://public.example.org/shop",
                          text="测试面包店 · 杭州中山北路的独立面包店，人均35元。")
        other = evidence("联网搜索", "guide", "live", url="https://public.example.org/branch",
                         text="测试面包店（西湖店） · 杭州人均90元。")
        with patch.object(module, "search_configuration", return_value=("deepseek", "fake-test-secret")), \
             patch.object(module, "_search_sources", return_value=[other, source]) as search, \
             patch.object(module, "_read_entity_page", return_value=({}, "https://public.example.org/shop")):
            result = asyncio.run(module.enrich_places([self.place()], "杭州"))[0]
        self.assertEqual(search.call_args.args[2], ("deepseek", "fake-test-secret"))
        self.assertEqual(result.cost, 35)
        self.assertIn("独立面包店", result.description)
        self.assertIsNone(result.lat)
        self.assertEqual(result.enrichment_status, "partial")

    def test_search_response_cache_is_partitioned_by_provider_and_credentials(self):
        module._search_cached.cache_clear()
        self.addCleanup(module._search_cached.cache_clear)
        seen = []

        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def raise_for_status(self):
                pass
            def iter_bytes(self):
                yield json.dumps({"results": [{"title": "测试面包店", "summary": "杭州的面包店", "url": "https://public.example.org/shop"}]}).encode()

        def stream(method, url, **kwargs):
            seen.append((method, url, kwargs))
            return Response()

        with patch.object(module.httpx, "stream", side_effect=stream):
            first = module._search_cached("杭州", "测试面包店", "deepseek", "fake-key-1", 1)
            second = module._search_cached("杭州", "测试面包店", "deepseek", "fake-key-1", 1)
            module._search_cached("杭州", "测试面包店", "deepseek", "fake-key-2", 1)
        self.assertEqual(first, second)
        self.assertEqual(len(seen), 2)
        self.assertTrue(all(row[1] == "https://api.deepseek.com/v1/tools/search" for row in seen))
        self.assertEqual(first[0].platform, "联网搜索")

    def test_bounded_safe_reader_checks_redirect_identity(self):
        response = {"url": "https://public.example.org/other", "headers": {"content-type": "text/html"}, "body": "<p>nothing</p>"}
        with patch.object(module, "read_http", return_value=response) as read, \
             patch.object(module, "_extract_entity", return_value={}) as extract:
            module._read_entity_page("https://public.example.org/shop", self.place(), "杭州", monotonic()+5, trusted_entity=True)
        self.assertLessEqual(read.call_args.kwargs["max_bytes"], 1000000)
        self.assertFalse(extract.call_args.kwargs["trusted_entity"])

    def test_geocoder_is_opt_in_and_never_queries_city_without_sourced_address(self):
        item = self.place(address="杭州")
        with patch.dict(os.environ, {"TRAVELAI_GEOCODER_URL": "https://geo.example.org/search"}), \
             patch.object(module, "read_http") as read:
            module._geocode(item, "杭州", monotonic()+1)
        read.assert_not_called()
        item.address = "杭州市中山北路123号"
        module._geocode(item, "杭州", monotonic()+1)

    def test_geocoder_exact_entity_and_street_get_wgs84_and_cache(self):
        item = self.place(address="杭州市中山北路123号")
        item.evidence = [evidence("联网搜索", "place", "live", url="https://public.example.org/shop", text="地址："+item.address)]
        row = {"name": item.name, "display_name": "测试面包店，杭州市中山北路123号", "class": "shop", "type": "bakery",
               "lat": "30.24", "lon": "120.14", "osm_type": "node", "osm_id": 1234,
               "address": {"city": "杭州市", "road": "中山北路", "house_number": "123号"}}
        with patch.dict(os.environ, {"TRAVELAI_GEOCODER_URL": "https://geo.example.org/search"}), \
             patch.object(module, "read_http", return_value={"body": json.dumps([row]).encode()}) as read:
            module._geocode(item, "杭州", monotonic()+5)
            other = item.model_copy(deep=True)
            other.lat = other.lng = None
            module._geocode(other, "杭州", monotonic()+5)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(other.coordinate_datum, "WGS84")
        self.assertTrue(any(str(r.url) == "https://www.openstreetmap.org/node/1234" and "WGS84" in r.text for r in other.evidence))

    def test_geocoder_does_not_substitute_a_city_center(self):
        item = self.place(address="杭州市中山北路123号")
        item.evidence = [evidence("联网搜索", "place", "live", url="https://public.example.org/shop", text=item.address)]
        row = {"name": "杭州", "class": "place", "type": "city", "display_name": "杭州市",
               "lat": 30.24, "lon": 120.14, "osm_type": "relation", "osm_id": 1234, "address": {"city": "杭州市"}}
        with patch.dict(os.environ, {"TRAVELAI_GEOCODER_URL": "https://geo.example.org/search"}), \
             patch.object(module, "read_http", return_value={"body": json.dumps([row]).encode()}):
            module._geocode(item, "杭州", monotonic()+3)
        self.assertIsNone(item.lat)

    def test_only_four_places_and_two_actual_workers_and_original_order(self):
        active = maximum = 0
        guard = Lock()
        processed = []

        def work(place, *args):
            nonlocal active, maximum
            with guard:
                active += 1
                maximum = max(maximum, active)
                processed.append(place.id)
            sleep(.02)
            with guard:
                active -= 1
            return module._finish(place)

        items = [self.place(id=f"id-{i}") for i in range(6)]
        with patch.object(module, "_enrich_one", side_effect=work):
            result = asyncio.run(module.enrich_places(items, "杭州"))
        self.assertEqual([item.id for item in result], [item.id for item in items])
        self.assertEqual(len(processed), 4)
        self.assertLessEqual(maximum, 2)
        self.assertEqual(result[4].enrichment_status, "not_requested")

    def test_total_deadline_returns_fast_and_keeps_local_reuse(self):
        release = Event()
        stopped = Event()

        def work(place, *args):
            release.wait(1)
            stopped.set()
            return place

        known = self.known(cost=35)
        started = monotonic()
        try:
            with patch.object(module, "TOTAL_SECONDS", .04), patch.object(module, "_enrich_one", side_effect=work):
                result = asyncio.run(module.enrich_places([self.place()], "杭州", known_places=[known]))[0]
            self.assertLess(monotonic()-started, .5)
            self.assertEqual(result.cost, 35)
            self.assertIn("时间预算", result.enrichment_message)
        finally:
            release.set()
            self.assertTrue(stopped.wait(1))

    def test_existing_cost_and_facts_are_never_overwritten(self):
        item = self.place(cost=80, description="用户已有介绍", lat=30.2, lng=120.1, image="https://photos.example.org/old.jpg")
        module._apply_facts(item, {"cost": 50, "price_kind": "source", "price_basis": "页面人均", "description": "新介绍",
                                  "lat": 30.3, "lng": 120.2, "image": "https://photos.example.org/new.jpg"}, "https://public.example.org/shop")
        self.assertEqual(item.cost, 80)
        self.assertEqual(item.description, "用户已有介绍")
        self.assertEqual(item.lat, 30.2)
        self.assertEqual(str(item.image), "https://photos.example.org/old.jpg")

    def test_verified_entity_price_supersedes_only_an_estimate(self):
        item = self.place(cost=50, price_kind="estimated", price_estimate_range=(30, 70), price_basis="同类样本")
        module._apply_facts(item, {"cost": 38, "price_kind": "source", "price_basis": "本店公开人均"}, "https://public.example.org/shop")
        self.assertEqual(item.cost, 38)
        self.assertEqual(item.price_kind, "source")
        self.assertIsNone(item.price_estimate_range)


if __name__ == "__main__":
    unittest.main()
