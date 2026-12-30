"""Server-only partner coverage import. Never log source field values."""
import csv
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(repr=False)
class Coverage:
    centers: dict[str, str] = field(default_factory=dict)
    partners: dict[str, str] = field(default_factory=dict)
    regions: dict[str, tuple[str, str]] = field(default_factory=dict)
    assignments: set[tuple[str, str, str]] = field(default_factory=set)
    duplicate_rows: list[tuple[int, int]] = field(default_factory=list)
    review_rows: dict[str, list[int]] = field(default_factory=dict)
    inactive: int = 0

    def region_codes(self, partner_id):
        return {code for _, partner, code in self.assignments if partner == partner_id}

    def require_ready(self):
        if self.review_rows:
            raise ValueError("같은 행정구역에 서로 다른 코드가 있습니다.")
        return self


def _bind(index, key, value, line):
    if index.setdefault(key, value) != value:
        raise ValueError(f"{line}행 식별자와 명칭 또는 소속이 일치하지 않습니다.")


def _approved_aliases():
    path = Path(__file__).resolve().parents[1] / "data" / "region_aliases.csv"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return {row["원코드"]: row for row in csv.DictReader(stream)}


def load_coverage(path, *, review=False):
    region_aliases = _approved_aliases()
    result = Coverage()
    seen = {}
    names = defaultdict(set)
    lines = defaultdict(list)
    aliases = {"지역팀": "팀", "시군구": "시군구명"}
    required = ("팀", "물류센터", "협력사코드", "협력사명", "시도", "시군구명", "시군구코드")
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        headers = [aliases.get(v.strip(), v.strip()) for v in next(reader, [])]
        if len(set(headers)) != len(headers) or not set(required).issubset(headers):
            raise ValueError("필수 열 누락 또는 열 이름 중복")
        for row in reader:
            line = reader.line_num
            if not any(v.strip() for v in row):
                continue
            if len(row) != len(headers):
                raise ValueError(f"{line}행 열 개수 오류")
            record = dict(zip(headers, (v.strip() for v in row)))
            active = record.get("사용여부", "Y").upper()
            if active == "N":
                result.inactive += 1
                continue
            if active != "Y" or not all(record[k] for k in required):
                raise ValueError(f"{line}행 사용여부 또는 필수값 오류")
            team, center, partner, name, province, district, code = (record[k] for k in required)
            if not re.fullmatch("[0-9]{5}", code):
                raise ValueError(f"{line}행 시군구코드는 숫자 5자리여야 합니다.")
            alias = region_aliases.get(code)
            if alias:
                if (province, district) != (alias["원시도"], alias["시군구명"]):
                    raise ValueError(f"{line}행 폐지코드의 원래 지역명 불일치")
                province, code = alias["현행시도"], alias["현행코드"]
            region = (province, district)
            _bind(result.centers, center, team, line)
            _bind(result.partners, partner, name, line)
            _bind(result.regions, code, region, line)
            names[region].add(code)
            lines[code].append(line)
            key = center, partner, code
            if key in seen:
                result.duplicate_rows.append((seen[key], line))
                continue
            seen[key] = line
            result.assignments.add(key)

    if not result.assignments:
        raise ValueError("사용 중인 관할지역이 없습니다.")
    result.review_rows = {c: lines[c] for codes in names.values() if len(codes) > 1 for c in codes}
    return result if review else result.require_ready()
