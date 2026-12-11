"""Synthetic, anonymous page fixtures. Never contains real share/login tokens."""
import html
import json
import unittest
from unittest.mock import patch

from travelai.adapters.platform_pages import (
    MAX_HTML, classify_platform_page, extract_platform_page, platform_for_url,
)


NOTE = "0123456789abcdef01234567"
OTHER = "abcdef0123456789abcdef01"
XHS = f"https://www.xiaohongshu.com/explore/{NOTE}?xsec_token=fixture-only&xsec_source=pc_share"
SEARCH = "https://www.xiaohongshu.com/search_result_ai?keyword=%25E6%259D%25AD&source=unknown"
SHOP = "https://www.dianping.com/shop/123456?source=fixture"
LIST = "https://www.dianping.com/hangzhou/ch10/g117"


def document(body="", state=None, title="公开页"):
    serialized = json.dumps(state, ensure_ascii=False).replace("<", "\\u003c")
    state_script = "" if state is None else '<script>window.__INITIAL_STATE__='+serialized+";</script>"
    return f"<html><head><title>{title}</title></head><body>{body}{state_script}</body></html>"


def note_state(title="测试面包店", desc="可颂酥脆。", identity=NOTE):
    return {"note": {"noteDetailMap": {identity: {"note": {"noteId": identity, "title": title, "desc": desc}}}}}


def business(identity="123456", **extra):
    return {"@type": "Restaurant", "url": f"https://www.dianping.com/shop/{identity}",
            "name": "测试小店", "address": {"addressLocality": "测试市", "streetAddress": "示例路8号"}, **extra}


def ld_document(data, body=""):
    return document(body+f'<script type="application/ld+json">{json.dumps(data, ensure_ascii=False)}</script>')


