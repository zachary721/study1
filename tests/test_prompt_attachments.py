"""Image prompt validation and multimodal requests, using local fixtures only."""
import asyncio
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image
from pydantic import ValidationError

from travelai.adapters.collection import Collection
from travelai.planning import ai
from travelai.planning.models import AssistantRequest, Place, PromptAttachment
from travelai.repository import SQLiteTrips


REAL_ASYNC_CLIENT = httpx.AsyncClient


def attachment(format="PNG", *, raw=None, mime=None):
    mime = mime or {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}[format]
    if raw is None:
        output = BytesIO()
        Image.new("RGB", (4, 4), "white").save(output, format=format)
        raw = output.getvalue()
    return {"name": "旅行图片." + format.lower(), "mime_type": mime,
            "data_url": "data:" + mime + ";base64," + base64.b64encode(raw).decode("ascii")}


class PromptAttachmentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {"TRAVELAI_DATABASE": str(Path(directory.name) / "trips.sqlite3")}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        repo = SQLiteTrips()
        repo.initialize()
        repo.save_ai_settings("https://llm.example.org/v1", "vision-test", "fixture-key", fallback={})
        for method in ("get", "post", "stream", "AsyncClient"):
            blocker = patch.object(httpx, method, side_effect=AssertionError("Unexpected external HTTP"))
            blocker.start()
            self.addCleanup(blocker.stop)
        self.trip = {"request": {"destination": "成都", "start_date": "2026-12-02", "days": 2,
                                 "people": 2, "budget": 2000, "preferences": [], "notes": ""},
                     "candidates": [Place(id="saved", name="已选公园", category="景点").model_dump(mode="json")],
                     "schedule": {"entries": []}}

    def model_response(self, *, status=200, result=None):
        self.requests = []

        def handle(request):
            body = json.loads(request.content)
            self.requests.append(body)
            if status != 200:
                return httpx.Response(status, json={"error": {"message": "Fixture rejection"}}, request=request)
            name = body["tool_choice"]["function"]["name"]
            data = {"choices": [{"message": {"tool_calls": [{"function": {
                "name": name, "arguments": json.dumps(result or {
                    "reply": "可以根据图片调整当天的游览安排。", "place_ids": [], "suggestions": []}, ensure_ascii=False),
            }}]}}]}
            return httpx.Response(200, json=data, request=request)

        def client(**kwargs):
            return REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handle), **kwargs)

        return patch.object(ai.httpx, "AsyncClient", side_effect=client)

    def test_supported_formats_accept_real_images_and_image_only_request(self):
        for format in ("PNG", "JPEG", "WEBP", "GIF"):
            with self.subTest(format=format):
                data = attachment(format)
                request = AssistantRequest(attachments=[data])
                self.assertEqual(request.message, "")
                self.assertEqual(request.attachments[0].data_url, data["data_url"])
                self.assertGreater(request.attachments[0].byte_size, 0)

    def test_empty_prompt_requires_text_or_picture_and_old_text_still_works(self):
        for message in ("", " \n\t"):
            with self.subTest(message=message), self.assertRaises(ValidationError):
                AssistantRequest(message=message)
        text = AssistantRequest(message="  今天去哪里？  ")
        self.assertEqual(text.message, "今天去哪里？")
        self.assertEqual(text.attachments, [])

    def test_rejects_remote_urls_svg_html_corrupt_and_mismatched_images(self):
        png = attachment()
        invalid = [
            {**png, "data_url": "http://127.0.0.1/image.png"},
            {**png, "data_url": "https://example.org/image.png"},
            attachment(raw=b"<html>not an image</html>"),
            attachment(raw=b"\x89PNG\r\n\x1a\n"),
            attachment(raw=b"<svg xmlns='http://www.w3.org/2000/svg'/>", mime="image/svg+xml"),
            attachment(raw=b"<h1>HTML</h1>", mime="text/html"),
            {**png, "mime_type": "image/jpeg", "data_url": png["data_url"].replace("image/png", "image/jpeg")},
            {**png, "data_url": "data:image/png;base64,invalid%%%"},
        ]
        for data in invalid:
            with self.subTest(mime=data["mime_type"], prefix=data["data_url"][:28]), self.assertRaises(ValidationError):
                AssistantRequest(message="看看这张图", attachments=[data])

    def test_rejects_too_many_or_oversized_images(self):
        raw = base64.b64decode(attachment()["data_url"].partition(",")[2])
        with self.assertRaises(ValidationError):
            AssistantRequest(attachments=[attachment()] * 5)
        with self.assertRaises(ValidationError):
            AssistantRequest(attachments=[attachment(raw=raw.ljust(3 * 1024 * 1024 + 1, b"\0"))])
        with self.assertRaises(ValidationError):
            AssistantRequest(attachments=[attachment(raw=raw.ljust(2 * 1024 * 1024 + 1, b"\0"))] * 3)

    def test_image_only_preparation_uses_saved_trip_without_meaningless_search(self):
        request = AssistantRequest(attachments=[attachment()], external_search=True, fetch_pages=True)
        with patch.object(ai, "collect_for_assistant", new=AsyncMock()) as collect, patch.object(
            ai, "search_for_trip"
        ) as search, patch.object(ai, "assistant_context", new=AsyncMock()) as context:
            collection, result, details = asyncio.run(ai.prepare_advice(self.trip, request))
        collect.assert_not_called()
        search.assert_not_called()
        context.assert_not_called()
        self.assertEqual([place.id for place in collection.places], ["saved"])
        self.assertIsNone(result)
        self.assertEqual(details, ({}, {}))
        self.assertTrue(request.external_search)

    def test_image_prompts_send_multimodal_content_with_clean_text_payload(self):
        image = attachment()
        for message in ("", "图片里的安排适合今天吗？"):
            with self.subTest(message=message), self.model_response():
                request = AssistantRequest(message=message, attachments=[image], external_search=False,
                                           history=[{"role": "user", "text": "我喜欢公园"}])
                answer = asyncio.run(ai.assist(self.trip, request, Collection([], [], {}), context=({}, {})))
                self.assertTrue(answer["reply"])
                content = self.requests[0]["messages"][1]["content"]
                self.assertEqual(content[0]["type"], "text")
                self.assertEqual(content[1], {"type": "image_url", "image_url": {"url": image["data_url"]}})
                payload = json.loads(content[0]["text"])
                self.assertTrue(payload["question"])
                self.assertEqual(payload["history"], [{"role": "user", "text": "我喜欢公园"}])
                self.assertEqual(payload["attachment_names"], [image["name"]])
                self.assertNotIn(image["data_url"], content[0]["text"])
                self.assertNotIn("attachments", self.trip)

    def test_text_only_invoke_retains_string_content(self):
        payload = {"places": [{"id": "saved", "name": "已选公园"}]}
        with self.model_response(result={"reply": "ok"}):
            result = asyncio.run(ai.invoke("rank", "排序", payload, {"reply": {"type": "string"}}))
        self.assertEqual(result, {"reply": "ok"})
        content = self.requests[0]["messages"][1]["content"]
        self.assertIsInstance(content, str)
        self.assertEqual(json.loads(content), payload)

    def test_unread_link_does_not_silently_discard_attached_picture(self):
        request = AssistantRequest(message="请参考 https://example.org/guide 和这张图", attachments=[attachment()])
        with self.model_response():
            answer = asyncio.run(ai.assist(self.trip, request, Collection([], [], {}),
                                          {"places": [], "sources": [], "status": "链接未读取"}, ({}, {})))
        self.assertEqual(len(self.requests[0]["messages"][1]["content"]), 2)
        self.assertTrue(answer["reply"])

    def test_model_rejection_names_vision_requirement_without_sending_any_real_request(self):
        image = PromptAttachment.model_validate(attachment())
        with self.model_response(status=400), self.assertRaisesRegex(ai.AIServiceError, "图片理解"):
            asyncio.run(ai.invoke("travel_advice", "根据图片回答", {}, {}, report_errors=True, attachments=[image]))
        with self.model_response(status=401), self.assertRaisesRegex(ai.AIServiceError, "密钥"):
            asyncio.run(ai.invoke("travel_advice", "根据图片回答", {}, {}, report_errors=True, attachments=[image]))


if __name__ == "__main__":
    unittest.main()
