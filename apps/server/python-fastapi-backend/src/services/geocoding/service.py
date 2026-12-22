"""百度地理编码 — `pois` 库未命中时的兜底坐标来源。

**只做兜底，不做主路径。** 实测（2026-11-21，拉萨城关区）：

- `pois` 表 1687 行里 1320 行来自 OSM（藏语村名、社区名、巷子），百度地理编码
  只认自己的地址库，这类名字查不到；
- 更麻烦的是它**不报错**：查「垂琼村」会返回市中心点，`status=0`、
  `confidence=20`、`level=城市`，偏差 177 km。必须靠 `confidence` / `level`
  过滤，宁可判 miss 也不能把兜底坐标当成真实落点。

坐标口径：接口默认 `bd09ll`，这里统一请求 `gcj02ll` 再纠偏成 **WGS84**，
与 `pois` 表、任务包一致。拉萨一带 GCJ02 偏移约 150 m / 300 m，不纠偏
任务点会整体挪到隔壁街区。

凭证（两个都支持，AK 优先）::

    BAIDU_MAP_AK            普通 Web 服务 AK（geocoding/v3）
    BAIDU_MAP_AUTH_TOKEN    Agent Plan SK（agent_plan/v1/geocoding）

两者都没配时 `enabled=False`，调用方应直接跳过（不要当成"查无此地"）。
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

__all__ = [
    "BaiduGeocoder",
    "GeocodeHit",
    "GeocodeMiss",
    "bd09_to_gcj02",
    "gcj02_to_wgs84",
]

V3_ENDPOINT = "https://api.map.baidu.com/geocoding/v3/"
AGENT_ENDPOINT = "https://api.map.baidu.com/agent_plan/v1/geocoding"

#: 行政区级打点：坐标是政府驻地，不是地物本身，巡检任务点不能用
_ADMIN_LEVELS = frozenset({"国家", "省", "城市", "区县", "乡镇"})


# ── 坐标纠偏 ────────────────────────────────────────────────
# GCJ02 是「火星坐标」，国测局加密算法只有正算没有反算，工程上统一用迭代逼近。
_A = 6378245.0
_EE = 0.00669342162296594323


def _out_of_china(lng: float, lat: float) -> bool:
    return not (73.66 < lng < 135.05 and 3.86 < lat < 53.55)


def _transform_lat(x: float, y: float) -> float:
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(x: float, y: float) -> float:
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def gcj02_to_wgs84(lng: float, lat: float) -> tuple[float, float]:
    """GCJ02 → WGS84（一次反算已够用：残差 <1 m，远小于地理编码本身精度）"""
    if _out_of_china(lng, lat):
        return lng, lat
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * math.pi
    magic = math.sin(radlat)
    magic = 1 - _EE * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((_A * (1 - _EE)) / (magic * sqrtmagic) * math.pi)
    dlng = (dlng * 180.0) / (_A / sqrtmagic * math.cos(radlat) * math.pi)
    return round(lng - dlng, 7), round(lat - dlat, 7)


def bd09_to_gcj02(lng: float, lat: float) -> tuple[float, float]:
    """BD09 → GCJ02（v3 接口万一没带 `ret_coordtype`，返回的就是 BD09）"""
    x_pi = math.pi * 3000.0 / 180.0
    x, y = lng - 0.0065, lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * x_pi)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * x_pi)
    return round(z * math.cos(theta), 7), round(z * math.sin(theta), 7)


# ── 结果类型 ────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class GeocodeHit:
    """可信的兜底坐标（WGS84）"""

    query: str
    name: str
    lon: float
    lat: float
    confidence: int
    precise: int
    comprehension: int
    level: str
    source: str  # "baidu:v3" / "baidu:agent_plan"

    @property
    def accuracy_m(self) -> float:
        """百度 `confidence` 档位的上界（文档给的映射）"""
        c = self.confidence
        for floor, upper in ((100, 20), (90, 50), (80, 100), (75, 200),
                             (70, 300), (60, 500), (50, 1000)):
            if c >= floor:
                return float(upper)
        return 10000.0


@dataclass(frozen=True, slots=True)
class GeocodeMiss:
    """查不到 / 查到了但不可信 —— 两种都当 miss，由调用方报"未识别地名" """

    query: str
    reason: str  # no_result | low_confidence | admin_level | http_error | disabled
    detail: str = ""


# ── 服务 ────────────────────────────────────────────────────


class BaiduGeocoder:
    """进程内可复用的地理编码客户端（带缓存 + 并发限流）"""

    #: 低于这个 confidence 对应误差 >1 km，巡检任务点已无意义
    MIN_CONFIDENCE = 50
    #: 地址理解度，文档建议以它作为解析质量判据
    MIN_COMPREHENSION = 50

    def __init__(
        self,
        ak: str | None = None,
        sk: str | None = None,
        region: str = "拉萨市",
        timeout: float = 8.0,
        concurrency: int = 3,
    ) -> None:
        self._ak = ak or None
        self._sk = sk or None
        self.region = region
        self.timeout = timeout
        self._sem = asyncio.Semaphore(concurrency)
        self._cache: dict[str, GeocodeHit | GeocodeMiss] = {}

    @classmethod
    def from_env(cls, region: str = "拉萨市") -> BaiduGeocoder:
        return cls(
            ak=os.getenv("BAIDU_MAP_AK"),
            sk=os.getenv("BAIDU_MAP_AUTH_TOKEN"),
            region=region,
        )

    @property
    def enabled(self) -> bool:
        return bool(self._ak or self._sk)

    @property
    def channel(self) -> str:
        return "baidu:v3" if self._ak else ("baidu:agent_plan" if self._sk else "disabled")

    # ── 对外 ──────────────────────────────────────────────

    async def geocode(self, query: str) -> GeocodeHit | GeocodeMiss:
        q = (query or "").strip()
        if not q:
            return GeocodeMiss(query, "no_result", "空地名")
        if not self.enabled:
            return GeocodeMiss(q, "disabled", "未配置 BAIDU_MAP_AK / BAIDU_MAP_AUTH_TOKEN")
        if q in self._cache:
            return self._cache[q]
        try:
            async with self._sem:
                raw = await asyncio.to_thread(self._fetch, q)
            result = self._parse(q, raw)
        except urllib.error.HTTPError as exc:
            result = GeocodeMiss(q, "http_error", f"HTTP {exc.code}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            result = GeocodeMiss(q, "http_error", str(exc)[:120])
        except json.JSONDecodeError as exc:
            result = GeocodeMiss(q, "http_error", f"响应不是 JSON: {exc}")
        self._cache[q] = result
        return result

    async def geocode_many(self, queries: list[str]) -> dict[str, GeocodeHit | GeocodeMiss]:
        """批量解析，键是**原样输入**（调用方自己归一化）"""
        unique = list(dict.fromkeys(q for q in queries if q and q.strip()))
        results = await asyncio.gather(*(self.geocode(q) for q in unique))
        return dict(zip(unique, results, strict=True))

    def cache_info(self) -> dict[str, int]:
        return {"size": len(self._cache), "enabled": int(self.enabled)}

    def clear_cache(self) -> None:
        self._cache.clear()

    # ── 内部 ──────────────────────────────────────────────

    def _fetch(self, query: str) -> dict:
        if self._ak:
            qs = urllib.parse.urlencode({
                "address": query,
                "city": self.region,
                "output": "json",
                "ret_coordtype": "gcj02ll",   # 不指定就是 bd09ll，多一步纠偏还容易漏
                "ak": self._ak,
            })
            req = urllib.request.Request(f"{V3_ENDPOINT}?{qs}")
            coord = "gcj02"
        else:
            qs = urllib.parse.urlencode({"address": query, "region": self.region})
            req = urllib.request.Request(
                f"{AGENT_ENDPOINT}?{qs}",
                headers={"Authorization": f"Bearer {self._sk}"},
            )
            coord = "gcj02"
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            body = json.loads(resp.read() or b"{}")
        body["_coord"] = coord
        return body

    def _parse(self, query: str, body: dict) -> GeocodeHit | GeocodeMiss:
        status = body.get("status")
        if status not in (0, "0", None):
            return GeocodeMiss(query, "no_result", f"status={status} {body.get('message') or ''}".strip())

        result = body.get("result") or {}
        loc = result.get("location") or {}
        try:
            lng, lat = float(loc["lng"]), float(loc["lat"])
        except (KeyError, TypeError, ValueError):
            return GeocodeMiss(query, "no_result", "result.location 为空")

        if body.get("_coord") == "bd09":
            lng, lat = bd09_to_gcj02(lng, lat)
        lon, lat = gcj02_to_wgs84(lng, lat)

        confidence = int(result.get("confidence") or 0)
        precise = int(result.get("precise") or 0)
        comprehension = int(result.get("comprehension") or 0)
        level = str(result.get("level") or "")

        # 先看级别：行政区中心是最典型的"伪命中"
        if level in _ADMIN_LEVELS:
            return GeocodeMiss(query, "admin_level", f"level={level} confidence={confidence}")
        if confidence < self.MIN_CONFIDENCE:
            return GeocodeMiss(
                query, "low_confidence",
                f"confidence={confidence} level={level} 误差可能 >1 km")
        if comprehension and comprehension < self.MIN_COMPREHENSION:
            return GeocodeMiss(
                query, "low_confidence",
                f"comprehension={comprehension} level={level}")

        pois = body.get("poi_infos") or [{}]
        name = str((pois[0] or {}).get("name") or query)
        return GeocodeHit(
            query=query, name=name, lon=lon, lat=lat,
            confidence=confidence, precise=precise, comprehension=comprehension,
            level=level, source=self.channel,
        )