class XiaohongshuPageTests(unittest.TestCase):
    def test_detail_identity_and_share_query_are_preserved(self):
        result = extract_platform_page(document(state=note_state()), XHS)
        self.assertEqual(result["url"], XHS)
        self.assertEqual(result["platform"], "小红书")
        self.assertEqual(result["entities"][0]["id"], NOTE)
        self.assertEqual(result["page_type"], "detail")
        self.assertEqual(result["entity_count"], 1)

    def test_short_real_note_is_not_rejected_by_generic_80_char_floor(self):
        result = extract_platform_page(document(state=note_state("小店", "可颂好吃")), XHS)
        self.assertIn("可颂好吃", result["text"])
        self.assertLess(len(result["text"]), 80)

    def test_login_overlay_does_not_discard_public_hydration(self):
        result = extract_platform_page(document('<div class="login-modal">请先登录</div>', note_state(), "扫码登录 - 小红书"), XHS)
        self.assertIn("测试面包店", result["text"])
        self.assertNotIn("请先登录", result["text"])

    def test_other_note_and_first_note_pointer_are_never_used(self):
        state = note_state(identity=OTHER)
        state["note"]["firstNoteId"] = OTHER
        self.assertIsNone(extract_platform_page(document(state=state), XHS))

    def test_conflicting_inner_note_id_is_refused(self):
        state = note_state()
        state["note"]["noteDetailMap"][NOTE]["note"]["noteId"] = OTHER
        self.assertIsNone(extract_platform_page(document(state=state), XHS))

    def test_empty_target_does_not_turn_recommendation_into_detail(self):
        state = note_state(identity=OTHER)
        state["note"]["noteDetailMap"][NOTE] = {"note": {}}
        self.assertIsNone(extract_platform_page(document(state=state), XHS))

    def test_undefined_is_replaced_only_outside_strings(self):
        raw = json.dumps(note_state(desc='字面 undefined 和引号 "undefined" 均保留'), ensure_ascii=False)
        raw = raw[:-1]+',"unused":undefined,"items":[undefined]} '
        result = extract_platform_page(document('<script>window.__INITIAL_STATE__='+raw+';window.other=1;</script>'), XHS)
        self.assertIn('字面 undefined 和引号 "undefined" 均保留', result["text"])

    def test_inert_framework_map_and_set_do_not_require_js_execution(self):
        raw = json.dumps(note_state(), ensure_ascii=False)[:-1]+',"unused":new Map([]),"selection":new Set([1]),"date":new Date("2020-01-01")}'
        result = extract_platform_page(document('<script>window.__INITIAL_STATE__='+raw+';</script>'), XHS)
        self.assertIn("可颂酥脆", result["text"])

    def test_json_parse_wrapper_and_html_escaping(self):
        raw = json.dumps(note_state("A &amp; B", "&lt;b&gt;可颂&lt;/b&gt; &quot;好吃&quot;"), ensure_ascii=False)
        wrapped = '<script>window.__INITIAL_STATE__=JSON.parse('+json.dumps(raw)+');</script>'
        result = extract_platform_page(document(wrapped), XHS)
        self.assertEqual(result["title"], "A & B")
        self.assertIn('可颂 "好吃"', result["text"].replace("\n", " "))
        self.assertNotIn("<b>", result["text"])

    def test_entity_escaped_json_document(self):
        raw = html.escape(json.dumps(note_state(), ensure_ascii=False), quote=True)
        result = extract_platform_page(document('<script>window.__INITIAL_STATE__='+raw+';</script>'), XHS)
        self.assertIsNotNone(result)

    def test_malicious_expressions_are_never_executed(self):
        payload = '<script>window.__INITIAL_STATE__={"note":__import__("os").system("forbidden")};</script>'
        with patch("builtins.eval", side_effect=AssertionError("eval is forbidden")), patch("builtins.exec", side_effect=AssertionError("exec is forbidden")):
            self.assertIsNone(extract_platform_page(document(payload), XHS))

    def test_embedded_xss_is_plain_text_not_markup(self):
        result = extract_platform_page(document(state=note_state("<img src=x onerror=alert(1)>真实小店", "<script>alert(2)</script>公开正文")), XHS)
        self.assertEqual(result["title"], "真实小店")
        self.assertIn("公开正文", result["text"])
        self.assertNotIn("onerror", result["text"])
        self.assertNotIn("alert", result["text"])

    def test_json_ld_must_match_requested_note(self):
        data = {"@type": "BlogPosting", "url": XHS, "headline": "公开标题", "articleBody": "公开正文"}
        self.assertIn("公开正文", extract_platform_page(ld_document(data), XHS)["text"])
        data["url"] = f"https://www.xiaohongshu.com/explore/{OTHER}"
        self.assertIsNone(extract_platform_page(ld_document(data), XHS))

    def test_json_ld_on_unrelated_host_cannot_bind_same_note_path(self):
        data = {"@type": "BlogPosting", "url": f"https://attacker.invalid/explore/{NOTE}", "headline": "其他来源", "articleBody": "不属于目标页"}
        self.assertIsNone(extract_platform_page(ld_document(data), XHS))

    def test_target_hydration_login_placeholder_is_not_real_note(self):
        self.assertIsNone(extract_platform_page(document(state=note_state("登录后查看完整笔记", "")), XHS))

    def test_search_value_variants_and_non_note_cards(self):
        feeds = [{"modelType": "hot_query", "id": "hotquery", "noteCard": {"displayTitle": "导航热词"}},
                 {"modelType": "live_v2", "id": "live123", "noteCard": {"displayTitle": "直播标题"}},
                 {"modelType": "note", "id": NOTE, "noteCard": {"displayTitle": "真实笔记标题"}}]
        for wrapper in (feeds, {"value": feeds}, {"_value": feeds}):
            with self.subTest(wrapper=type(wrapper).__name__):
                result = extract_platform_page(document(state={"search": {"feeds": wrapper}}), SEARCH)
                self.assertEqual(result["entity_count"], 1)
                self.assertEqual(result["page_type"], "list")
                self.assertEqual(result["url"], SEARCH)
                self.assertNotIn("导航热词", result["text"])

    def test_search_never_substitutes_home_feed(self):
        state = {"feed": {"feeds": {"_value": [{"id": NOTE, "noteCard": {"displayTitle": "首页推荐"}}]}}, "search": {"feeds": []}}
        self.assertIsNone(extract_platform_page(document(state=state), SEARCH))

    def test_note_cards_must_have_real_text(self):
        state = {"search": {"feeds": [{"id": NOTE, "modelType": "note", "noteCard": {"cover": {"url": "image"}}}]}}
        self.assertIsNone(extract_platform_page(document(state=state), SEARCH))

    def test_visible_dom_cards_accept_title_and_target_link(self):
        body = f'<section class="note-item"><a class="cover" href="/explore/{NOTE}?xsec_token=fixture-only"></a><a class="title"><span>一家实际店名</span></a></section>'
        result = extract_platform_page(document(body), SEARCH)
        self.assertEqual(result["entity_count"], 1)
        self.assertIn("一家实际店名", result["text"])
        self.assertTrue(result["entities"][0]["url"].endswith("?xsec_token=fixture-only"))

    def test_hidden_and_related_dom_cards_are_not_search_results(self):
        card = f'<section class="note-item"><a href="/explore/{NOTE}"></a><span class="title">不应出现</span></section>'
        for wrapper in ('<aside>{}</aside>', '<div hidden>{}</div>', '<div class="related">{}</div>'):
            self.assertIsNone(extract_platform_page(document(wrapper.format(card)), SEARCH))

    def test_navigation_and_copyright_shell_is_not_evidence(self):
        body = '<nav>发现 直播 发布 消息 创作中心</nav><footer>公司地址：示例路388号 电话：9500 备案版权</footer>'
        result = extract_platform_page(document(body, {"search": {"feeds": []}}, "杭州面包店 - 小红书搜索"), SEARCH)
        self.assertIsNone(result)
        self.assertEqual(classify_platform_page(document(body), SEARCH), "content_not_loaded")


