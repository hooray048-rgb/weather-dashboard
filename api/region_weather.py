"""Bounded queries against the public district registry."""
import asyncio
import json
from pathlib import Path

import httpx
from flask import Blueprint, jsonify, request

from config import WeatherConfig
from services.weather_service import service, now_kst

region_bp = Blueprint('region_weather', __name__)
with (Path(__file__).resolve().parents[1] / 'static/geo/regions.geojson').open(encoding='utf8') as layer:
    GRIDS = {p['code']: (p['nx'], p['ny'])
             for p in (f['properties'] for f in json.load(layer)['features'])}


async def collect(codes, now):
    async with httpx.AsyncClient() as client:
        return await asyncio.wait_for(service.collect(
            client, WeatherConfig.SERVICE_KEY, {GRIDS[c] for c in codes}, now), 25)


@region_bp.post('/api/region-weather')
def region_weather():
    if not request.content_length or request.content_length > 512:
        return jsonify(error='size'), 400
    codes = request.get_json(silent=True)
    if not isinstance(codes, list) or not 1 <= len(codes) <= 3 or any(
            not isinstance(c, str) or c not in GRIDS for c in codes):
        return jsonify(error='invalid_regions'), 400
    if not WeatherConfig.SERVICE_KEY:
        return jsonify(error='configuration'), 503
    now = now_kst()
    try:
        results = asyncio.run(collect(codes, now))
    except asyncio.TimeoutError:
        return jsonify(error='timeout'), 504
    return jsonify(at=now.isoformat(), regions={c: results[GRIDS[c]] for c in codes}), 200, {'Cache-Control':'no-store'}
