from flask import Blueprint, jsonify
from config import WeatherConfig
from services.warnings import read_warnings, Failure

warnings_bp = Blueprint('warnings', __name__)


@warnings_bp.get('/api/warnings')
def warnings():
    try:
        result = read_warnings(WeatherConfig.SERVICE_KEY)
    except (Failure, ValueError, TypeError, KeyError, OSError):
        return jsonify(error='unavailable'), 503
    return jsonify(result), 200, {'Cache-Control':'no-store'}
