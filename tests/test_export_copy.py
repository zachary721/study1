"""Export polish is opt-in and cannot replace schedule identities or prices."""
import asyncio
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from pydantic import ValidationError

from travelai.planning import export_copy as module
from travelai.planning.ai import AIServiceError


class ExportCopyTests(TestCase):
    def setUp(self):
        self.trip = {"request": {"destination": "杭州", "start_date": "2026-12-31", "days": 4}}
        self.payload = {"days": [{"index": 0, "date": "2026-12-31", "entries": [{"place": {
            "name": "合成面包店", "category": "餐厅", "cost": 52,
            "description": "手工烘焙面包，适合面包爱好者。"}}]}]}

    def call(self, output=None, enabled=True):
        request = module.ExportCopyRequest.model_validate(self.payload)
        with patch.object(module.ai, "model_enabled", return_value=enabled), patch.object(
            module.ai, "invoke", new=AsyncMock(return_value=output)
        ) as invoke:
            result = asyncio.run(module.polish_export_copy(self.trip, request))
        return result, invoke

    def test_missing_text_model_keeps_normal_export_available(self):
        with self.assertRaisesRegex(AIServiceError, "现有文案仍可"):
            self.call(enabled=False)

    def test_valid_output_only_contains_titles_and_verbatim_highlights(self):
        result, invoke = self.call({"day_titles": [{"index": 0, "title": "街巷寻味"}],
            "highlights": [{"key": "D1-1", "text": "适合面包爱好者"}],
            "places": [{"name": "捏造门店", "cost": 1}], "reply": "捏造时间价格"})
        self.assertEqual(result, {"titles": {"0": "街巷寻味"}, "highlights": {"D1-1": "适合面包爱好者"}})
        invoke.assert_awaited_once()
        stop = invoke.call_args.args[2]["days"][0]["stops"][0]
        self.assertEqual(set(stop), {"key", "name", "description"})
        self.assertEqual(self.payload["days"][0]["entries"][0]["place"]["cost"], 52)

    def test_unrelated_keys_invented_highlights_and_numeric_titles_rejected(self):
        result, _ = self.call({"day_titles": [{"index": 0, "title": "门票只要1元"}, {"index": 8, "title": "不存在的一天"}, {"index": 0, "title": None}],
            "highlights": [{"key": "D1-1", "text": "每天免费试吃"}, {"key": "D4-20", "text": "适合面包爱好者"}, None]})
        self.assertEqual(result, {"titles": {}, "highlights": {}})

    def test_invalid_or_empty_model_reply_does_not_erase_existing_text(self):
        with self.assertRaisesRegex(AIServiceError, "原有内容已保留"):
            self.call(None)
        self.assertEqual(self.call({"day_titles": "bad", "highlights": {}})[0], {"titles": {}, "highlights": {}})

    def test_dates_must_match_actual_trip_without_a_model_call(self):
        for index, day in ((4, "2027-01-04"), (1, "2026-12-31")):
            with self.subTest(index=index):
                self.payload["days"][0].update(index=index, date=day)
                with patch.object(module.ai, "invoke", new=AsyncMock()) as invoke, self.assertRaisesRegex(ValueError, "导出日期"):
                    asyncio.run(module.polish_export_copy(self.trip, module.ExportCopyRequest.model_validate(self.payload)))
                invoke.assert_not_awaited()

    def test_duplicate_days_and_excess_entries_are_bounded(self):
        day = self.payload["days"][0]
        with self.assertRaises(ValidationError):
            module.ExportCopyRequest(days=[day, day])
        next_day = {**day, "index": 1, "date": "2027-01-01", "entries": day["entries"]*100}
        with self.assertRaises(ValidationError):
            module.ExportCopyRequest(days=[{**day, "entries": day["entries"]*100}, next_day])
