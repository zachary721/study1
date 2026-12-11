"""Persistent entertainment snapshots, with fake providers and disposable SQLite."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, timedelta
import os
from pathlib import Path
import tempfile
from threading import Barrier, Event, Lock
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from travelai.adapters import events
from travelai.api import explore
from travelai.planning.models import Place
from travelai.repository import MissingTrip, SQLiteTrips


class EventsSnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix=".events-test-", dir=Path(__file__).resolve().parents[1])
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, {"TRAVELAI_DATABASE": str(Path(directory.name)/"trips.sqlite3")}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.repo = SQLiteTrips()
        self.repo.initialize()
        self.request = {"destination": "测试市", "start_date": str(date.today()+timedelta(days=2)),
                        "days": 2, "people": 2, "budget": 1000, "preferences": [], "notes": ""}
        self.trip = self.repo.create(self.request, [], "测试规则")
        for name in ("get", "post", "stream"):
            blocker = patch.object(httpx, name, side_effect=AssertionError("Unexpected external HTTP"))
            blocker.start()
            self.addCleanup(blocker.stop)
        events._discover.cache_clear()
        self.addCleanup(events._discover.cache_clear)

    @staticmethod
    def item(identity="event-one", source="大麦"):
        return Place(id=identity, name="测试演出 "+identity, category="活动", source=source,
                     url="https://www.damai.cn/", reason="测试公开活动")

    def good(self, identity="event-one"):
        return {"items": [self.item(identity)], "status": {"大麦": "已采集", "活动网": "暂无可匹配活动", "秀动": "暂无可匹配活动"}}

    @staticmethod
    def empty():
        return {"items": [], "status": {"大麦": "暂无可匹配活动", "活动网": "暂无可匹配活动", "秀动": "暂无可匹配活动"}}

    @staticmethod
    def failed():
        return {"items": [], "status": {"大麦": "暂时无法读取", "活动网": "暂时无法读取", "秀动": "暂时无法读取"}}

    def test_first_get_collects_once_then_reuses_snapshot(self):
        self.assertIsNone(self.trip["events_snapshot"])
        with patch.object(explore, "entertainment", return_value=self.good()) as fetch:
            first = explore.trip_events(self.repo, self.trip["id"])
            second = explore.trip_events(self.repo, self.trip["id"])
        self.assertEqual(fetch.call_count, 1)
        self.assertFalse(fetch.call_args.kwargs["refresh"])
        self.assertEqual(first, second)
        self.assertEqual(first["state"], "success")
        self.assertIsNotNone(first["collected_at"])

    def test_snapshot_survives_new_repository_and_initialize(self):
        with patch.object(explore, "entertainment", return_value=self.good()):
            saved = explore.trip_events(self.repo, self.trip["id"])
        restarted = SQLiteTrips()
        restarted.initialize()
        with patch.object(explore, "entertainment", side_effect=AssertionError("Restart must not refetch")):
            self.assertEqual(explore.trip_events(restarted, self.trip["id"]), saved)
        self.assertEqual(restarted.get(self.trip["id"])["events_snapshot"], saved)

    def test_old_timestamp_does_not_expire_saved_snapshot(self):
        with patch.object(self.repo, "now", return_value="2000-01-01T00:00:00+00:00"), patch.object(explore, "entertainment", return_value=self.good()):
            saved = explore.trip_events(self.repo, self.trip["id"])
        with patch.object(explore, "entertainment", side_effect=AssertionError("No TTL refresh")):
            self.assertEqual(explore.trip_events(self.repo, self.trip["id"]), saved)

    def test_successful_empty_result_is_persistent(self):
        with patch.object(explore, "entertainment", return_value=self.empty()) as fetch:
            first = explore.trip_events(self.repo, self.trip["id"])
            self.assertEqual(explore.trip_events(self.repo, self.trip["id"]), first)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(first["items"], [])
        self.assertEqual(first["state"], "success")
        self.assertIsNotNone(first["collected_at"])

    def test_initial_provider_failure_is_cached_not_retried_on_navigation(self):
        with patch.object(explore, "entertainment", return_value=self.failed()) as fetch:
            first = explore.trip_events(self.repo, self.trip["id"])
            self.assertEqual(explore.trip_events(self.repo, self.trip["id"]), first)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(first["state"], "failed")
        self.assertTrue(first["refresh_failed"])
        self.assertIsNone(first["collected_at"])
        self.assertIsNotNone(first["attempted_at"])

    def test_initial_exception_is_also_persistent_and_does_not_expose_exception(self):
        with patch.object(explore, "entertainment", side_effect=RuntimeError("sensitive fixture error")) as fetch:
            first = explore.trip_events(self.repo, self.trip["id"])
            explore.trip_events(self.repo, self.trip["id"])
        self.assertEqual(fetch.call_count, 1)
        self.assertNotIn("sensitive fixture error", repr(first))
        self.assertEqual(first["state"], "failed")

    def test_explicit_refresh_updates_persisted_items(self):
        with patch.object(explore, "entertainment", side_effect=[self.good(), self.good("new-event")]) as fetch:
            old = explore.trip_events(self.repo, self.trip["id"])
            fresh = explore.refresh_events(self.repo, self.trip["id"])
        self.assertEqual(fetch.call_count, 2)
        self.assertTrue(fetch.call_args.kwargs["refresh"])
        self.assertEqual(fresh["revision"], old["revision"]+1)
        self.assertEqual(fresh["items"][0]["id"], "new-event")
        self.assertEqual(self.repo.events_snapshot(self.trip["id"]), fresh)

    def test_failed_refresh_preserves_success_items_and_data_timestamp(self):
        with patch.object(explore, "entertainment", side_effect=[self.good(), self.failed()]):
            old = explore.trip_events(self.repo, self.trip["id"])
            fresh = explore.refresh_events(self.repo, self.trip["id"])
        self.assertEqual(fresh["items"], old["items"])
        self.assertEqual(fresh["collected_at"], old["collected_at"])
        self.assertEqual(fresh["state"], "failed")
        self.assertTrue(fresh["refresh_failed"])
        self.assertTrue(fresh["preserved"])
        with patch.object(explore, "entertainment", side_effect=AssertionError("Failure is cached too")):
            self.assertEqual(explore.trip_events(self.repo, self.trip["id"]), fresh)

    def test_refresh_exception_preserves_success_items(self):
        with patch.object(explore, "entertainment", side_effect=[self.good(), httpx.ConnectError("fixture")]):
            old = explore.trip_events(self.repo, self.trip["id"])
            fresh = explore.refresh_events(self.repo, self.trip["id"])
        self.assertEqual(fresh["items"], old["items"])
        self.assertEqual(fresh["state"], "failed")

    def test_successful_empty_refresh_can_replace_old_items(self):
        with patch.object(explore, "entertainment", side_effect=[self.good(), self.empty()]):
            explore.trip_events(self.repo, self.trip["id"])
            fresh = explore.refresh_events(self.repo, self.trip["id"])
        self.assertEqual(fresh["items"], [])
        self.assertFalse(fresh["preserved"])
        self.assertEqual(fresh["state"], "success")

    def test_partial_refresh_keeps_old_items_for_failed_provider(self):
        partial = {"items": [self.item("other-provider", "秀动")], "status": {"大麦": "暂时无法读取", "秀动": "已采集"}}
        with patch.object(explore, "entertainment", side_effect=[self.good(), partial]):
            explore.trip_events(self.repo, self.trip["id"])
            fresh = explore.refresh_events(self.repo, self.trip["id"])
        self.assertEqual({item["id"] for item in fresh["items"]}, {"event-one", "other-provider"})
        self.assertEqual(fresh["state"], "partial")
        self.assertTrue(fresh["refresh_failed"])
        self.assertTrue(fresh["preserved"])

    def test_partial_empty_refresh_does_not_blank_saved_items(self):
        partial = {"items": [], "status": {"大麦": "暂时无法读取", "活动网": "暂无可匹配活动"}}
        with patch.object(explore, "entertainment", side_effect=[self.good(), partial]):
            old = explore.trip_events(self.repo, self.trip["id"])
            fresh = explore.refresh_events(self.repo, self.trip["id"])
        self.assertEqual(fresh["items"], old["items"])
        self.assertEqual(fresh["collected_at"], old["collected_at"])

    def test_concurrent_first_gets_have_one_fetch_across_repository_instances(self):
        gate, started, barrier = Event(), Event(), Barrier(6)
        second = SQLiteTrips()

        def fetch(*args, **kwargs):
            started.set()
            self.assertTrue(gate.wait(3))
            return self.good()

        def read(index):
            barrier.wait(timeout=3)
            return explore.trip_events(self.repo if index % 2 else second, self.trip["id"])

        with patch.object(explore, "entertainment", side_effect=fetch) as collect, ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(read, index) for index in range(6)]
            self.assertTrue(started.wait(3))
            gate.set()
            snapshots = [future.result(timeout=4) for future in futures]
        self.assertEqual(collect.call_count, 1)
        self.assertTrue(all(snapshot == snapshots[0] for snapshot in snapshots))

    def test_overlapping_explicit_refreshes_join_the_existing_single_flight(self):
        with patch.object(explore, "entertainment", return_value=self.good()):
            explore.trip_events(self.repo, self.trip["id"])
        entered, counter_lock, release = Event(), Lock(), Event()
        real_lock = self.repo.events_lock
        count = 0

        @contextmanager
        def observe_lock(trip_id):
            nonlocal count
            with counter_lock:
                count += 1
                if count == 2:
                    entered.set()
            with real_lock(trip_id):
                yield

        def fetch(*args, **kwargs):
            self.assertTrue(release.wait(3))
            return self.good("refreshed")

        with (patch.object(self.repo, "events_lock", observe_lock), patch.object(explore, "entertainment", side_effect=fetch) as collect,
              ThreadPoolExecutor(max_workers=2) as pool):
            futures = [pool.submit(explore.refresh_events, self.repo, self.trip["id"]) for _ in range(2)]
            self.assertTrue(entered.wait(3))
            release.set()
            snapshots = [future.result(timeout=4) for future in futures]
        self.assertEqual(collect.call_count, 1)
        self.assertEqual(snapshots[0], snapshots[1])

    def test_same_memory_cache_period_does_not_block_two_explicit_provider_refreshes(self):
        counter = 0

        def damai(city, window, period):
            nonlocal counter
            counter += 1
            return [self.item(f"provider-{counter}")]

        with (patch.object(events, "monotonic", return_value=900), patch.object(events, "damai", side_effect=damai) as loader,
              patch.object(events, "huodong", return_value=[]), patch.object(events, "showstart", return_value=[])):
            first = explore.refresh_events(self.repo, self.trip["id"])
            second = explore.refresh_events(self.repo, self.trip["id"])
        self.assertEqual(loader.call_count, 2)
        self.assertNotEqual(loader.call_args_list[0].args[2], loader.call_args_list[1].args[2])
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])

    def test_sources_refresh_returns_and_persists_joint_events_snapshot(self):
        candidate = Place(id="new-place", name="新景点", category="景点").model_dump(mode="json")
        result = {"candidates": [candidate], "analysis": "刷新后资料", "status": {"景点": "已采集"}}
        with (patch.object(explore, "collect_recommendations", new=AsyncMock(return_value=result)) as places,
              patch.object(explore, "entertainment", return_value=self.good()) as collect):
            response = asyncio.run(explore.refresh_sources(self.repo, self.trip["id"]))
        places.assert_awaited_once()
        self.assertTrue(collect.call_args.kwargs["refresh"])
        self.assertIn("events_snapshot", response)
        self.assertEqual(self.repo.get(self.trip["id"])["events_snapshot"], response["events_snapshot"])
        self.assertEqual(self.repo.get(self.trip["id"])["candidates"], [candidate])

    def test_sources_error_still_refreshes_events_and_preserves_places(self):
        with (patch.object(explore, "collect_recommendations", new=AsyncMock(side_effect=httpx.ConnectError("fixture"))),
              patch.object(explore, "entertainment", return_value=self.good())):
            response = asyncio.run(explore.refresh_sources(self.repo, self.trip["id"]))
        self.assertTrue(response["refresh_failed"])
        self.assertEqual(response["events_snapshot"]["state"], "success")

    def test_missing_trip_never_calls_provider(self):
        with patch.object(explore, "entertainment") as fetch, self.assertRaises(MissingTrip):
            explore.trip_events(self.repo, "not-a-trip")
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
