"""Street tiles requested by the map, with a bounded cache beside the trip database."""
import json
import re
import sqlite3
from contextlib import closing
from io import BytesIO
from pathlib import Path
from time import time

import httpx
from PIL import Image


SOURCES = {
    "amap": "https://webst01.is.autonavi.com/appmaptile?style=7&x={x}&y={y}&z={z}",
    "osm": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    "carto": "https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png",
}
MAINLAND = json.loads(Path(__file__).with_name("mainland_coverage.json").read_text())


def mainland_point(lat, lng):
    if not (18 <= lat <= 54 and 73 <= lng <= 135):
        return False
    for ring in MAINLAND:
        inside = False
        x1, y1 = ring[-1]
        for x2, y2 in ring:
            if (y1 > lat) != (y2 > lat) and lng < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
                inside = not inside
            x1, y1 = x2, y2
        if inside:
            return True
    return False


class MapTiles:
    def __init__(self, directory, client):
        self.path = directory / "map-tiles.sqlite3"
        self.client = client
        self.retry_after = {}
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS tile (
                source TEXT, z INTEGER, x INTEGER, y INTEGER, expires REAL, image BLOB,
                PRIMARY KEY(source,z,x,y))""")

    def get(self, source, z, x, y):
        key = (source, z, x, y)
        now = time()
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT image,expires FROM tile WHERE (source,z,x,y)=(?,?,?,?)", key).fetchone()
            if row and row[1] > now:
                return row[0], "street", int(row[1] - now)
            if self.retry_after.get(source, 0) <= now:
                url = SOURCES[source].format(z=z, x=x, y=y)
                try:
                    response = self.client.get(url)
                    response.raise_for_status()
                    data = response.content
                    with Image.open(BytesIO(data)) as img:
                        if img.format != "PNG" or img.size != (256, 256):
                            raise ValueError("Unexpected street tile")
                        img.verify()
                    directives = response.headers.get("cache-control", "").lower()
                    match = re.search(r"(?:^|,\s*)max-age=(\d+)", directives)
                    ttl = int(match[1]) if match else 7 * 86400
                    if "no-store" in directives or "no-cache" in directives or "private" in directives:
                        ttl = 0
                    if ttl > 0:
                        with db:
                            db.execute("INSERT OR REPLACE INTO tile VALUES (?,?,?,?,?,?)", (*key, now + ttl, data))
                            db.execute("""DELETE FROM tile WHERE rowid IN (
                                SELECT rowid FROM tile ORDER BY rowid DESC LIMIT -1 OFFSET 2048)""")
                    return data, "street", ttl
                except (httpx.HTTPError, OSError, ValueError):
                    self.retry_after[source] = now + 8
            # Only fresh tiles may be reused. Crop the correct quadrant of a previously viewed area.
            for levels in range(1, min(4, z) + 1):
                parent = (source, z - levels, x >> levels, y >> levels, now)
                row = db.execute("SELECT image FROM tile WHERE (source,z,x,y)=(?,?,?,?) AND expires>?", parent).fetchone()
                if row:
                    size = 256 >> levels
                    left, top = (x % (1 << levels)) * size, (y % (1 << levels)) * size
                    with Image.open(BytesIO(row[0])) as image:
                        fragment = image.convert("RGB").crop((left, top, left + size, top + size))
                        out = BytesIO()
                        fragment.resize((256, 256), Image.Resampling.BILINEAR).save(out, format="PNG")
                    return out.getvalue(), "overview", 0
        return None
