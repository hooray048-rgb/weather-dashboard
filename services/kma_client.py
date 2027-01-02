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


UPDATED_FIELDS = {'T1H', 'REH', 'UUU', 'VVV', 'VEC', 'WSD'}


def validate_origin(row, product, grid, base, now):
    if not isinstance(row, dict):
        raise Failure("invalid_items")
    if any(str(row.get(k)) != str(v) for k, v in zip(("nx", "ny"), grid)):
        raise Failure("wrong_grid")
    date = str(row.get("baseDate", ""))
    hour = str(row.get("baseTime", "")).zfill(4)
    if not re.fullmatch(r"[0-9]{12}", date + hour) or not str(row.get("baseTime", "")):
        raise Failure("invalid_base_time")
    try:
        issued = datetime.strptime(date + hour, "%Y%m%d%H%M").replace(tzinfo=KST)
    except ValueError:
        raise Failure("invalid_base_time") from None
    if product == SHORT and row.get('category') == 'LGT':
        # Lightning is not used in the dashboard. Still validate the grid above.
        return False
    if issued == base:
        return True
    if product != SHORT:
        raise Failure("wrong_cycle")
    # A same-hour HH00 record is usable only within its own forecast horizon.
    if issued == base - timedelta(minutes=30):
        try:
            forecast = datetime.strptime(str(row["fcstDate"]) + str(row["fcstTime"]).zfill(4),
                                         "%Y%m%d%H%M").replace(tzinfo=KST)
        except (KeyError, ValueError):
            raise Failure("invalid_items") from None
        return forecast.minute == 0 and base < forecast <= issued + timedelta(hours=6)
    # The guide identifies only temperature, humidity and wind as ten-minute updates.
    field = row.get("category")
    if (isinstance(field, str) and field in UPDATED_FIELDS
            and base < issued < base + timedelta(hours=1)
            and issued <= now and issued.minute % 10 == 0):
        return True
    # Only normalized timestamps and known field codes may reach the UI.
    name = field if isinstance(field, str) and field in UPDATED_FIELDS | {"SKY","PTY","LGT","RN1","POP"} else "other"
    raise Failure(f"wrong_cycle:{name}:{issued:%m%d-%H%M}")


async def request(client, key, product, grid, base, reserve, *, now=None):
    if not key:
        raise Failure("configuration")
    date, hour = base.strftime("%Y%m%d"), base.strftime("%H%M")
    data = []
    received = 0
    rejected = None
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
            try:
                if validate_origin(row, product, grid, base, now or datetime.now(KST)):
                    data.append(row)
            except Failure as exc:
                if product != SHORT or not exc.code.startswith("wrong_cycle:"):
                    raise
                rejected = exc
        received += len(rows)
        if received == total:
            if not data:
                raise rejected or Failure("missing")
            return data
        if received > total:
            break
    raise Failure("incomplete_pages")
