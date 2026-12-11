"""SQLite storage for trips and immutable route versions."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4
from weakref import WeakValueDictionary


_EVENT_LOCKS = WeakValueDictionary()
_EVENT_LOCKS_GUARD = Lock()


class MissingTrip(Exception):
    pass


class StaleReview(Exception):
    pass


class StaleSchedule(Exception):
    pass


class RouteRequired(Exception):
    pass


class MissingAIModel(Exception):
    pass


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class SQLiteTrips:
    def __init__(self):
        self.path = Path(os.getenv("TRAVELAI_DATABASE") or Path(__file__).with_name("data") / "travelai.sqlite3")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS trip (
                    id TEXT PRIMARY KEY, request TEXT NOT NULL, candidates TEXT NOT NULL,
                    analysis TEXT NOT NULL, saved INTEGER NOT NULL DEFAULT 0,
                    favorite INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS version (
                    trip_id TEXT NOT NULL REFERENCES trip(id),
                    number INTEGER NOT NULL, created_at TEXT NOT NULL,
                    review TEXT NOT NULL, route TEXT NOT NULL, summary TEXT NOT NULL,
                    PRIMARY KEY (trip_id, number)
                );
                CREATE TABLE IF NOT EXISTS ai_settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    base_url TEXT NOT NULL, model TEXT NOT NULL, api_key TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ai_model (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK (kind IN ('text', 'image')),
                    base_url TEXT NOT NULL, model TEXT NOT NULL, api_key TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS schedule (
                    trip_id TEXT PRIMARY KEY REFERENCES trip(id),
                    revision INTEGER NOT NULL,
                    entries TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_import (
                    id TEXT NOT NULL, trip_id TEXT NOT NULL REFERENCES trip(id), data TEXT NOT NULL,
                    PRIMARY KEY (trip_id, id)
                );
                CREATE TABLE IF NOT EXISTS events_snapshot (
                    trip_id TEXT PRIMARY KEY REFERENCES trip(id) ON DELETE CASCADE,
                    data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS place_location (
                    trip_id TEXT NOT NULL REFERENCES trip(id) ON DELETE CASCADE,
                    place_id TEXT NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY (trip_id, place_id)
                );
                CREATE TABLE IF NOT EXISTS local_setting (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS visit (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, lat REAL NOT NULL, lng REAL NOT NULL,
                    visited_on TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE (name, lat, lng, visited_on)
                );
            """)

    @staticmethod
    def _sync_active_models(db):
        """Repair per-kind defaults and keep the legacy text record in sync."""
        for kind in ("text", "image"):
            key = f"active_{kind}_model_id"
            setting = db.execute("SELECT value FROM local_setting WHERE name = ?", (key,)).fetchone()
            current = db.execute("SELECT * FROM ai_model WHERE id = ? AND kind = ?",
                                 (setting["value"] if setting else "", kind)).fetchone()
            if current is None:
                current = db.execute("SELECT * FROM ai_model WHERE kind = ? ORDER BY rowid LIMIT 1", (kind,)).fetchone()
                db.execute("INSERT OR REPLACE INTO local_setting VALUES (?, ?)", (key, current["id"] if current else ""))
            if kind == "text":
                if current:
                    db.execute("INSERT OR REPLACE INTO ai_settings VALUES (1, ?, ?, ?)",
                               (current["base_url"], current["model"], current["api_key"]))
                else:
                    db.execute("DELETE FROM ai_settings WHERE id = 1")

    @classmethod
    def _migrate_ai_models(cls, db):
        marker = db.execute("SELECT value FROM local_setting WHERE name = 'ai_models_migrated'").fetchone()
        if marker is None:
            legacy = db.execute("SELECT base_url, model, api_key FROM ai_settings WHERE id = 1").fetchone()
            if legacy:
                model_id = uuid4().hex
                db.execute("INSERT INTO ai_model VALUES (?, ?, 'text', ?, ?, ?)",
                           (model_id, legacy["model"] or "文字模型", legacy["base_url"], legacy["model"], legacy["api_key"]))
                db.execute("INSERT OR REPLACE INTO local_setting VALUES ('active_text_model_id', ?)", (model_id,))
            db.execute("INSERT OR REPLACE INTO local_setting VALUES ('ai_models_migrated', '1')")
        cls._sync_active_models(db)

    def ai_settings(self, kind="text"):
        """Private runtime credentials; callers must never return this object."""
        if kind not in {"text", "image"}:
            raise ValueError("模型用途无效。")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._migrate_ai_models(db)
            row = db.execute("SELECT base_url, model, api_key FROM ai_model WHERE id = "
                             "(SELECT value FROM local_setting WHERE name = ?) AND kind = ?",
                             (f"active_{kind}_model_id", kind)).fetchone()
        return dict(row) if row else None

    def ai_model_state(self):
        """Public model inventory: credential presence only, never credentials."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._migrate_ai_models(db)
            rows = db.execute("SELECT id, name, kind, base_url, model, CASE WHEN api_key != '' THEN 1 ELSE 0 END AS has_key "
                              "FROM ai_model ORDER BY rowid").fetchall()
            active = dict(db.execute("SELECT name, value FROM local_setting WHERE name IN "
                                     "('active_text_model_id', 'active_image_model_id')").fetchall())
        return {"models": [{**dict(row), "has_key": bool(row["has_key"])} for row in rows],
                "active_text_model_id": active.get("active_text_model_id") or None,
                "active_image_model_id": active.get("active_image_model_id") or None}

    def save_ai_model(self, name, kind, base_url, model, api_key, *, model_id=None):
        if kind not in {"text", "image"}:
            raise ValueError("模型用途无效。")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._migrate_ai_models(db)
            current = db.execute("SELECT * FROM ai_model WHERE id = ?", (model_id,)).fetchone() if model_id else None
            if model_id and current is None:
                raise MissingAIModel()
            if not api_key and current and current["base_url"] == base_url:
                api_key = current["api_key"]
            if not api_key:
                raise ValueError("请填写此 API 地址对应的密钥。")
            if current:
                db.execute("UPDATE ai_model SET name = ?, kind = ?, base_url = ?, model = ?, api_key = ? WHERE id = ?",
                           (name, kind, base_url, model, api_key, model_id))
            else:
                model_id = uuid4().hex
                db.execute("INSERT INTO ai_model VALUES (?, ?, ?, ?, ?, ?)", (model_id, name, kind, base_url, model, api_key))
            self._sync_active_models(db)
        return model_id

    def activate_ai_model(self, model_id):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._migrate_ai_models(db)
            row = db.execute("SELECT kind FROM ai_model WHERE id = ?", (model_id,)).fetchone()
            if row is None:
                raise MissingAIModel()
            db.execute("INSERT OR REPLACE INTO local_setting VALUES (?, ?)", (f"active_{row['kind']}_model_id", model_id))
            self._sync_active_models(db)

    def delete_ai_model(self, model_id):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._migrate_ai_models(db)
            if db.execute("DELETE FROM ai_model WHERE id = ?", (model_id,)).rowcount == 0:
                raise MissingAIModel()
            self._sync_active_models(db)

    def setting(self, name):
        with self.connection() as db:
            row = db.execute("SELECT value FROM local_setting WHERE name = ?", (name,)).fetchone()
        return row["value"] if row else None

    def save_setting(self, name, value):
        with self.connection() as db:
            db.execute("INSERT OR REPLACE INTO local_setting VALUES (?, ?)", (name, value))

    def imports(self, trip_id):
        with self.connection() as db:
            self.trip_row(db, trip_id)
            rows = db.execute("SELECT data FROM source_import WHERE trip_id = ? ORDER BY rowid DESC", (trip_id,)).fetchall()
        return [json.loads(row["data"]) for row in rows]

    def add_import(self, trip_id, batch_id, data):
        with self.connection() as db:
            self.trip_row(db, trip_id)
            db.execute("INSERT OR IGNORE INTO source_import VALUES (?, ?, ?)", (batch_id, trip_id, encode(data)))

    def update_candidates(self, trip_id, candidates, analysis):
        with self.connection() as db:
            self.trip_row(db, trip_id)
            db.execute("UPDATE trip SET candidates = ?, analysis = ? WHERE id = ?", (encode(candidates), analysis, trip_id))

    @contextmanager
    def events_lock(self, trip_id):
        # Share the single flight across repository instances using the same DB.
        key = (str(self.path.resolve()), trip_id)
        with _EVENT_LOCKS_GUARD:
            lock = _EVENT_LOCKS.get(key)
            if lock is None:
                lock = Lock()
                _EVENT_LOCKS[key] = lock
        with lock:
            yield

    def events_snapshot(self, trip_id):
        with self.connection() as db:
            self.trip_row(db, trip_id)
            row = db.execute("SELECT data FROM events_snapshot WHERE trip_id = ?", (trip_id,)).fetchone()
        return json.loads(row["data"]) if row else None

    def save_events_snapshot(self, trip_id, items, status, state, *, failed_sources=()):
        """Keep failed refreshes without destroying the last usable event data."""
        if state not in {"success", "partial", "failed"}:
            raise ValueError("活动快照状态无效")
        now = self.now()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self.trip_row(db, trip_id)
            row = db.execute("SELECT data FROM events_snapshot WHERE trip_id = ?", (trip_id,)).fetchone()
            previous = json.loads(row["data"]) if row else {}
            old_items = previous.get("items", [])
            kept = []
            collected_at = now if state != "failed" else previous.get("collected_at")
            if state == "failed" or (state == "partial" and not items and old_items):
                kept = old_items
                items = []
                collected_at = previous.get("collected_at")
            elif state == "partial":
                failed = set(failed_sources)
                for item in old_items:
                    platforms = {record.get("platform") for record in item.get("evidence", []) if isinstance(record, dict)}
                    platforms.add(item.get("source"))
                    if platforms.intersection(failed):
                        kept.append(item)
            merged = {item["id"]: item for item in [*items, *kept]}
            # New versions of a matching event always win over retained evidence.
            merged.update({item["id"]: item for item in items})
            snapshot = {"items": list(merged.values()), "status": status,
                        "collected_at": collected_at, "attempted_at": now,
                        "state": state, "success": state != "failed",
                        "refresh_failed": state != "success", "preserved": bool(kept),
                        "revision": previous.get("revision", 0)+1}
            db.execute("INSERT OR REPLACE INTO events_snapshot VALUES (?, ?)", (trip_id, encode(snapshot)))
        return snapshot

    @staticmethod
    def visit_data(row):
        return {**dict(row), "visited_on": row["visited_on"] or None}

    def visits(self):
        with self.connection() as db:
            records = db.execute("SELECT * FROM visit ORDER BY COALESCE(NULLIF(visited_on,''),substr(created_at,1,10)) DESC, created_at DESC").fetchall()
        return [self.visit_data(row) for row in records]

    def add_visit(self, visit):
        fields = (visit.name, round(visit.lat, 6), round(visit.lng, 6), visit.visited_on.isoformat() if visit.visited_on else "")
        with self.connection() as db:
            db.execute("INSERT OR IGNORE INTO visit VALUES (?, ?, ?, ?, ?, ?)", (uuid4().hex, *fields, self.now()))
            row = db.execute("SELECT * FROM visit WHERE name = ? AND lat = ? AND lng = ? AND visited_on = ?", fields).fetchone()
        return self.visit_data(row)

    def delete_visit(self, visit_id):
        with self.connection() as db:
            return db.execute("DELETE FROM visit WHERE id = ?", (visit_id,)).rowcount == 1

    def save_ai_settings(self, base_url, model, api_key, fallback):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self._migrate_ai_models(db)
            row = db.execute("SELECT base_url, model, api_key FROM ai_settings WHERE id = 1").fetchone()
            current = dict(row) if row else (fallback or {})
            if not api_key and current.get("base_url") == base_url:
                api_key = current["api_key"]
            if not api_key:
                raise ValueError("请填写此 API 地址对应的密钥。")
            active = db.execute("SELECT value FROM local_setting WHERE name = 'active_text_model_id'").fetchone()
            if active and active["value"]:
                db.execute("UPDATE ai_model SET base_url = ?, model = ?, api_key = ? WHERE id = ?",
                           (base_url, model, api_key, active["value"]))
            else:
                model_id = uuid4().hex
                db.execute("INSERT INTO ai_model VALUES (?, ?, 'text', ?, ?, ?)", (model_id, model, base_url, model, api_key))
                db.execute("INSERT OR REPLACE INTO local_setting VALUES ('active_text_model_id', ?)", (model_id,))
            self._sync_active_models(db)

    def reset_ai_settings(self):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM ai_model")
            db.execute("DELETE FROM ai_settings WHERE id = 1")
            db.execute("DELETE FROM local_setting WHERE name IN ('active_text_model_id', 'active_image_model_id')")
            db.execute("INSERT OR REPLACE INTO local_setting VALUES ('ai_models_migrated', '1')")

    @staticmethod
    def now():
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def trip_row(db, trip_id):
        row = db.execute("SELECT * FROM trip WHERE id = ?", (trip_id,)).fetchone()
        if row is None:
            raise MissingTrip()
        return row

    def get(self, trip_id):
        with self.connection() as db:
            row = self.trip_row(db, trip_id)
            version = db.execute("SELECT review, route FROM version WHERE trip_id = ? AND number = ?",
                                 (trip_id, row["revision"])).fetchone()
            schedule = db.execute("SELECT revision, entries FROM schedule WHERE trip_id = ?", (trip_id,)).fetchone()
            events = db.execute("SELECT data FROM events_snapshot WHERE trip_id = ?", (trip_id,)).fetchone()
            locations = {item['place_id']: json.loads(item['data']) for item in db.execute(
                "SELECT place_id, data FROM place_location WHERE trip_id = ?", (trip_id,)).fetchall()}
        result = {
            "id": row["id"], "request": json.loads(row["request"]),
            "candidates": json.loads(row["candidates"]), "analysis": row["analysis"],
            "saved": bool(row["saved"]), "favorite": bool(row["favorite"]), "revision": row["revision"],
            "review": json.loads(version["review"]) if version else None,
            "route": json.loads(version["route"]) if version else None,
            "schedule": {"revision": schedule["revision"], "entries": json.loads(schedule["entries"])}
            if schedule else {"revision": 0, "entries": []},
            "events_snapshot": json.loads(events["data"]) if events else None,
        }
        def apply(place):
            update = locations.get(place.get('id'))
            if update:
                place.update(update)
        for place in result['candidates']:
            apply(place)
        for entry in result['schedule']['entries']:
            apply(entry['place'])
        for day in (result['route'] or {}).get('days', []):
            changed = {place['id'] for place in day.get('stops', []) if place.get('id') in locations and
                       (place.get('lat'), place.get('lng')) != (locations[place['id']]['lat'], locations[place['id']]['lng'])}
            for place in day.get('stops', []):
                apply(place)
            day['legs'] = [leg for leg in day.get('legs', []) if leg.get('from_id') not in changed and leg.get('to_id') not in changed]
        if result['events_snapshot']:
            for place in result['events_snapshot'].get('items', []):
                apply(place)
        return result

    def save_place_location(self, trip_id, place_id, location):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            self.trip_row(db, trip_id)
            db.execute("INSERT OR REPLACE INTO place_location VALUES (?, ?, ?)", (trip_id, place_id, encode(location)))
            db.execute("UPDATE schedule SET revision = revision + 1 WHERE trip_id = ?", (trip_id,))
            db.execute("UPDATE trip SET updated_at = ? WHERE id = ?", (self.now(), trip_id))
        return location

    def update_schedule(self, trip_id, revision, entries):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            trip = self.trip_row(db, trip_id)
            request = json.loads(trip["request"])
            if any(entry["day"] >= request["days"] for entry in entries):
                raise ValueError("请选择本次旅行内的日期。")
            start = date.fromisoformat(request["start_date"])
            for entry in entries:
                place = entry["place"]
                if place.get("event_start"):
                    day = (start + timedelta(days=entry["day"])).isoformat()
                    if not place["event_start"] <= day <= (place.get("event_end") or place["event_start"]):
                        raise ValueError("所选日期超出了活动公布的举办日期。")
            current = db.execute("SELECT revision FROM schedule WHERE trip_id = ?", (trip_id,)).fetchone()
            if revision != (current["revision"] if current else 0):
                raise StaleSchedule()
            for entry in entries:
                place = entry['place']
                if place.get('coordinate_datum') == 'WGS84' and place.get('location_source') and place.get('lat') is not None and place.get('lng') is not None:
                    location = {key: place[key] for key in ('lat','lng','coordinate_datum','location_source','location_url','address') if place.get(key) is not None}
                    db.execute("INSERT OR REPLACE INTO place_location VALUES (?, ?, ?)", (trip_id, place['id'], encode(location)))
            db.execute("INSERT OR REPLACE INTO schedule VALUES (?, ?, ?)", (trip_id, revision + 1, encode(entries)))
            db.execute("UPDATE trip SET updated_at = ? WHERE id = ?", (self.now(), trip_id))
        return {"revision": revision + 1, "entries": entries}

    def create(self, request, candidates, analysis):
        trip_id = uuid4().hex
        with self.connection() as db:
            db.execute("INSERT INTO trip (id, request, candidates, analysis, updated_at) VALUES (?, ?, ?, ?, ?)",
                       (trip_id, encode(request), encode(candidates), analysis, self.now()))
        return self.get(trip_id)

    def confirm(self, trip_id, review, route, schedule_revision, entries):
        revision = review["revision"]
        number = revision + 1
        now = self.now()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.trip_row(db, trip_id)
            if row["revision"] != revision:
                raise StaleReview()
            current = db.execute("SELECT revision FROM schedule WHERE trip_id = ?", (trip_id,)).fetchone()
            if schedule_revision != (current["revision"] if current else 0):
                raise StaleSchedule()
            db.execute("INSERT OR REPLACE INTO schedule VALUES (?, ?, ?)", (trip_id, schedule_revision + 1, encode(entries)))
            previous = db.execute("SELECT review FROM version WHERE trip_id = ? AND number = ?",
                                  (trip_id, revision)).fetchone()
            old_items = json.loads(previous["review"])["items"] if previous else json.loads(row["candidates"])
            old = {x["id"]: x for x in old_items if x["keep"]}
            kept = {x["id"]: x for x in review["items"] if x["keep"]}
            changes = [
                f"保留 {len(kept)} 项", f"增加 {len(kept.keys() - old.keys())} 项",
                f"移除 {len(old.keys() - kept.keys())} 项",
                f"调整 {sum(old[k]['minutes'] != kept[k]['minutes'] for k in old.keys() & kept.keys())} 项停留时间",
            ]
            if review["feedback"]:
                changes.append("含补充要求")
            db.execute("INSERT INTO version VALUES (?, ?, ?, ?, ?, ?)",
                       (trip_id, number, now, encode(review), encode(route), " · ".join(changes)))
            db.execute("UPDATE trip SET revision = ?, updated_at = ? WHERE id = ?", (number, now, trip_id))
        return self.get(trip_id)

    def set_saved(self, trip_id, *, favorite=False):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.trip_row(db, trip_id)
            schedule = db.execute("SELECT entries FROM schedule WHERE trip_id = ?", (trip_id,)).fetchone()
            if not row["revision"] and not (schedule and json.loads(schedule["entries"])):
                raise RouteRequired()
            db.execute("UPDATE trip SET saved = 1, favorite = ?, updated_at = ? WHERE id = ?",
                       (1-row["favorite"] if favorite else row["favorite"], self.now(), trip_id))
        return self.get(trip_id)

    def list_saved(self):
        with self.connection() as db:
            rows = db.execute("SELECT * FROM trip WHERE saved = 1 ORDER BY favorite DESC, updated_at DESC").fetchall()
        return [
            {"id": row["id"], "destination": request["destination"], "start_date": request["start_date"],
             "days": request["days"], "favorite": bool(row["favorite"]), "version_count": row["revision"]}
            for row in rows for request in [json.loads(row["request"])]
        ]

    def versions(self, trip_id):
        with self.connection() as db:
            self.trip_row(db, trip_id)
            rows = db.execute("SELECT number, created_at, summary FROM version WHERE trip_id = ? ORDER BY number DESC",
                              (trip_id,)).fetchall()
        return [dict(row) for row in rows]

    def version(self, trip_id, number):
        with self.connection() as db:
            trip = self.trip_row(db, trip_id)
            row = db.execute("SELECT * FROM version WHERE trip_id = ? AND number = ?", (trip_id, number)).fetchone()
        if row is None:
            raise MissingTrip()
        return {"number": number, "request": json.loads(trip["request"]),
                "review": json.loads(row["review"]), "route": json.loads(row["route"])}
