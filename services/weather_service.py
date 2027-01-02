"""Single-worker cache shared across Flask threads and their asyncio loops."""
import asyncio
import csv
import re
from concurrent.futures import Future
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import sqlite3
import threading
import zlib

from services.kma_client import KST, OBS, SHORT, VILLAGE, PRODUCTS, Failure, cycle, request


def now_kst():
    return datetime.now(KST)


class Budget:
    def __init__(self, path, limit=10000):
        self.path = Path(path)
        self.limit = limit

    def reserve(self, product):
        day = now_kst().date().isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS usage(day, product, calls INTEGER, PRIMARY KEY(day,product))")
            db.execute("INSERT OR IGNORE INTO usage VALUES(?,?,0)", (day, product))
            changed = db.execute("UPDATE usage SET calls=calls+1 WHERE day=? AND product=? AND calls<?",
                                 (day, product, self.limit))
            if changed.rowcount != 1:
                raise Failure("quota_limited")


@dataclass(frozen=True)
class Snapshot:
    issued: datetime
    fetched: datetime | None
    payload: bytes = b""
    error: str | None = None

    def rows(self):
        return json.loads(zlib.decompress(self.payload)) if self.payload else []

    def metadata(self):
        return dict(issued_at=self.issued.isoformat(),
                    fetched_at=self.fetched.isoformat() if self.fetched else None,
                    status=("stale" if self.payload else "error") if self.error else "fresh",
                    error=self.error)


class WeatherService:
    def __init__(self, budget):
        self.budget = budget
        self.lock = threading.Lock()
        self.cache = {}
        self.inflight = {}
        self.cooldown = {}
        self.slots = threading.BoundedSemaphore(3)

    async def get(self, client, key, product, grid, now):
        if product not in PRODUCTS or not (1 <= grid[0] <= 149 and 1 <= grid[1] <= 253):
            raise ValueError("invalid product or grid")
        base = cycle(product, now)
        identity = product, grid
        with self.lock:
            previous = self.cache.get(identity)
            if previous and previous.issued == base:
                return previous
            task_key = identity, base
            pending = self.inflight.get(task_key)
            if pending is None:
                self.inflight[task_key] = Future()
        if pending is not None:
            return await asyncio.shield(asyncio.wrap_future(pending))

        result = Snapshot(base, None, error="interrupted")
        try:
            while not self.slots.acquire(blocking=False):
                await asyncio.sleep(0.05)
            try:
                for target in (product, identity):
                    until, code = self.cooldown.get(target, (now, None))
                    if now < until:
                        raise Failure(code)
                rows = await request(client, key, product, grid, base, self.budget.reserve, now=now)
                validate(rows, product)
                result = Snapshot(base, now_kst(), zlib.compress(json.dumps(rows).encode()))
                with self.lock:
                    if identity not in self.cache or self.cache[identity].issued <= base:
                        self.cache[identity] = result
            finally:
                self.slots.release()
        except Failure as error:
            code = error.code
            global_error = code in {"10", "11", "12", "20", "21", "22", "30", "31", "32", "configuration"}
            if code in {"22", "quota_limited"}:
                until = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                self.cooldown[product] = until, code
            elif code != "configuration":
                target = product if global_error else identity
                if self.cooldown.get(target, (now,))[0] <= now:
                    self.cooldown[target] = now + timedelta(seconds=300 if global_error else 60), code
            expiry = timedelta(hours=6 if product == VILLAGE else 2)
            if previous and timedelta(0) < now - previous.issued <= expiry:
                result = replace(previous, error=code)
            else:
                result = Snapshot(base, None, error=code)
        finally:
            with self.lock:
                future = self.inflight.pop(task_key)
            future.set_result(result)
        return result

    async def collect_registered(self, client, key, path, selected, now=None):
        """Read the stage 2 registry. Only collect explicitly selected cells."""
        with Path(path).open(encoding="utf-8-sig", newline="") as f:
            allowed = {(int(row["nx"]), int(row["ny"])) for row in csv.DictReader(f)}
        grids = set(selected)
        if not grids.issubset(allowed):
            raise ValueError("unregistered grid")
        return await self.collect(client, key, grids, now)

    async def collect(self, client, key, grids, now=None):
        now = (now or now_kst()).astimezone(KST)
        unique = sorted(set(grids))
        if len(unique) > 240:
            raise ValueError("grid limit")
        queue = iter(unique)
        output = {}

        async def worker():
            for grid in queue:
                results = {}
                for product in PRODUCTS:
                    results[product] = await self.get(client, key, product, grid, now)
                output[grid] = combine(results, now)

        await asyncio.gather(*(worker() for _ in range(3)))
        return output


