"""KMA public data portal. Never propagate request URLs or upstream messages."""
import asyncio
from datetime import datetime, timedelta, timezone
import logging
import re

import httpx

KST = timezone(timedelta(hours=9))
OBS = "getUltraSrtNcst"
SHORT = "getUltraSrtFcst"
VILLAGE = "getVilageFcst"
PRODUCTS = (OBS, SHORT, VILLAGE)
ROOT = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/"


class _HideQuery(logging.Filter):
    def filter(self, record):
        return "apis.data.go.kr" not in record.getMessage()


# HTTPX logs full URLs at INFO. httpcore can log raw request targets at DEBUG.
for logger in ("httpx", "httpcore.http11", "httpcore.http2"):
    logging.getLogger(logger).addFilter(_HideQuery())


def cycle(product, now):
    t = now.astimezone(KST) - timedelta(minutes=45 if product == SHORT else 10)
    if product == VILLAGE:
        t -= timedelta(hours=(t.hour - 2) % 3)
    return t.replace(minute=30 if product == SHORT else 0, second=0, microsecond=0)


class Failure(Exception):
    def __init__(self, code, retry=False):
        super().__init__(code)
        self.code = code
        self.retry = retry


def decode(response):
    if response.status_code >= 500:
        raise Failure("upstream", True)
    if response.status_code == 429:
        raise Failure("22")
    try:
        obj = response.json()
        header = obj.get("OpenAPI_ServiceResponse", {}).get("cmmMsgHeader", {})
        payload = obj.get("response", {})
        code = str(header.get("returnReasonCode") or payload.get("header", {}).get("resultCode"))
        if code != "00":
            raise Failure(code if re.fullmatch(r"\d{2}", code) else "invalid_response",
                          code in {"04", "05"})
        body = payload["body"]
        rows = body["items"]["item"]
        if not response.is_success or not isinstance(rows, list) or not rows:
            raise Failure("missing")
        return rows, int(body.get("totalCount", len(rows)))
    except (AttributeError, KeyError, ValueError, TypeError):
        raise Failure("invalid_response") from None


async def request(client, key, product, grid, base, reserve):
    if not key:
        raise Failure("configuration")
    date, hour = base.strftime("%Y%m%d"), base.strftime("%H%M")
    data = []
    for page in range(1, 6):
        params = dict(serviceKey=key, pageNo=page, numOfRows=1000, dataType="JSON",
                      base_date=date, base_time=hour, nx=grid[0], ny=grid[1])
        for attempt in range(2):
            reserve(product)
            try:
                response = await client.get(ROOT + product, params=params, timeout=15,
                                            follow_redirects=False)
                rows, total = decode(response)
                break
            except httpx.TransportError:
                if attempt:
                    raise Failure("network") from None
            except Failure as error:
                if attempt or not error.retry:
                    raise
            await asyncio.sleep(0.5)
        for row in rows:
            if not isinstance(row, dict) or any(str(row.get(k, "")) != str(v) for k, v in
                    (("baseDate", date), ("baseTime", hour), ("nx", grid[0]), ("ny", grid[1]))):
                raise Failure("wrong_cycle_or_grid")
        data.extend(rows)
        if len(data) == total:
            return data
        if len(data) > total:
            break
    raise Failure("incomplete_pages")
