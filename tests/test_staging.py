import os
import secrets
import unittest
from unittest.mock import patch

from staging import app


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.auth = ('tester', secrets.token_hex(18))
        env = patch.dict(os.environ, STAGING_PASSWORD=self.auth[1])
        env.start()
        self.addCleanup(env.stop)

    def test_access(self):
        self.assertEqual(self.client.get('/health').status_code,200)
        for route in ('/','/static/map.html','/api/partners','/api/warnings'):
            self.assertEqual(self.client.get(route).status_code,401)
        self.assertEqual(self.client.post('/api/region-weather',json=['11110']).status_code,401)
        del os.environ['STAGING_PASSWORD']
        self.assertEqual(self.client.get('/',auth=self.auth).status_code,503)

    def test_isolation(self):
        for route in ('/api/weather/all','/static/app.js','/static/geo/../app.js'):
            self.assertEqual(self.client.get(route,auth=self.auth).status_code,404)
        response = self.client.get('/static/map.html',auth=self.auth)
        self.assertIn('운영 사용 금지',response.text)
        self.assertIn('data-partners-first',response.text)
        self.assertTrue(response.cache_control.no_store)
        from api.region_weather import GRIDS
        partners = self.client.get('/api/partners',auth=self.auth).json
        self.assertEqual(len(partners),4)
        self.assertEqual(len({GRIDS[c] for c in partners[2]['codes']}),2)

    @patch('services.warnings._expiry',0)
    @patch('services.warnings._cache',None)
    @patch('api.warnings.WeatherConfig.SERVICE_KEY','mock')
    @patch('services.warnings.fetch')
    def test_diagnostics(self,fetch):
        from services.warnings import Failure
        fetch.side_effect = [[], Failure('10'), ValueError('sensitive')]
        r = self.client.get('/api/warnings',auth=self.auth)
        self.assertEqual(r.json['checks'],dict(getPwnStatus='empty',getPwnCd='10',getWthrPwn='format'))
        self.assertNotIn('sensitive',r.text)
