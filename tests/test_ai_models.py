"""Multiple model profiles and routing, with disposable SQLite and mock HTTP."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import httpx
from PIL import Image
from pydantic import ValidationError

from travelai.api import local, trips
from travelai.adapters.collection import Collection
from travelai.planning import ai
from travelai.planning.models import PromptAttachment
from travelai.repository import MissingAIModel, SQLiteTrips


REAL_ASYNC_CLIENT = httpx.AsyncClient


class AIModelTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="travelai-model-tests-")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)/"models.sqlite3"
        environment = patch.dict(os.environ, {"TRAVELAI_DATABASE": str(self.path)}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.repo = SQLiteTrips()
        self.repo.initialize()
        for method in ("get", "post", "stream"):
            blocker = patch.object(httpx, method, side_effect=AssertionError("Unexpected external HTTP"))
            blocker.start()
            self.addCleanup(blocker.stop)

    def profile(self, name="测试文字模型", kind="text", *, model="text-one", base="https://text.example.org/v1", key="fixture-text-key"):
        return self.repo.save_ai_model(name, kind, base, model, key)

    @staticmethod
    def input(name="测试文字模型", kind="text", *, model="text-one", base="https://text.example.org/v1", key="fixture-text-key"):
        return ai.AIModelInput(name=name, kind=kind, base_url=base, model=model, api_key=key)

    @staticmethod
    def data(response):
        return json.loads(response.body)

    def test_legacy_record_is_migrated_lazily_once_without_losing_key(self):
        with self.repo.connection() as db:
            db.execute("INSERT INTO ai_settings VALUES (1, ?, ?, ?)", ("https://legacy.example.org/v1", "legacy-model", "fixture-legacy-key"))
        first = ai.public_settings(self.repo)
        second = ai.public_settings(self.repo)
        self.assertEqual(first["models"], second["models"])
        self.assertEqual(len(first["models"]), 1)
        self.assertEqual(first["models"][0]["kind"], "text")
        self.assertEqual(first["active_text_model_id"], first["models"][0]["id"])
        self.assertIsNone(first["active_image_model_id"])
        self.assertEqual(self.repo.ai_settings()["api_key"], "fixture-legacy-key")
        self.assertNotIn("fixture-legacy-key", json.dumps(first))

    def test_initialize_upgrades_an_existing_old_schema_without_reading_user_data(self):
        old = self.path.with_name("old.sqlite3")
        with closing(sqlite3.connect(old)) as db:
            with db:
                db.execute("CREATE TABLE ai_settings (id INTEGER PRIMARY KEY, base_url TEXT, model TEXT, api_key TEXT)")
                db.execute("INSERT INTO ai_settings VALUES (1, 'https://legacy.example.org/v1', 'old-model', 'fixture-old-key')")
        repo = SQLiteTrips()
        repo.path = old
        repo.initialize()
        self.assertEqual(len(repo.ai_model_state()["models"]), 1)
        self.assertEqual(repo.ai_settings()["api_key"], "fixture-old-key")

    def test_concurrent_legacy_reads_create_one_model_only(self):
        with self.repo.connection() as db:
            db.execute("INSERT INTO ai_settings VALUES (1, 'https://legacy.example.org/v1', 'old-model', 'fixture-old-key')")
        with ThreadPoolExecutor(max_workers=4) as pool:
            states = list(pool.map(lambda _: self.repo.ai_model_state(), range(8)))
        self.assertTrue(all(len(state["models"]) == 1 for state in states))
        self.assertEqual(len({state["active_text_model_id"] for state in states}), 1)

    def test_first_profile_of_each_kind_activates_independently(self):
        text1 = self.profile()
        text2 = self.profile(name="备用文字", model="text-two")
        image = self.profile("图片理解", "image", model="vision-one", base="https://vision.example.org/v1", key="fixture-image-key")
        state = self.repo.ai_model_state()
        self.assertEqual(state["active_text_model_id"], text1)
        self.assertEqual(state["active_image_model_id"], image)
        self.assertEqual(len(state["models"]), 3)
        self.repo.activate_ai_model(text2)
        self.assertEqual(self.repo.ai_settings()["model"], "text-two")
        self.assertEqual(self.repo.ai_model_state()["active_image_model_id"], image)

    def test_new_ids_are_server_generated_and_public_inventory_has_no_credentials(self):
        identity = self.profile()
        self.assertEqual(len(identity), 32)
        row = self.repo.ai_model_state()["models"][0]
        self.assertEqual(set(row), {"id", "name", "kind", "base_url", "model", "has_key"})
        self.assertTrue(row["has_key"])
        self.assertNotIn("fixture-text-key", json.dumps(ai.public_settings(self.repo)))

    def test_edit_blank_key_preserves_only_same_normalized_base(self):
        identity = self.profile()
        payload = self.input(name="新名称", model="text-two", base="https://text.example.org/v1/", key="")
        self.repo.save_ai_model(*payload.normalized(), model_id=identity)
        self.assertEqual(self.repo.ai_settings()["api_key"], "fixture-text-key")
        self.assertEqual(self.repo.ai_settings()["model"], "text-two")
        with self.assertRaises(ValueError):
            self.repo.save_ai_model("新服务", "text", "https://other.example.org/v1", "new-model", "", model_id=identity)
        self.assertEqual(self.repo.ai_settings()["base_url"], "https://text.example.org/v1")
        self.repo.save_ai_model("新服务", "text", "https://other.example.org/v1", "new-model", "fixture-new-key", model_id=identity)
        self.assertEqual(self.repo.ai_settings()["api_key"], "fixture-new-key")

    def test_create_requires_its_own_key_does_not_borrow_another_profiles_key(self):
        self.profile()
        with self.assertRaises(ValueError):
            self.profile("不借用密钥", key="")
        self.assertEqual(len(self.repo.ai_model_state()["models"]), 1)

    def test_change_kind_repairs_default_for_both_categories(self):
        first = self.profile()
        second = self.profile(name="文字备用", model="text-two")
        self.repo.save_ai_model("转图片理解", "image", "https://text.example.org/v1", "vision", "", model_id=first)
        state = self.repo.ai_model_state()
        self.assertEqual(state["active_text_model_id"], second)
        self.assertEqual(state["active_image_model_id"], first)

    def test_delete_default_selects_remaining_same_kind_then_environment(self):
        first = self.profile()
        second = self.profile(name="备用文字", model="text-two")
        image = self.profile("图片理解", "image", model="vision", key="fixture-image-key")
        self.repo.delete_ai_model(first)
        self.assertEqual(self.repo.ai_model_state()["active_text_model_id"], second)
        self.repo.delete_ai_model(second)
        self.assertIsNone(self.repo.ai_settings())
        self.assertIsNone(self.repo.ai_model_state()["active_text_model_id"])
        self.assertEqual(self.repo.ai_model_state()["active_image_model_id"], image)
        with patch.dict(os.environ, {"TRAVELAI_AI_BASE_URL": "https://environment.example.org/v1", "TRAVELAI_AI_MODEL": "env-model", "TRAVELAI_AI_KEY": "fixture-env-key"}):
            config, source = ai.current_settings(self.repo)
        self.assertEqual(source, "environment")
        self.assertEqual(config["model"], "env-model")

    def test_deleted_last_legacy_migrated_profile_does_not_reappear(self):
        self.repo.save_ai_settings("https://legacy.example.org/v1", "legacy-model", "fixture-legacy-key", fallback={})
        identity = self.repo.ai_model_state()["active_text_model_id"]
        self.repo.delete_ai_model(identity)
        self.assertEqual(self.repo.ai_model_state()["models"], [])
        restarted = SQLiteTrips()
        restarted.initialize()
        self.assertEqual(restarted.ai_model_state()["models"], [])

    def test_legacy_put_edits_text_default_and_keeps_other_profiles_and_search(self):
        first = self.profile()
        second = self.profile(name="备用文字", model="text-two")
        image = self.profile("图片理解", "image", model="vision", key="fixture-image-key")
        self.repo.save_setting("search_api_key", "fixture-serper-key")
        payload = ai.AISettingsInput(model="legacy-updated", api_key="")
        result = self.data(local.update_ai_settings(self.repo, payload))
        self.assertEqual(result["active_text_model_id"], first)
        self.assertEqual(result["active_image_model_id"], image)
        self.assertEqual(self.repo.ai_settings()["model"], "legacy-updated")
        self.assertEqual(self.repo.ai_settings()["api_key"], "fixture-text-key")
        self.assertEqual(len(result["models"]), 3)
        self.assertEqual(next(row["model"] for row in result["models"] if row["id"] == second), "text-two")
        self.assertEqual(self.repo.setting("search_api_key"), "fixture-serper-key")

    def test_search_only_put_never_creates_empty_model_profile(self):
        result = self.data(local.update_ai_settings(self.repo, ai.AISettingsInput(search_provider="deepseek", deepseek_search_api_key="fixture-search-key")))
        self.assertEqual(result["models"], [])
        self.assertIsNone(result["active_text_model_id"])
        self.assertEqual(self.repo.setting("deepseek_search_api_key"), "fixture-search-key")

    def test_legacy_env_same_address_key_retention_still_works(self):
        with patch.dict(os.environ, {"TRAVELAI_AI_BASE_URL": "https://environment.example.org/v1", "TRAVELAI_AI_MODEL": "env-model", "TRAVELAI_AI_KEY": "fixture-env-key"}):
            data = self.data(local.update_ai_settings(self.repo, ai.AISettingsInput(model="updated-model", api_key="")))
        self.assertEqual(data["model"], "updated-model")
        self.assertEqual(self.repo.ai_settings()["api_key"], "fixture-env-key")

    def test_legacy_reset_clears_all_local_profiles_but_not_environment(self):
        self.profile()
        self.profile("图片理解", "image", model="vision", key="fixture-image-key")
        self.repo.save_setting("search_api_key", "fixture-serper-key")
        with patch.dict(os.environ, {"TRAVELAI_AI_MODEL": "env-model", "TRAVELAI_AI_KEY": "fixture-env-key"}):
            data = self.data(local.reset_ai_settings(self.repo))
        self.assertEqual(data["models"], [])
        self.assertEqual(data["source"], "environment")
        self.assertTrue(data["has_key"])
        self.assertEqual(self.repo.setting("search_api_key"), "")

    def test_search_key_reuse_tracks_only_active_text_profile(self):
        normal = self.profile()
        deepseek = self.profile("DeepSeek文字", model="deepseek-test", base="https://api.deepseek.com/v1", key="fixture-ds-key")
        self.profile("DeepSeek图片", "image", model="vision", base="https://api.deepseek.com/v1", key="fixture-image-key")
        self.assertFalse(ai.public_settings(self.repo)["can_reuse_deepseek_model_key"])
        self.repo.activate_ai_model(deepseek)
        data = ai.public_settings(self.repo)
        self.assertTrue(data["has_deepseek_search_key"])
        self.assertEqual(data["deepseek_search_key_source"], "model")
        self.repo.activate_ai_model(normal)
        self.assertFalse(ai.public_settings(self.repo)["has_deepseek_search_key"])

    def test_invalid_profile_inputs_and_missing_ids_fail_without_echoing_keys(self):
        for changes in ({"base_url": "http://external.example.org/v1"}, {"base_url": "https://user:pass@example.org/v1"},
                        {"base_url": "https://example.org/v1?token=hidden"}, {"model": " "}, {"name": " "}, {"api_key": "contains whitespace"}):
            payload = {"name": "配置", "kind": "text", "base_url": "https://text.example.org/v1", "model": "model", "api_key": "fixture-secret"}
            payload.update(changes)
            with self.subTest(fields=list(changes)), self.assertRaises(HTTPException) as caught:
                local.create_ai_model(self.repo, ai.AIModelInput(**payload))
            self.assertEqual(caught.exception.status_code, 422)
            self.assertNotIn("fixture-secret", caught.exception.detail)
        for operation in (self.repo.delete_ai_model, self.repo.activate_ai_model):
            with self.assertRaises(MissingAIModel):
                operation("missing")
        for operation in (local.delete_ai_model, local.activate_ai_model):
            with self.assertRaises(HTTPException) as caught:
                operation(self.repo, "missing")
            self.assertEqual(caught.exception.status_code, 404)
        with self.assertRaises(HTTPException) as caught:
            local.update_ai_model(self.repo, "missing", self.input())
        self.assertEqual(caught.exception.status_code, 404)

    def test_new_http_crud_routes_return_full_public_state_and_no_store(self):
        app = FastAPI()
        app.state.trips = self.repo
        app.include_router(local.settings_router)
        payload = {"name": "HTTP图片理解", "kind": "image", "base_url": "https://vision.example.org/v1", "model": "vision-one", "api_key": "fixture-http-key"}
        with TestClient(app) as client:
            created = client.post("/api/settings/ai/models", json=payload)
            self.assertEqual(created.status_code, 201)
            self.assertEqual(created.headers["cache-control"], "no-store")
            identity = created.json()["active_image_model_id"]
            self.assertTrue(identity)
            updated = client.put(f"/api/settings/ai/models/{identity}", json={**payload, "name": "更新图片理解", "api_key": ""})
            self.assertEqual(updated.status_code, 200)
            self.assertEqual(updated.json()["models"][0]["name"], "更新图片理解")
            active = client.put(f"/api/settings/ai/models/{identity}/activate")
            self.assertEqual(active.status_code, 200)
            removed = client.delete(f"/api/settings/ai/models/{identity}")
            self.assertEqual(removed.status_code, 200)
            self.assertEqual(removed.json()["models"], [])
            self.assertEqual(client.delete(f"/api/settings/ai/models/{identity}").status_code, 404)
            self.assertNotIn("fixture-http-key", " ".join([created.text, updated.text, active.text, removed.text]))

    def invoke_fixture(self, *, image=False):
        requests = []
        def handle(request):
            body = json.loads(request.content)
            requests.append((str(request.url), request.headers["Authorization"], body))
            name = body["tool_choice"]["function"]["name"]
            return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [{"function": {"name": name, "arguments": '{"reply":"ok"}'}}]}}]})
        def client(**kwargs):
            return REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handle), **kwargs)
        picture = []
        if image:
            raw = BytesIO()
            Image.new("RGB", (2, 2), "white").save(raw, "PNG")
            picture = [PromptAttachment(name="test.png", mime_type="image/png", data_url="data:image/png;base64,"+base64.b64encode(raw.getvalue()).decode())]
        with patch.object(ai.httpx, "AsyncClient", side_effect=client):
            result = asyncio.run(ai.invoke("fixture", "测试", {}, {"reply": {"type": "string"}}, attachments=picture))
        self.assertEqual(result, {"reply": "ok"})
        self.assertEqual(len(requests), 1)
        return requests[0]

    def test_text_and_image_requests_use_their_own_default_endpoint_model_and_key(self):
        self.profile()
        self.profile("图片理解", "image", model="vision-one", base="https://vision.example.org/v1", key="fixture-image-key")
        url, key, body = self.invoke_fixture()
        self.assertEqual((url, key, body["model"]), ("https://text.example.org/v1/chat/completions", "Bearer fixture-text-key", "text-one"))
        self.assertIsInstance(body["messages"][1]["content"], str)
        url, key, body = self.invoke_fixture(image=True)
        self.assertEqual((url, key, body["model"]), ("https://vision.example.org/v1/chat/completions", "Bearer fixture-image-key", "vision-one"))
        self.assertEqual(body["messages"][1]["content"][1]["type"], "image_url")

    def test_images_without_image_profile_fall_back_to_legacy_text_model(self):
        self.repo.save_ai_settings("https://legacy.example.org/v1", "legacy-vision", "fixture-legacy-key", fallback={})
        url, key, body = self.invoke_fixture(image=True)
        self.assertEqual((url, key, body["model"]), ("https://legacy.example.org/v1/chat/completions", "Bearer fixture-legacy-key", "legacy-vision"))

    def test_image_only_configuration_enables_only_requests_with_attachments(self):
        self.profile("图片理解", "image", model="vision-one", base="https://vision.example.org/v1", key="fixture-image-key")
        self.assertFalse(ai.model_enabled())
        self.assertTrue(ai.model_enabled(attachments=[object()]))
        self.assertEqual(self.invoke_fixture(image=True)[2]["model"], "vision-one")
        self.assertIsNone(ai.current_settings(self.repo)[0].get("api_key") or None)

    def test_image_only_profile_passes_both_assistant_http_gates(self):
        self.profile("图片理解", "image", model="vision-one", base="https://vision.example.org/v1", key="fixture-image-key")
        raw = BytesIO()
        Image.new("RGB", (2, 2), "white").save(raw, "PNG")
        picture = {"name": "test.png", "mime_type": "image/png",
                   "data_url": "data:image/png;base64,"+base64.b64encode(raw.getvalue()).decode()}
        app = FastAPI()
        app.state.trips = self.repo
        app.include_router(trips.router)
        answer = {"reply": "图片中的安排可以加入旅行。", "places": []}
        with patch.object(self.repo, "get", return_value={"id": "fixture"}), patch.object(
            trips, "prepare_advice", new=AsyncMock(return_value=(Collection([], [], {}), None, ({}, {})))
        ), patch.object(trips, "assist", new=AsyncMock(return_value=answer)), TestClient(app) as client:
            for suffix in ("", "/stream"):
                url = "/api/trips/fixture/assistant"+suffix
                result = client.post(url, json={"attachments": [picture], "external_search": False})
                self.assertEqual(result.status_code, 200)
                self.assertIn("图片中的安排", result.text)
                self.assertEqual(client.post(url, json={"message": "纯文字"}).status_code, 503)


if __name__ == "__main__":
    unittest.main()
