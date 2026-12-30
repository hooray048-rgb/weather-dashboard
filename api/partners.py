"""Read protected coverage only on explicit request."""
import csv
import hmac
import json
import os
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from services.master_service import load_coverage

partners_bp = Blueprint("partners", __name__)


def partner_index(path, layer):
    coverage = load_coverage(path)
    with Path(layer).open(encoding="utf8") as stream:
        properties = [f["properties"] for f in json.load(stream)["features"]]
    regions = {p["code"]: (p["province"], p["district"]) for p in properties}
    if any(regions.get(k) != v for k, v in coverage.regions.items()):
        raise ValueError("지도와 관할 자료 불일치")
    return [dict(id=pid, name=name, codes=sorted(coverage.region_codes(pid)))
            for pid, name in sorted(coverage.partners.items())]


@partners_bp.get("/api/partners")
def partners():
    path = os.getenv("PARTNER_CSV")
    password = os.getenv("PARTNER_PASSWORD")
    headers = {"Cache-Control": "private, no-store"}
    if not path or not password:
        return jsonify(error="disabled"), 503, headers
    auth = request.authorization
    if not (auth and auth.type == "basic" and auth.username == "partner"
            and hmac.compare_digest((auth.password or "").encode(), password.encode())):
        return jsonify(error="login"), 401, {**headers, "WWW-Authenticate": 'Basic realm="Partners", charset="UTF-8"'}
    try:
        result = partner_index(path, Path(current_app.static_folder) / "geo/regions.geojson")
    except (OSError, ValueError, csv.Error, KeyError):
        return jsonify(error="invalid"), 503, headers
    return jsonify(result), 200, headers
