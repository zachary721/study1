"""Search, optional page reading, and provenance checks without external services.

Run with ``python -m unittest discover -s travelai/tests -v``.
Each test gets a disposable database and blocks unmocked HTTP calls.
"""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from travelai.adapters import search
from travelai.adapters.collection import Collection
from travelai.adapters.common import evidence
from travelai.api import local
from travelai.planning import ai
from travelai.planning.models import AssistantRequest
from travelai.repository import SQLiteTrips


class SearchWorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, {
            "TRAVELAI_DATABASE": str(Path(directory.name) / "trips.sqlite3"),
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.repo = SQLiteTrips()
        self.repo.initialize()
        search.expanded_search.cache_clear()
        self.addCleanup(search.expanded_search.cache_clear)
        for method in ("get", "post", "stream"):
            blocker = patch.object(httpx, method, side_effect=AssertionError("Unexpected external HTTP"))
            blocker.start()
            self.addCleanup(blocker.stop)
        self.trip = {
            "request": {"destination": "成都", "start_date": "2026-12-01", "days": 2,
                        "people": 2, "budget": 2000, "preferences": [], "notes": ""},
            "candidates": [], "schedule": {"entries": []},
        }

    @staticmethod
    def record(name, url="https://example.org/places/one", kind="guide"):
        return evidence("联网搜索", kind, "live", url=url, text=name)

    @staticmethod
    def response(url, data):
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    def test_selected_provider_is_used_exclusively(self):
        self.repo.save_setting("search_api_key", "serper-secret")
        self.repo.save_setting("deepseek_search_api_key", "deepseek-secret")
        for provider, secret in (("serper", "serper-secret"), ("deepseek", "deepseek-secret")):
            with self.subTest(provider=provider):
                self.repo.save_setting("search_provider", provider)
                self.assertEqual(search.search_configuration(self.repo), (provider, secret))
                if provider == "serper":
                    url = "https://google.serper.dev/search"
                    data = {"organic": [{"title": "蓝谷咖啡", "link": "https://example.org/cafe",
                                         "snippet": "成都咖啡馆介绍"}]}
                else:
                    url = "https://api.deepseek.com/v1/tools/search"
                    data = {"results": [{"title": "蓝谷咖啡", "url": "https://example.org/cafe",
                                         "summary": "成都咖啡馆介绍"}]}
                with patch.object(httpx, "post", return_value=self.response(url, data)) as post:
                    result = search.expanded_search("成都", "推荐咖啡馆", None, 1,
                                                    provider=provider, key=secret)
                self.assertEqual(post.call_count, 1)
                self.assertEqual(post.call_args.args[0], url)
                self.assertEqual(len(result["sources"]), 1)