service = WeatherService(Budget(Path(__file__).resolve().parents[1] / "instance/kma.sqlite3"))


def valid_time(row):
    return datetime.strptime(row["fcstDate"] + row["fcstTime"], "%Y%m%d%H%M").replace(tzinfo=KST)


def value_of(category, raw):
    if raw in (None, "", "null", "-"):
        return None
    if category in ("PCP", "SNO", "RN1") and raw in ("강수없음", "적설없음"):
        return 0
    try:
        number = float(raw)
    except (ValueError, TypeError):
        if category in ("PCP", "SNO", "RN1") and isinstance(raw, str):
            if re.fullmatch(r"\d+(?:\.\d+)?(?:~\d+(?:\.\d+)?)?\s*(?:mm|cm)(?:\s*(?:미만|이상))?", raw):
                return raw
        return None
    return number if math.isfinite(number) and abs(number) < 900 else None


def validate(rows, product):
    seen = set()
    usable = False
    try:
        for row in rows:
            stamp = None if product == OBS else valid_time(row)
            category = row["category"]
            if not isinstance(category, str) or (stamp, category) in seen:
                raise Failure("invalid_items")
            seen.add((stamp, category))
            raw = row["obsrValue" if product == OBS else "fcstValue"]
            if value_of(category, raw) is not None:
                usable = True
    except (KeyError, TypeError, ValueError):
        raise Failure("invalid_items") from None
    if not usable:
        raise Failure("missing")


def combine(results, now):
    observation, hours = {}, {}
    coverage = {SHORT: {}, VILLAGE: {}}
    end = (now + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
    for product in (OBS, VILLAGE, SHORT):
        snap = results[product]
        for row in snap.rows():
            cat = row["category"]
            value = value_of(cat, row["obsrValue" if product == OBS else "fcstValue"])
            if cat == "T1H":
                cat = "TMP"
            if product == OBS:
                observation[cat] = value
                continue
            stamp = valid_time(row)
            if not now <= stamp < end:
                continue
            if product == SHORT and stamp > snap.issued + timedelta(hours=6):
                continue
            hour = hours.setdefault(stamp.isoformat(), {})
            if cat == "RN1":
                cat = "PCP"
            if value is not None:
                coverage[product].setdefault(stamp, set()).add(cat)
            if cat in hour and hour[cat]["value"] is not None and (value is None or snap.error):
                continue
            hour[cat] = dict(value=value, source=product)
    metadata = {product: snap.metadata() for product, snap in results.items()}
    # Keep the request cycle for caching and expose actual returned times separately.
    bases = sorted({str(r["baseDate"]) + str(r["baseTime"]).zfill(4)
                    for r in results[SHORT].rows()})
    if bases:
        metadata[SHORT]["response_times"] = [
            datetime.strptime(t,"%Y%m%d%H%M").replace(tzinfo=KST).isoformat() for t in bases]
    for product, info in metadata.items():
        if info["status"] != "fresh":
            continue
        if product == OBS:
            required = ("TMP", "RN1", "WSD", "REH", "PTY")
            partial = any(observation.get(cat) is None for cat in required)
        else:
            required = {"TMP", "PTY", "SKY", "REH", "WSD"}
            if product == VILLAGE:
                required |= {"POP", "PCP", "SNO"}
            first = now.replace(minute=0, second=0, microsecond=0)
            if first < now:
                first += timedelta(hours=1)
            last = end if product == VILLAGE else min(end, results[product].issued + timedelta(hours=6))
            partial = not coverage[product]
            while first < last and not partial:
                partial = not required.issubset(coverage[product].get(first, set()))
                first += timedelta(hours=1)
        if partial:
            info["status"] = "partial"
    return dict(sources=metadata, observation=observation, hourly=dict(sorted(hours.items())))