class DianpingPageTests(unittest.TestCase):
    def test_business_schema_preserves_only_reported_fields(self):
        result = extract_platform_page(ld_document(business(aggregateRating={"ratingValue": 4.6}, priceRange="¥30–50", openingHours=["Mo-Su 09:00-18:00"])), SHOP)
        self.assertEqual(result["platform"], "大众点评")
        self.assertIn("示例路8号", result["text"])
        self.assertNotIn("满分", result["text"])
        self.assertNotIn("正在营业", result["text"])

    def test_recommended_business_schema_is_not_target(self):
        self.assertIsNone(extract_platform_page(ld_document({"@graph": [business("999999")]}), SHOP))

    def test_schema_name_alone_is_not_enough(self):
        self.assertIsNone(extract_platform_page(ld_document({"@type": "Restaurant", "url": SHOP, "name": "只知道名称"}), SHOP))

    def test_business_page_under_login_overlay(self):
        body = '<div class="login-modal">扫码登录</div><div id="basic-info"><h1 class="shop-name">实际商户<a>扫码优惠</a></h1><span itemprop="street-address">示例街1号</span></div>'
        result = extract_platform_page(document(body), SHOP)
        self.assertEqual(result["title"], "实际商户")
        self.assertNotIn("扫码优惠", result["text"])

    def test_list_shop_card_and_no_inferred_category(self):
        body = '<div class="shop-list"><ul><li><div class="txt"><div class="tit"><a href="/shop/123456"><h4>实际商户</h4></a></div><span class="mean-price">人均¥35</span><div class="tag-addr"><span class="tag">面馆</span><span class="addr">示例街8号</span></div></div></li></ul></div>'
        result = extract_platform_page(document(body, title="公开商户列表"), LIST)
        self.assertEqual(result["entity_count"], 1)
        self.assertIn("面馆", result["text"])
        self.assertNotIn("面包", result["text"])

    def test_list_requires_shop_link_not_general_navigation(self):
        body = '<div class="shop-list"><li><div class="tit"><a href="/hangzhou/ch10">美食频道</a></div></li></div>'
        self.assertIsNone(extract_platform_page(document(body), LIST))

    def test_item_list_jsonld_accepts_only_actual_shop_id(self):
        data = {"@type": "ItemList", "itemListElement": [{"@type": "ListItem", "item": business()}, {"@type": "WebSite", "name": "站点菜单"}]}
        result = extract_platform_page(ld_document(data), LIST)
        self.assertEqual(result["entity_count"], 1)

    def test_custom_font_unknown_numbers_are_not_guessed(self):
        body = '<div id="basic-info"><h1 class="shop-name">公开商户</h1><span id="avgPriceTitle">人均¥\ue001\ue002</span></div>'
        self.assertIsNone(extract_platform_page(document(body), SHOP))

    def test_real_short_business_fact_is_accepted(self):
        body = '<div id="basic-info"><h1 class="shop-name">小店</h1><span id="address">湖边1号</span></div>'
        self.assertIn("湖边1号", extract_platform_page(document(body), SHOP)["text"])

    def test_login_or_challenge_shell_is_rejected(self):
        login = document('<main>请先登录后查看</main>', title="大众点评登录")
        challenge = document('<main>身份核实</main>', title="验证中心")
        self.assertIsNone(extract_platform_page(login, LIST))
        self.assertIsNone(extract_platform_page(challenge, LIST))
        self.assertEqual(classify_platform_page(login, LIST), "login_required")
        self.assertEqual(classify_platform_page(challenge, LIST), "verification_required")

    def test_size_and_unrelated_host_are_refused(self):
        self.assertIsNone(extract_platform_page("x"*(MAX_HTML+1), SHOP))
        self.assertIsNone(extract_platform_page(ld_document(business()), "https://dianping.com.attacker.invalid/shop/123456"))
        self.assertIsNone(platform_for_url("https://www.dianping.com@attacker.invalid/shop/123456"))


if __name__ == "__main__":
    unittest.main()
