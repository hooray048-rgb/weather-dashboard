from datetime import datetime, timedelta
import unittest
from unittest.mock import Mock

import httpx

from services.kma_client import KST, OBS, SHORT, VILLAGE, Failure, cycle, validate_origin
from services.weather_service import WeatherService

NOW = datetime(2027, 1, 2, 14, 14, tzinfo=KST)
BASE = cycle(SHORT, NOW)
GRID = (60,127)
ROW = dict(nx=60,ny=127,baseDate='20270102',baseTime='1410',category='T1H',
           fcstDate='20270102',fcstTime='1500',fcstValue='-4')


class ShortCycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_updated_wind_and_original_sky(self):
        def reply(req):
            self.assertEqual(req.url.params['base_time'],'1330')
            rows = [ROW, dict(ROW,category='WSD',baseTime='1400',fcstValue='6.9'),
                    dict(ROW,category='SKY',baseTime='1330',fcstValue='1')]
            return httpx.Response(200,json={'response':{'header':{'resultCode':'00'},
                'body':{'totalCount':3,'items':{'item':rows}}}})
        service = WeatherService(Mock())
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            snap = await service.get(client,'mock',SHORT,GRID,NOW)
            self.assertIsNone(snap.error)
            self.assertEqual(len(snap.rows()),3)
            self.assertIs(await service.get(client,'mock',SHORT,GRID,NOW),snap)

    def test_reject_wrong_times_and_grid(self):
        for change in [dict(nx=61),dict(ny=128),dict(baseTime='1420'),dict(baseTime='1320'),
                       dict(baseTime='1405'),dict(category='SKY'),dict(baseDate='20270101')]:
            with self.subTest(change=change), self.assertRaises(Failure):
                validate_origin(dict(ROW,**change),SHORT,GRID,BASE,NOW)
        for product in (OBS,VILLAGE):
            with self.assertRaises(Failure):
                validate_origin(ROW,product,GRID,cycle(product,NOW),NOW)

    def test_midnight(self):
        now = NOW.replace(hour=0)
        validate_origin(dict(ROW,baseTime=10),SHORT,GRID,cycle(SHORT,now),now)
        with self.assertRaises(Failure):
            validate_origin(dict(ROW,baseTime='0030'),SHORT,GRID,cycle(SHORT,now),now+timedelta(hours=1))

    async def test_lightning_first_page_does_not_discard_forecast(self):
        def reply(req):
            rows = [[dict(ROW,category='LGT',baseTime='1300')],
                    [dict(ROW,baseTime='1300'),dict(ROW,category='SKY',baseTime='1330'),
                     dict(ROW,category='REH',baseTime='1230')]]
            return httpx.Response(200,json={'response':{'header':{'resultCode':'00'},
                'body':{'totalCount':4,'items':{'item':rows[int(req.url.params['pageNo'])-1]}}}})
        service = WeatherService(Mock())
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            snap = await service.get(client,'mock',SHORT,GRID,BASE.replace(hour=14,minute=35))
        self.assertIsNone(snap.error)
        self.assertEqual([r['category'] for r in snap.rows()],['T1H','SKY'])

    def test_hourly_horizon_and_lightning_grid(self):
        self.assertFalse(validate_origin(dict(ROW,baseTime='1300',fcstTime='2000'),SHORT,GRID,BASE,NOW))
        with self.assertRaisesRegex(Failure,'wrong_grid'):
            validate_origin(dict(ROW,baseTime='1300',category='LGT',ny=130),SHORT,GRID,BASE,NOW)
