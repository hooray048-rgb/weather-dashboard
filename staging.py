"""Isolated Render test entry point. Never imports the production center registry."""
import hmac
import os
from pathlib import Path

from flask import Flask, jsonify, redirect, request

from api.partners import partner_index
from api.region_weather import region_bp
from api.warnings import warnings_bp

app = Flask(__name__, static_folder=None)
app.json.ensure_ascii = False
app.register_blueprint(region_bp)
app.register_blueprint(warnings_bp)
ROOT = Path(__file__).resolve().parent
STATIC = ROOT / 'static'
EXAMPLES = partner_index(ROOT/'docs/partner_regions.example.csv', STATIC/'geo/regions.geojson')


@app.before_request
def require_login():
    if request.path == '/health':
        return None
    password = os.getenv('STAGING_PASSWORD')
    if not password:
        return 'Staging is disabled', 503
    auth = request.authorization
    if not (auth and auth.type == 'basic' and auth.username == 'tester' and
            hmac.compare_digest((auth.password or '').encode(), password.encode())):
        return 'Login required', 401, {'WWW-Authenticate':'Basic realm="Staging", charset="UTF-8"'}


@app.after_request
def private(response):
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return response


@app.get('/health')
def health():
    return jsonify(status='healthy')


@app.get('/')
def index():
    return redirect('/static/map.html')


@app.get('/api/partners')
def examples():
    return jsonify(EXAMPLES)


@app.get('/static/<path:name>')
def assets(name):
    if name == 'map.html':
        page = (STATIC/name).read_text(encoding='utf8')
        return page.replace('<html lang="ko">', '<html lang="ko" data-partners-first>').replace('<a href="/">← 물류센터 날씨</a>', '<strong>테스트 서버 · 가상 협력사 · 운영 사용 금지</strong>')
    if name not in ('map.css','region-map.js','live-weather.js') and not name.startswith(('vendor/leaflet/','geo/')):
        return 'Not found', 404
    if '..' in name.split('/'):
        return 'Not found', 404
    from flask import send_from_directory
    return send_from_directory(STATIC,name)
