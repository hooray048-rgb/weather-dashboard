"""National warning feed. District links are candidates, never an all-clear."""
import csv
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
import threading
import time

import httpx

from services.kma_client import Failure, KST
from services.weather_service import now_kst, service

BASE = 'https://apis.data.go.kr/1360000/WthrWrnInfoService/'
STATUS, CODES, PRE = 'getPwnStatus', 'getPwnCd', 'getWthrPwn'
TYPES = dict(zip('1 2 3 4 5 6 7 8 9 12 13'.split(),
                 '강풍 호우 한파 건조 폭풍해일 풍랑 태풍 대설 황사 폭염 열대야'.split()))
LEVELS = {'0':'주의보', '1':'경보', '2':'중대경보'}
DATA = Path(__file__).resolve().parents[1] / 'data'
with (DATA/'warning_zones.csv').open(encoding='utf8') as f:
    ZONES = {r['code']:r for r in csv.DictReader(f)}
LINKS = {}
with (DATA/'warning_links.csv').open(encoding='utf8') as f:
    for row in csv.DictReader(f):
        LINKS.setdefault(row['zone'], []).append(row['district'])


def stamp(value):
    return datetime.strptime(str(value), '%Y%m%d%H%M').replace(tzinfo=KST)


# Serialized by read_warnings. Cache only complete, closed KST days.
_closed_days = {}


def fetch(client, key, product, now, diagnostics=None):
    if product != CODES:
        return _pages(client, key, product, now, iter(range(10)))
    # Bound each five-minute refresh to 30 requests (8640/day before restarts).
    remaining = iter(range(30))
    if diagnostics is None:
        diagnostics = []
    days = [(now-timedelta(days=i)).strftime('%Y%m%d') for i in range(7)]
    for date in list(_closed_days):
        if date not in days or _closed_days[date][0] <= time.monotonic():
            del _closed_days[date]
    result = []
    deadline = time.monotonic()+30
    for date in days:
        if date in _closed_days:
            _, rows, notes = _closed_days[date]
        else:
            notes = []
            rows = _pages(client, key, product, now, remaining, date, deadline, notes)
            if any(str(r.get('tmFc',''))[:8] != date for r in rows):
                raise Failure('wrong_day')
            if date != days[0]:
                _closed_days[date] = (time.monotonic()+3600, rows, notes)
        diagnostics.extend(notes)
        result.extend(rows)
    return result


def _pages(client, key, product, now, remaining, date=None, deadline=None, notes=None):
    params = dict(serviceKey=key, dataType='JSON', numOfRows=1000)
    if product == PRE:
        params['stnId'] = 108
    if date:
        params.update(fromTmFc=date,toTmFc=date)
    elif product != STATUS:
        params.update(fromTmFc=(now-timedelta(days=6)).strftime('%Y%m%d'), toTmFc=now.strftime('%Y%m%d'))
    result = []
    expected = None
    seen = set()
    received = 0
    overflow = False

    def finish():
        if notes is not None and received != expected:
            notes.append(dict(day=date, reported=expected, received=received, unique=len(result)))
        return result

    for page, _ in enumerate(remaining, 1):
        if deadline and time.monotonic() >= deadline:
            raise Failure('time_limit')
        service.budget.reserve(product)
        response = client.get(BASE+product, params=dict(params, pageNo=page))
        try:
            obj = response.json()
        except ValueError:
            raise Failure('http_'+str(response.status_code) if not response.is_success else 'format') from None
        payload = obj.get('response', {})
        header = obj.get('OpenAPI_ServiceResponse', {}).get('cmmMsgHeader', {})
        code = str(header.get('returnReasonCode') or payload.get('header', {}).get('resultCode'))
        if overflow and code == '03' and response.is_success:
            return finish()
        if code == '03' and page == 1 and response.is_success:
            return []
        if code not in ('00','0') or not response.is_success:
            raise Failure(code if re.fullmatch(r'\d{2}',code) else 'http_'+str(response.status_code))
        body = payload['body']
        total = int(body['totalCount'])
        if int(body.get('pageNo',page)) != page:
            raise Failure('wrong_page')
        if total < 0:
            raise Failure('invalid')
        if overflow and total in (0, expected) and 'items' in body:
            container = body['items']
            if container in (None, '', {}, []) or (isinstance(container,dict) and container.get('item') in ([],None,'')):
                return finish()
        if expected is not None and total != expected:
            raise Failure('count_changed')
        expected = total
        if not total and page == 1 and not (body.get('items') or {}).get('item'):
            return []
        items = body['items']['item']
        if isinstance(items, dict):
            items = [items]
        if not items or not isinstance(items, list) or not all(isinstance(i,dict) for i in items):
            raise Failure('invalid')
        received += len(items)
        before = len(result)
        for item in items:
            # Preserve all fields, including command, cancellation and station.
            signature = json.dumps(item, sort_keys=True, ensure_ascii=False)
            if signature not in seen:
                seen.add(signature)
                result.append(item)
        if len(result) == before:
            raise Failure('repeat_page')
        if received == total and (product != CODES or len(result) == total):
            return finish()
        if received >= total:
            if product != CODES:
                raise Failure('count_exceeded')
            # Never truncate a release event at the advertised row count.
            # Require a terminal empty page before accepting excess rows.
            overflow = True
    raise Failure('page_limit')


