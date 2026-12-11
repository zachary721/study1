"""Offline route recommendation regressions for travel and fixed times."""

import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from travelai.api import trips
from travelai.planning.itinerary import route_recommendation
from travelai.planning.models import Place, ScheduleEntry


def stop(identity, name, start, end, *, category="景点", lat=30.25, lng=120.15, **details):
    place = Place(id=identity, name=name, category=category, lat=lat, lng=lng, **details)
    return ScheduleEntry(id=identity, day=0, start=start, end=end, place=place).model_dump(mode="json")


def trip_with(entries):
    return {
        "request": {"destination": "杭州", "start_date": "2026-12-31", "days": 1, "people": 1},
        "candidates": [],
        "revision": 2,
        "schedule": {"revision": 5, "entries": entries},
    }


class RouteRecommendationTests(unittest.TestCase):
    def test_endpoint_moves_lunch_to_make_room_for_visit_and_preserves_fixed_event(self):
        trip = trip_with([
            stop("museum", "博物馆", 510, 685, lat=30.26, cost=20),
            stop("lunch", "午餐", 690, 750, category="餐厅", cost=40),
            stop("event", "定时演出", 990, 1320, category="活动", event_start="2026-12-31"),
        ])
        repo = Mock()
        repo.get.return_value = trip
        repo.confirm.return_value = {"id": "fixture"}
        app = FastAPI()
        app.state.trips = repo
        app.include_router(trips.router)
        path = "/api/trips/fixture/route/recommend"
        with patch.object(trips, "forecast", return_value={}), TestClient(app) as client:
            preview = client.post(path, json={})
            self.assertEqual(preview.status_code, 200)
            plan = preview.json()
            rows = {row["id"]: row for row in plan["entries"]}
            self.assertEqual((rows["museum"]["start"], rows["museum"]["end"]), (510, 685))
            self.assertEqual((rows["lunch"]["start"], rows["lunch"]["end"]), (707, 767))
            self.assertEqual((rows["event"]["day"], rows["event"]["start"], rows["event"]["end"]), (0, 990, 1320))
            self.assertEqual(plan["route"]["item_cost"], 60)
            self.assertEqual(plan["route"]["unknown_costs"], 1)
            repo.confirm.assert_not_called()
            used = client.post(path, json={"token": plan["token"]})
            self.assertEqual(used.status_code, 200)
            self.assertEqual(repo.confirm.call_args.args[2:], (plan["route"], 5, plan["entries"]))

    def test_six_stop_route_avoids_previous_backtracking_and_preserves_transfer_time(self):
        coordinates = [(30.2665, 120.1728), (30.266, 120.1617), (30.25, 120.1764),
                       (30.2438, 120.1503), (30.2708, 120.1695), (30.2436, 120.1625)]
        trip = trip_with([stop(str(i), f"地点 {i}", 540+i*60, 590+i*60, lat=lat, lng=lng)
                          for i, (lat, lng) in enumerate(coordinates)])
        plan = route_recommendation(trip, [], {})
        legs = plan["route"]["days"][0]["legs"]
        entries = plan["entries"]
        self.assertCountEqual([entry["id"] for entry in entries], [str(i) for i in range(6)])
        # The previous greedy route for this fixture was 12.56 km.
        self.assertLess(sum(leg["km"] for leg in legs), 8)
        self.assertTrue(all(after["start"] - before["end"] >= leg["minutes"]
                            for before, after, leg in zip(entries, entries[1:], legs)))

    def test_keeps_meals_separate_and_preserves_missing_coordinates(self):
        trip = trip_with([
            stop("sight", "景点", 510, 600, lat=None, lng=None),
            stop("food1", "餐厅一", 690, 750, category="餐厅"),
            stop("food2", "餐厅二", 1050, 1110, category="餐厅"),
        ])
        plan = route_recommendation(trip, [], {})
        foods = [row for row in plan["entries"] if row["place"]["category"] == "餐厅"]
        self.assertTrue(690 <= foods[0]["start"] < foods[0]["end"] <= 840)
        self.assertTrue(1050 <= foods[1]["start"] < foods[1]["end"] <= 1290)
        self.assertIsNone(next(row for row in plan["entries"] if row["id"] == "sight")["place"]["lat"])
        for before, after, leg in zip(plan["entries"], plan["entries"][1:], plan["route"]["days"][0]["legs"]):
            if "sight" in {before["id"], after["id"]}:
                self.assertIsNone(leg["km"])
                self.assertGreaterEqual(after["start"] - before["end"], 15)


if __name__ == "__main__":
    unittest.main()
