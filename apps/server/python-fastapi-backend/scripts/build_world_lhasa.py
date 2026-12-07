"""按 ta1/pp1 数据规范，把 D:/西藏 的处理成果建成 ``data/worlds/<world_id>/``。

产物（全部落在 ``apps/server/python-fastapi-backend/data/worlds/lhasa_chengguan/``）::

    region.geojson            运营区（城关区河谷，约 13×12 km）
    building/buildings.geojson 裁到运营区的建筑，properties.Height = h_new（米，相对地面）
    dem.tif                   ASTER GDEM 裁切，EPSG:4326 / 米 / 含 33550+33922
    world.json                frame + frame_hash + dataset_digest

数据来源（D:/西藏）::

    输出_v3/geojson/拉萨市_建筑轮廓_合并OSM+高德.geojson   21584 栋（OSM 9468 + 高德 12116）
    高程数据/ASTGTMV003_N29E091/ASTGTMV003_N29E091_dem.tif  ASTER GDEM v3，1″ 约 30 m

**依赖 geopandas / rasterio / pyogrio**（已装进项目 uv 环境）::

    uv run --no-sync python scripts/build_world_lhasa.py

PROJ 数据目录由 pyproj 解析到 ``.venv/Lib/site-packages/pyproj/proj_dir``，
不需要手动设 ``PROJ_LIB``（本机系统变量指向 PostgreSQL 的旧 proj.db，脚本已在导入前覆盖）。

规范依据 ``docs/数据准备与处理.md``（第 6–9 节）：建筑文件必须放 ``building/`` 顶层、
高度字段 ``Height`` 为相对地面的米、DEM 覆盖 bbox+pad、frame 由 region 的 bbox 左下角决定。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from pathlib import Path

# 本机系统级 PROJ_LIB 指向 PostgreSQL 自带的 proj.db（LAYOUT 2，rasterio 要 >=6），
# 不覆盖就会在写 GeoTIFF 的 CRS 时报 "The EPSG code is unknown"。
# 必须在 import rasterio / geopandas 之前设置。
import pyproj.datadir

_PROJ_DIR = pyproj.datadir.get_data_dir()
os.environ["PROJ_LIB"] = _PROJ_DIR
os.environ["PROJ_DATA"] = _PROJ_DIR

import geopandas as gpd
import rasterio
from rasterio.windows import from_bounds
from shapely.geometry import MultiPolygon, box, mapping

# ── 参数 ────────────────────────────────────────────────────
WORLD_ID = "lhasa_chengguan"
BACKEND = Path(__file__).resolve().parents[1]
OUT_ROOT = BACKEND / "data" / "worlds" / WORLD_ID

SRC_BUILDING = Path("D:/西藏/输出_v3/geojson/拉萨市_建筑轮廓_合并OSM+高德.geojson")
SRC_DEM = Path("D:/西藏/高程数据/ASTGTMV003_N29E091/ASTGTMV003_N29E091_dem.tif")

# 运营区：城关区河谷（布达拉宫、大昭寺、八廓街、罗布林卡、色拉寺、哲蚌寺全在内）
LON0, LAT0, LON1, LAT1 = 91.040, 29.605, 91.175, 29.710
# DEM 外扩：库的场要覆盖 region bbox + field_pad + 全部建筑
DEM_PAD_DEG = 0.03

M_PER_DEG_LAT = 110574.0
M_PER_DEG_LON_EQ = 111320.0


def frame_of_region() -> dict:
    """与 scene_io.frame_from_region / pp1 同口径：锚点 bbox 左下角，lat_ref 取中心纬度"""
    lon0, lat0, lat1 = LON0, LAT0, LAT1
    lat_ref = 0.5 * (lat0 + lat1)
    text = f"{lon0:.9f},{lat0:.9f},{lat_ref:.9f}"
    return {
        "lon0": round(lon0, 9),
        "lat0": round(lat0, 9),
        "lat_ref": round(lat_ref, 9),
        "frame_hash": hashlib.sha1(text.encode("utf-8")).hexdigest()[:12],
    }


def write_region(path: Path) -> None:
    ring = [[LON0, LAT0], [LON1, LAT0], [LON1, LAT1], [LON0, LAT1], [LON0, LAT0]]
    path.write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "properties": {"name": "拉萨城关区运营区", "world_id": WORLD_ID},
            "geometry": {"type": "Polygon", "coordinates": [ring]},
        }],
    }, ensure_ascii=False, indent=1), encoding="utf-8")


def write_buildings(out_dir: Path) -> int:
    """裁到运营区，写 building/buildings.geojson（Height = h_new，米，相对地面）"""
    gdf = gpd.read_file(SRC_BUILDING)
    if gdf.crs is None or gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)

    region = box(LON0, LAT0, LON1, LAT1)
    gdf = gdf[gdf.intersects(region)].copy()

    # 裁到运营区边界（跨界的楼只留区内部分）
    gdf["geometry"] = gdf.geometry.intersection(region)
    gdf = gdf[~gdf.geometry.is_empty & gdf.geometry.notna()]

    heights = gdf["h_new"].astype(float)
    ok = heights.notna() & (heights > 0) & (heights < 1000)
    dropped = int((~ok).sum())
    gdf, heights = gdf[ok], heights[ok]

    features = []
    for i, (geom, h, src) in enumerate(zip(gdf.geometry, heights, gdf.get("src", [None] * len(gdf)))):
        if geom.geom_type == "Polygon":
            geom = MultiPolygon([geom])
        if geom.geom_type != "MultiPolygon":
            continue                                  # 裁切可能产生 LineString，丢掉
        features.append({
            "type": "Feature",
            "properties": {
                "Height": round(float(h), 2),          # 库只认这个键：相对地面高度（米）
                "id": f"bld-{i:05d}",
                "src": None if src is None else str(src),
            },
            "geometry": mapping(geom),
        })

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "buildings.geojson").write_text(json.dumps(
        {"type": "FeatureCollection", "features": features}, ensure_ascii=False
    ), encoding="utf-8")
    print(f"  建筑：源 {len(gdf) + dropped} 裁后有效 {len(features)}（高度非法剔除 {dropped}），"
          f"Height {heights.min():.1f}–{heights.max():.1f} m")
    return len(features)


def write_dem(path: Path) -> tuple:
    """ASTER GDEM 裁到 region + pad，保持 EPSG:4326 / int16 / 米"""
    w, s, e, n = LON0 - DEM_PAD_DEG, LAT0 - DEM_PAD_DEG, LON1 + DEM_PAD_DEG, LAT1 + DEM_PAD_DEG
    with rasterio.open(SRC_DEM) as ds:
        b = ds.bounds
        if not (b.left <= w and b.bottom <= s and e <= b.right and n <= b.top):
            raise SystemExit(f"DEM 覆盖不足：需要 ({w},{s},{e},{n})，源范围 {b}")
        window = from_bounds(w, s, e, n, ds.transform)
        data = ds.read(1, window=window)
        profile = {
            "driver": "GTiff",
            "height": data.shape[0],
            "width": data.shape[1],
            "count": 1,
            "dtype": data.dtype,
            "crs": "EPSG:4326",
            "transform": rasterio.windows.transform(window, ds.transform),
            "compress": "deflate",
            "tiled": False,
        }
        nodata = ds.nodata
        if nodata is not None:
            profile["nodata"] = nodata
        with rasterio.open(path, "w", **profile) as out:
            out.write(data, 1)
            out.update_tags(AREA_OR_POINT="Area")

    with rasterio.open(path) as ds:
        print(f"  DEM：{ds.width}×{ds.height} {ds.dtypes[0]} "
              f"{float(ds.read(1).min()):.0f}–{float(ds.read(1).max()):.0f} m，bounds={ds.bounds}")
        return ds.width, ds.height


def digest(paths: list[Path]) -> str:
    """世界指纹：文件内容 sha256（按路径名排序），只取前 12 位"""
    h = hashlib.sha256()
    for p in sorted(paths, key=lambda x: x.name):
        h.update(p.name.encode("utf-8"))
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


def main() -> int:
    if not SRC_BUILDING.is_file() or not SRC_DEM.is_file():
        raise SystemExit(f"源数据缺失：\n  {SRC_BUILDING}\n  {SRC_DEM}")

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    print(f"建世界 {WORLD_ID} → {OUT_ROOT}")

    write_region(OUT_ROOT / "region.geojson")
    n_bld = write_buildings(OUT_ROOT / "building")
    write_dem(OUT_ROOT / "dem.tif")

    frame = frame_of_region()
    region_file = OUT_ROOT / "region.geojson"
    bld_file = OUT_ROOT / "building" / "buildings.geojson"
    dem_file = OUT_ROOT / "dem.tif"

    world = {
        "schema": 1,
        "world_id": WORLD_ID,
        "name": "拉萨城关区（布达拉宫—八廓街—罗布林卡）",
        "frame": frame,
        "contents": {
            "region": "region.geojson",
            "buildings": "building",
            "dem": "dem.tif",
        },
        "elevation": {
            "basis": "absolute_enu_z",
            "source": "ASTER GDEM v3 (ASTGTMV003_N29E091)",
            "range_m": [3525, 5698],
        },
        "dataset_digest": digest([region_file, bld_file, dem_file]),
        "stats": {
            "buildings": n_bld,
            "region_span_m": [
                round((LON1 - LON0) * M_PER_DEG_LON_EQ * math.cos(math.radians(0.5 * (LAT0 + LAT1)))),
                round((LAT1 - LAT0) * M_PER_DEG_LAT),
            ],
            "height_field": "Height = h_new（层数×层高 / 高德瓦片推断，米，相对地面）",
        },
        "sources": {
            "buildings": "D:/西藏/输出_v3/geojson/拉萨市_建筑轮廓_合并OSM+高德.geojson",
            "dem": "D:/西藏/高程数据/ASTGTMV003_N29E091/ASTGTMV003_N29E091_dem.tif",
        },
    }
    (OUT_ROOT / "world.json").write_text(
        json.dumps(world, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  world.json：frame_hash={frame['frame_hash']} digest={world['dataset_digest']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