def events(rows, now):
    active, history = {}, []
    for r in sorted(rows, key=lambda x: (stamp(x['tmFc']), int(x.get('tmSeq') or 0))):
        zone, kind, cmd = str(r['areaCode']), str(r['warnVar']), str(r['command'])
        issued = stamp(r['tmFc'])
        if str(r.get('cancel',0)) == '1' or issued > now:
            continue
        key = zone, kind
        info = ZONES.get(zone)
        if not info or kind not in TYPES or cmd not in ('1','2','3','6','7','8'):
            raise Failure('unknown_event')
        if not stamp(info['start']) <= now < stamp(info['end']):
            continue
        release = cmd in ('2','8')
        effective = r.get('endTime' if release else 'startTime')
        if not effective and cmd in ('1','7','2','8'):
            raise Failure('missing_time')
        start = stamp(effective) if effective else issued
        record = dict(area=info['name'], zone=zone, kind=TYPES[kind], issued=issued.isoformat(),
                      effective=start.isoformat(), command=cmd, codes=LINKS.get(zone, []))
        history.append(record)
        if start > now:
            continue
        if release:
            active.pop(key, None)
            continue
        level = str(r.get('warnStress', ''))
        if level not in LEVELS:
            raise Failure('unknown_level')
        if cmd in ('3','6') and not effective and key not in active:
            continue
        active[key] = dict(record, level=int(level), title=TYPES[kind]+LEVELS[level])
    return list(active.values()), history[::-1]


def latest(rows, now):
    return max((r for r in rows if stamp(r['tmFc']) <= now),
               key=lambda r:(stamp(r['tmFc']),int(r.get('tmSeq') or 0)), default={})


def mentions(line, area):
    return bool(re.search(r'(?<![가-힣])'+re.escape(area)+r'(?![가-힣])', line))


def preliminary_hits(bulletin, now):
    hits = []
    kind = None
    for line in bulletin.splitlines():
        if '예비특보' in line:
            kind = next((name for name in TYPES.values() if name in line), None)
        if not kind or ':' not in line or '해제' in line or '취소' in line:
            continue
        timing, areas = line.split(':', 1)
        for zone, codes in LINKS.items():
            info = ZONES[zone]
            area = info['name']
            if area == '광주' or not mentions(areas, area):
                continue
            if stamp(info['start']) <= now < stamp(info['end']):
                hits.append(dict(area=area, zone=zone, codes=codes, level=-1,
                                 title=kind+' 예비특보', expected=timing.strip()))
    return hits


def assemble(feeds, now):
    status = latest(feeds.get(STATUS, []), now)
    pre = latest(feeds.get(PRE, []), now)
    text = str(status.get('t6') or '').strip()
    valid = bool(text and status.get('tmEf') and now-timedelta(days=7) <= stamp(status['tmEf']) <= now)
    active, history = events(feeds.get(CODES, []), now)
    # Only highlight matching official text and effective coded events.
    hits = [a for a in active if valid and any(
        mentions(line,a['area']) and a['title'] in line and '해제' not in line
        for line in text.splitlines())]
    if valid and CODES in feeds:
        hits.extend(preliminary_hits(status.get('t7') or '',now))
    return dict(checked=now.isoformat(), issued=status.get('tmFc'), effective=status.get('tmEf'),
                bulletin=text, preliminary=status.get('t7') or '',
                preview=pre.get('pwn') or '', previewAt=pre.get('tmFc'),
                history=history[:50], alerts=hits, available=valid and CODES in feeds,
                missing=[p for p in (STATUS,CODES,PRE) if p not in feeds],
                unmatched=len(active)-sum(h["level"] >= 0 for h in hits))


_lock = threading.Lock()
_cache = None
_expiry = 0


def read_warnings(key):
    global _cache, _expiry
    if not key:
        raise Failure('configuration')
    with _lock:
        if time.monotonic() < _expiry:
            return _cache
        now = now_kst()
        feeds, checks, diagnostics = {}, {}, []
        with httpx.Client(timeout=5, follow_redirects=False) as client:
            for product in (STATUS,CODES,PRE):
                try:
                    feeds[product] = fetch(client,key,product,now,diagnostics)
                    checks[product] = 'ok' if feeds[product] else 'empty'
                except Failure as exc:
                    checks[product] = exc.code
                except httpx.HTTPError:
                    checks[product] = 'network'
                except (ValueError, KeyError, TypeError, AttributeError):
                    checks[product] = 'format'
        for product in list(feeds):
            try:
                assemble({product:feeds[product]},now)
            except (Failure, ValueError, KeyError, TypeError, AttributeError) as exc:
                feeds.pop(product)
                checks[product] = exc.code if isinstance(exc, Failure) else 'format'
        result = assemble(feeds,now)
        result['checks'] = checks
        result['countNotes'] = diagnostics
        _cache, _expiry = result, time.monotonic()+300
        return result
