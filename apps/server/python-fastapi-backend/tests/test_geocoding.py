"""百度地理编码兜底测试 —— 不打真实网络，只锁口径

三条最容易做错的地方：
- 返回的是 GCJ02，必须纠偏成 WGS84（拉萨偏移约 150 m / 300 m，不纠偏任务点整体挪街区）；
- 百度查不到时**不报错**，而是返回 `confidence=20 / level=城市` 的兜底坐标
  （实测「垂琼村」偏差 177 km），必须过滤成 miss，不能当成真实落点；
- 没配凭证 ≠ 查无此地，`enabled=False` 时调用方要能区分。
"""

from src.services.geocoding import BaiduGeocoder, GeocodeHit, GeocodeMiss
from src.services.geocoding.service import bd09_to_gcj02, gcj02_to_wgs84

# 布达拉宫：百度返回的 gcj02 与 OSM 的 wgs84 实测值
GCJ_LNG, GCJ_LAT = 91.11848669694725, 29.654459503954585
WGS_LNG, WGS_LAT = 91.116927, 29.657167


def _body(**over) -> dict:
    result = {
        "location": {"lng": GCJ_LNG, "lat": GCJ_LAT},
        "precise": 1, "confidence": 75, "comprehension": 90, "level": "旅游景点",
    }
    result.update(over)
    return {"status": 0, "result": result, "poi_infos": [{"name": "布达拉宫"}], "_coord": "gcj02"}


def test_gcj02_to_wgs84_matches_known_point():
    lon, lat = gcj02_to_wgs84(GCJ_LNG, GCJ_LAT)
    assert abs(lon - WGS_LNG) < 5e-5
    assert abs(lat - WGS_LAT) < 5e-5
    # 拉萨的偏移量级：不纠偏会差 100 m 以上
    assert abs(lon - GCJ_LNG) + abs(lat - GCJ_LAT) > 1e-3


def test_bd09_to_gcj02_roundtrip_zone():
    lon, lat = bd09_to_gcj02(91.125, 29.66)
    assert 91.11 < lon < 91.13
    assert 29.65 < lat < 29.67


def test_out_of_china_passthrough():
    assert gcj02_to_wgs84(2.35, 48.85) == (2.35, 48.85)


def test_parse_trusted_hit():
    gc = BaiduGeocoder(ak="dummy")
    hit = gc._parse("布达拉宫", _body())
    assert isinstance(hit, GeocodeHit)
    assert hit.source == "baidu:v3"
    assert abs(hit.lon - WGS_LNG) < 5e-5
    assert hit.accuracy_m == 200.0


def test_parse_rejects_admin_level():
    """行政区中心是最典型的伪命中：查「拉萨市火星基地」返回 level=城市"""
    gc = BaiduGeocoder(ak="dummy")
    miss = gc._parse("火星基地", _body(confidence=70, level="城市"))
    assert isinstance(miss, GeocodeMiss)
    assert miss.reason == "admin_level"


def test_parse_rejects_low_confidence():
    gc = BaiduGeocoder(ak="dummy")
    miss = gc._parse("垂琼村", _body(confidence=20, level="城市"))
    assert isinstance(miss, GeocodeMiss)
    assert miss.reason in {"admin_level", "low_confidence"}


def test_parse_rejects_low_confidence_non_admin():
    gc = BaiduGeocoder(ak="dummy")
    miss = gc._parse("某村", _body(confidence=30, level="NoClass"))
    assert isinstance(miss, GeocodeMiss)
    assert miss.reason == "low_confidence"


def test_parse_no_location():
    gc = BaiduGeocoder(ak="dummy")
    miss = gc._parse("空点", {"status": 0, "result": {"location": {}}, "_coord": "gcj02"})
    assert isinstance(miss, GeocodeMiss)
    assert miss.reason == "no_result"


def test_parse_bad_status():
    gc = BaiduGeocoder(ak="dummy")
    miss = gc._parse("任何", {"status": 4, "message": "quota"})
    assert isinstance(miss, GeocodeMiss)
    assert miss.reason == "no_result"


async def test_disabled_without_credentials():
    gc = BaiduGeocoder(ak=None, sk=None)
    assert gc.enabled is False
    miss = await gc.geocode("布达拉宫")
    assert isinstance(miss, GeocodeMiss)
    assert miss.reason == "disabled"


async def test_cache_hits_do_not_refetch(monkeypatch):
    gc = BaiduGeocoder(ak="dummy")
    calls = {"n": 0}

    def fake_fetch(q: str) -> dict:
        calls["n"] += 1
        return _body()

    monkeypatch.setattr(gc, "_fetch", fake_fetch)
    first = await gc.geocode("布达拉宫")
    second = await gc.geocode("布达拉宫")
    assert isinstance(first, GeocodeHit)
    assert first == second
    assert calls["n"] == 1


async def test_geocode_many_dedupes(monkeypatch):
    gc = BaiduGeocoder(ak="dummy")
    calls: list[str] = []

    def fake_fetch(q: str) -> dict:
        calls.append(q)
        return _body()

    monkeypatch.setattr(gc, "_fetch", fake_fetch)
    out = await gc.geocode_many(["布达拉宫", "布达拉宫", "大昭寺"])
    assert set(out) == {"布达拉宫", "大昭寺"}
    assert calls == ["布达拉宫", "大昭寺"]