    def test_deepseek_official_contract_limits_query_and_keeps_content_opt_in(self):
        url = "https://api.deepseek.com/v1/tools/search"
        question = "帮我找成都适合周末去的咖啡馆" * 15
        data = {"results": [{"title": "蓝谷咖啡", "url": "https://example.org/cafe",
                             "summary": "摘要证据", "content": "未经读取开关允许的完整正文"}]}
        with patch.object(httpx, "post", return_value=self.response(url, data)) as post:
            result = search.expanded_search("成都", question, None, 1,
                                            provider="deepseek", key="deepseek-secret")
        self.assertEqual(post.call_args.args[0], url)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer deepseek-secret")
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["query"], ("成都 " + question)[:128])
        self.assertEqual(body["ori_question"], question[:128])
        self.assertEqual(body["count"], 6)
        self.assertIs(body["need_content"], False)
        self.assertIn("摘要证据", result["sources"][0].text)
        self.assertNotIn("未经读取开关", result["sources"][0].text)

    def test_provider_failure_does_not_silently_switch_services(self):
        with patch.object(httpx, "post", side_effect=httpx.ConnectError("test unavailable")) as post:
            result = search.expanded_search("成都", "找咖啡馆", None, 2,
                                            provider="deepseek", key="deepseek-secret")
        self.assertEqual(post.call_count, 1)
        self.assertEqual(result["sources"], [])
        self.assertTrue(result["status"])

    def test_legacy_four_argument_search_uses_saved_configuration(self):
        self.repo.save_setting("search_provider", "serper")
        self.repo.save_setting("search_api_key", "serper-secret")
        url = "https://google.serper.dev/search"
        response = self.response(url, {"organic": []})
        with patch.object(httpx, "post", return_value=response) as post:
            result = search.expanded_search("成都", "推荐咖啡馆", None, 7)
        self.assertEqual(post.call_args.args[0], url)
        self.assertEqual(result["sources"], [])

    def test_explicit_url_with_reading_only_fetches_that_page(self):
        url = "https://example.org/travel/chengdu"
        page = self.record("正文中的蓝谷咖啡", url, "reference")
        with patch.object(search, "expanded_search") as web_search, patch.object(
            search, "read_pages", return_value={"sources": [page], "status": "已读取正文"}
        ) as read:
            result = search.search_for_trip(self.trip, "看看这个页面 " + url, 3,
                                          fetch_pages=True, crawler="scrapling", repository=self.repo)
        web_search.assert_not_called()
        read.assert_called_once()
        self.assertEqual(list(read.call_args.args[0]), [url])
        self.assertEqual(read.call_args.kwargs["engine"], "scrapling")
        self.assertTrue(any(item.id == page.id for item in result["sources"]))

    def test_explicit_url_without_reading_does_not_search_or_read(self):
        question = (
            "看看这两页 https://www.xiaohongshu.com/search_result_ai?keyword=bread&xsec_token=abc%3D%3D "
            "https://www.dianping.com/hangzhou/ch10/g117?from=share"
        )
        for crawler in ("auto", "crawl4ai", "scrapling"):
            with self.subTest(crawler=crawler), patch.object(
                search, "expanded_search"
            ) as web_search, patch.object(search, "read_pages") as read:
                result = search.search_for_trip(self.trip, question, 3, fetch_pages=False,
                                              crawler=crawler, repository=self.repo)
                web_search.assert_not_called()
                read.assert_not_called()
                self.assertEqual(result["places"], [])
                self.assertEqual(result["sources"], [])
                self.assertIn("开启网页抓取", result["status"])
                self.assertIn("本次未读取", result["status"])

    def test_plain_text_reads_only_first_two_results_with_auto_crawler(self):
        sources = [self.record("检索结果" + str(i), f"https://example.org/{i}") for i in range(4)]
        with patch.object(search, "expanded_search", return_value={
            "places": [], "sources": sources, "status": "已检索"
        }), patch.object(search, "read_pages", return_value={"sources": [], "status": "已读取"}) as read:
            search.search_for_trip(self.trip, "推荐咖啡馆", 4, fetch_pages=True,
                                   crawler="scrapling", repository=self.repo)
        read.assert_called_once()
        self.assertEqual([str(url) for url in read.call_args.args[0]],
                         [str(record.url) for record in sources[:2]])
        self.assertEqual(read.call_args.kwargs["engine"], "auto")

    def test_default_search_does_not_read_page_content(self):
        with patch.object(search, "expanded_search", return_value={
            "places": [], "sources": [], "status": "未找到"
        }), patch.object(search, "read_pages") as read:
            search.search_for_trip(self.trip, "推荐咖啡馆", 5, repository=self.repo)
        read.assert_not_called()
        request = AssistantRequest(message="推荐咖啡馆")
        self.assertFalse(request.fetch_pages)
        self.assertEqual(request.crawler, "auto")

    def test_external_search_disabled_skips_search_and_page_reading(self):
        request = AssistantRequest(message="推荐咖啡馆", external_search=False, fetch_pages=True)
        collection = Collection([], [], {})
        with patch.object(ai, "collect_for_assistant", new=AsyncMock(return_value=collection)) as collect, patch.object(
            ai, "assistant_context", new=AsyncMock(return_value=({}, {}))
        ) as context, patch.object(ai, "search_for_trip") as web_search, patch.object(search, "read_pages") as read:
            result = asyncio.run(ai.prepare_advice(self.trip, request))
        web_search.assert_not_called()
        read.assert_not_called()
        collect.assert_not_called()
        context.assert_not_called()
        self.assertEqual(result[0].places, [])
        self.assertEqual(result[2], ({}, {}))

    def test_settings_preserve_both_search_keys_without_disclosing_secrets(self):
        settings = ai.AISettingsInput(base_url="https://api.example.org/v1", model="test-model",
                                      api_key="model-secret", search_provider="deepseek",
                                      search_api_key="serper-secret", deepseek_search_api_key="deepseek-secret")
        response = local.update_ai_settings(self.repo, settings)
        data = json.loads(response.body)
        self.assertEqual(data["search_provider"], "deepseek")
        self.assertTrue(data["has_serper_key"])
        self.assertTrue(data["has_deepseek_search_key"])
        self.assertEqual(search.search_configuration(self.repo), ("deepseek", "deepseek-secret"))
        self.assertEqual(self.repo.setting("search_api_key"), "serper-secret")
        self.assertEqual(self.repo.setting("deepseek_search_api_key"), "deepseek-secret")
        changed = ai.AISettingsInput(base_url="https://api.example.org/v1", model="test-model",
                                     search_provider="serper")
        changed_data = json.loads(local.update_ai_settings(self.repo, changed).body)
        self.assertEqual(changed_data["search_provider"], "serper")
        self.assertEqual(search.search_configuration(self.repo), ("serper", "serper-secret"))
        self.assertEqual(self.repo.setting("deepseek_search_api_key"), "deepseek-secret")
        for secret in ("model-secret", "serper-secret", "deepseek-secret"):
            self.assertNotIn(secret, json.dumps([data, changed_data]))

    def test_search_settings_save_without_model_and_blank_keys_keep_both_credentials(self):
        self.assertIsNone(self.repo.ai_settings())
        self.assertEqual(ai.current_settings(self.repo)[0]["model"], "")
        settings = ai.AISettingsInput(search_provider="deepseek", search_api_key="serper-secret",
                                      deepseek_search_api_key="deepseek-secret")
        data = json.loads(local.update_ai_settings(self.repo, settings).body)
        self.assertIsNone(self.repo.ai_settings())
        self.assertEqual(data["model"], "")
        self.assertFalse(data["has_key"])
        self.assertEqual(data["search_provider"], "deepseek")
        self.assertTrue(data["has_serper_key"])
        self.assertTrue(data["has_deepseek_search_key"])

        # The search-only UI submits both password fields, including empty ones.
        changed = ai.AISettingsInput(search_provider="serper", search_api_key="",
                                     deepseek_search_api_key="")
        changed_data = json.loads(local.update_ai_settings(self.repo, changed).body)
        self.assertIsNone(self.repo.ai_settings())
        self.assertEqual(changed_data["search_provider"], "serper")
        self.assertEqual(self.repo.setting("search_api_key"), "serper-secret")
        self.assertEqual(self.repo.setting("deepseek_search_api_key"), "deepseek-secret")
        for secret in ("serper-secret", "deepseek-secret"):
            self.assertNotIn(secret, json.dumps([data, changed_data]))

    def test_model_settings_save_preserves_search_provider_and_both_credentials(self):
        self.repo.save_setting("search_provider", "deepseek")
        self.repo.save_setting("search_api_key", "serper-secret")
        self.repo.save_setting("deepseek_search_api_key", "deepseek-secret")
        settings = ai.AISettingsInput(base_url="https://api.example.org/v1", model="new-model",
                                      api_key="new-model-secret")
        data = json.loads(local.update_ai_settings(self.repo, settings).body)
        self.assertEqual(self.repo.ai_settings()["model"], "new-model")
        self.assertEqual(self.repo.setting("search_provider"), "deepseek")
        self.assertEqual(self.repo.setting("search_api_key"), "serper-secret")
        self.assertEqual(self.repo.setting("deepseek_search_api_key"), "deepseek-secret")
        self.assertEqual(data["search_provider"], "deepseek")
        self.assertEqual(data["search_key_source"], "dedicated")
        for secret in ("new-model-secret", "serper-secret", "deepseek-secret"):
            self.assertNotIn(secret, json.dumps(data))

    def test_public_search_key_sources_are_effective_and_never_disclose_credentials(self):
        cases = [
            {"name": "dedicated_overrides_official_model", "provider": "deepseek",
             "model_url": "https://api.deepseek.com/v1", "deepseek_key": "deepseek-secret",
             "source": "dedicated", "deepseek_source": "dedicated", "reuse": True},
            {"name": "official_model_key_is_reusable", "provider": "deepseek",
             "model_url": "https://api.deepseek.com/v1", "source": "model",
             "deepseek_source": "model", "reuse": True},
            {"name": "proxy_model_key_is_not_reusable", "provider": "deepseek",
             "model_url": "https://api.example.org/v1", "source": "missing",
             "deepseek_source": "missing", "reuse": False},
            {"name": "environment_dedicated_key", "provider": "deepseek",
             "environment": {"TRAVELAI_DEEPSEEK_SEARCH_KEY": "environment-search-secret"},
             "source": "dedicated", "deepseek_source": "dedicated", "reuse": False},
            {"name": "environment_official_model_key", "provider": "deepseek",
             "environment": {"TRAVELAI_AI_BASE_URL": "https://api.deepseek.com/v1",
                             "TRAVELAI_AI_KEY": "environment-model-secret", "TRAVELAI_AI_MODEL": "test-model"},
             "source": "model", "deepseek_source": "model", "reuse": True},
            {"name": "serper_independent_of_model_fallback", "provider": "serper",
             "model_url": "https://api.deepseek.com/v1", "serper_key": "serper-secret",
             "source": "dedicated", "deepseek_source": "model", "reuse": True},
            {"name": "missing_search_credentials", "provider": "serper",
             "source": "missing", "deepseek_source": "missing", "reuse": False},
        ]
        for case in cases:
            with self.subTest(case=case["name"]), patch.dict(os.environ, case.get("environment", {})):
                self.repo.reset_ai_settings()
                self.repo.save_setting("search_provider", case["provider"])
                self.repo.save_setting("search_api_key", case.get("serper_key", ""))
                self.repo.save_setting("deepseek_search_api_key", case.get("deepseek_key", ""))
                if "model_url" in case:
                    self.repo.save_ai_settings(case["model_url"], "test-model", "model-secret",
                                               fallback=ai.environment_settings())
                data = ai.public_settings(self.repo)
                self.assertEqual(data["search_key_source"], case["source"])
                self.assertEqual(data["deepseek_search_key_source"], case["deepseek_source"])
                self.assertIs(data["can_reuse_deepseek_model_key"], case["reuse"])
                self.assertIs(data["has_deepseek_search_key"], case["deepseek_source"] != "missing")
                self.assertEqual(data["has_search_key"], data["has_serper_key"])
                self.assertTrue({"api_key", "search_api_key", "deepseek_search_api_key"}.isdisjoint(data))
                for secret in ("model-secret", "serper-secret", "deepseek-secret",
                               "environment-search-secret", "environment-model-secret"):
                    self.assertNotIn(secret, json.dumps(data))

    def test_suggestion_can_use_page_reference_but_requires_its_named_source(self):
        page = self.record("正文介绍蓝谷咖啡，适合短暂休息。", kind="reference")
        result = {"reply": "可考虑蓝谷咖啡。", "place_ids": [], "suggestions": [
            {"name": "蓝谷咖啡", "reason": "正文提到可休息", "category": "餐厅", "source_id": page.id},
            {"name": "虚构咖啡", "reason": "没有证据", "category": "餐厅", "source_id": page.id},
            {"name": "无来源咖啡", "reason": "来源不存在", "category": "餐厅", "source_id": "missing"},
        ]}
        with patch.object(ai, "invoke", new=AsyncMock(return_value=result)) as invoke:
            answer = asyncio.run(ai.assist(self.trip, AssistantRequest(message="附近有哪些咖啡馆"),
                                          Collection([], [], {}),
                                          {"places": [], "sources": [page], "status": "已读取正文"}, ({}, {})))
        self.assertEqual([place["name"] for place in answer["places"]], ["蓝谷咖啡"])
        self.assertEqual(answer["places"][0]["evidence"][0]["kind"], "reference")
        self.assertEqual(answer["places"][0]["url"], str(page.url))
        self.assertIsNone(answer["places"][0]["cost"])
        self.assertIsNone(answer["places"][0]["lat"])
        self.assertIn("蓝谷咖啡", json.dumps(invoke.call_args.args[2], ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
