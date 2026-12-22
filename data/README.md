# data/ — 拉萨城关区研究区基础数据包

为无人机航迹/风险评估整理的四类底图数据：**建筑（building）**、**高程（DEM）**、
**人口（Population）**、**路网（Road）**。全部裁剪到同一个运营区框，可直接叠加使用。

```
data/
├─ README.md                                  本文件
├─ study_area.geojson                         研究区 bbox（所有裁剪的公共框，唯一真源）
├─ _build_stats.json                          构建脚本输出的统计快照（供核对，不参与计算）
├─ building/
│  ├─ buildings_osm.geojson                   OSM 建筑，3119 栋，1.4 MB
│  └─ buildings_osm_amap.geojson              OSM+高德合并版，10869 栋，含高度，14 MB
├─ DEM/
│  └─ ASTGTMV003_N29E091_lhasa_chengguan_dem.tif   558×450，1″ 网格，0.3 MB
├─ Population/
│  ├─ PopSE_2020_100m_lhasa_chengguan_albers.tif   原生 Albers 裁剪，144×135
│  └─ PopSE_2020_100m_lhasa_chengguan_wgs84.tif    重投影到 WGS84，164×154
└─ Road/
   └─ roads_osm.geojson                       路网 2705 段，1.4 MB
```

## 研究区范围

| 项 | 值 |
|---|---|
| 经纬度范围 | 91.040°E – 91.175°E，29.605°N – 29.710°N（WGS84） |
| 尺寸 | 13.06 km × 11.61 km，约 151.6 km²，对角 17.5 km |
| 覆盖内容 | 拉萨市城关区主城（布达拉宫—八廓街—罗布林卡—仙足岛一带） |
| 定义文件 | `study_area.geojson`（与 `apps/server/python-fastapi-backend/data/worlds/lhasa_chengguan/region.geojson` 完全一致） |

所有矢量/栅格都裁到这个矩形（或它的外接框），坐标系除 `*_albers.tif` 外一律 **WGS84 经纬度（EPSG:4326）**。

---

## 1. building/ — 建筑物轮廓

### 1.1 `buildings_osm.geojson`（推荐作为"官方来源"版本）

| 项 | 说明 |
|---|---|
| 来源 | OpenStreetMap，https://www.openstreetmap.org/ 。实际取数走 BBBike 提取服务的拉萨市矩形包（`planet_89.753,29.246_92.610,31.044.gpkg`，图层 `multipolygons`） |
| 提取服务 | https://extract.bbbike.org |
| 格式 | GeoJSON，`Polygon`，4326 |
| 时间 | OSM 数据快照 **2026-11-09**（`osmosis_replication_timestamp`），提取时间 2026-11-09 14:03 UTC |
| 规模 | **3119 栋**（way 2967 + relation 152），裁切前 bbox 内同数 |
| 字段 | `osm_id`（字符串，way/relation 已统一编号）、`osm_type`（way/relation）、`name`、`building_use`（OSM `building` 标签，yes 3023 / dormitory 24 / apartments 22 / residential 12 / roof 5）、`height_m`、`min_height_m`、`levels` |
| 高度 | **全部为空**。OSM 在拉萨几乎无人标注 `height` / `building:levels`，3119 栋里 0 栋有值——这是纯 OSM 数据的固有短板 |

### 1.2 `buildings_osm_amap.geojson`（场景实际使用的版本）

| 项 | 说明 |
|---|---|
| 来源 | OSM 建筑 + 高德瓦片矢量化补充（高德 z18 瓦片推断轮廓与层数），合并成果原本在 `D:/西藏/输出_v3/geojson/拉萨市_建筑轮廓_合并OSM+高德.geojson` |
| 格式 | GeoJSON，`Polygon`，4326 |
| 时间 | OSM 部分同 2026-11-09 快照；高德瓦片为 2026-11 抓取的在线瓦片（建筑现状近似取抓取时点） |
| 规模 | **10869 栋**（`src`：`amap_tile_z18` 7750 + `osm` 3119） |
| 关键字段 | `h_new` 推荐高度（层数×层高 / 高德瓦片推断，米，相对地面，**3.0 – 46.7 m**）、`floors`、`area_m2`、`h_orig`（栅格原值，仅 41.9% 覆盖）、`h_max`/`h_med`（栅格统计）、`h_conf` 置信度、`btype`、`src` |
| 用途 | 场景建模用这个。`apps/.../data/worlds/lhasa_chengguan/building/buildings.geojson` 就是它裁切后的副本，字段 `h_new` 已重命名为 `Height` |
| 注意 | 高德补充部分不是 OSM 数据，若论文/报告中要求"建筑仅来自 OSM"，只能引用 1.1 那份 3119 栋，且**没有高度** |

---

## 2. DEM/ — 数字高程模型

| 项 | 说明 |
|---|---|
| 来源 | **ASTER GDEM v3**（ASTGTMV003），地理空间数据云 https://www.gscloud.cn/ 下载页 `bjdl.gscloud.cn/sources/download/.../ASTGTMV003_N30E090`（同一产品系列） |
| 实际使用的瓦片 | **ASTGTMV003_N29E091**（90–92°E 内 91–92°E、29–30°N）。研究区在 29.605–29.710°N / 91.040–91.175°E，落在这张瓦片里；你给的链接是 `N30E090`（30–31°N / 90–91°E），**不覆盖研究区**，只有当雄—林周一带有它 |
| 瓦片原始文件 | `D:/西藏/高程数据/ASTGTMV003_N29E091/ASTGTMV003_N29E091_dem.tif`（3601×3601，36 MB） |
| 格式 | GeoTIFF，单波段 `Int16`，LZW 压缩，分块 256×256，`nodata = -32768` |
| 分辨率 | 1 弧秒 ≈ 30 m（`0.000277778°`） |
| 裁剪范围 | 91.02986°E – 91.18486°E，29.59514°N – 29.72014°N（研究区外扩 0.01°） |
| 尺寸 | **558 × 450** 像元 |
| 高程范围 | **3598 – 5354 m**，均值 3863.9 m（`num` 质量掩膜另存于源目录，本包未附带） |
| 时间 | ASTER GDEM v3 于 2019 年发布，观测影像为 2000–2013 年 ASTER 存档（**非单一年份，是多年合成**）；垂直基准 EGM96 大地水准面 |
| 精度 | 官方标称垂直精度 20 m（95% 置信度）、水平 30 m；城区建筑密集处易被平滑 |

> 与旧稿的差异：`world.json` 里记录的高程区间是 3525–5698 m，那是**整张 3601×3601 瓦片**的范围；
> 本包按研究区裁剪后是 3598–5354 m，两者不矛盾。

---

## 3. Population/ — 人口分布

| 项 | 说明 |
|---|---|
| 数据集 | **PopSE**：China's seventh census 100 m gridded population（2020 年第七次全国人口普查 100 m 人口栅格） |
| 论文 | Chen Y., Xu C., Ge Y., Zhang X., Zhou Y. (2024). *A 100-m gridded population dataset of China's seventh census using ensemble learning and geospatial big data*. **ESSD** 16(8): 3705–3718. DOI: 10.5194/essd-16-3705-2024 |
| 数据下载 | Figshare: https://doi.org/10.6084/m9.figshare.24916140 ；分发渠道（你给的链接）：https://mp.weixin.qq.com/s/nZeT44-Qxg5jgbB5aNyFIA |
| 原始文件 | `PopSE_China2020_100m.tif`（48330×40470，126 MB，全国） |
| 时间基准 | **2020 年**（七普），辅助变量为 2020 年前后 |
| 原生坐标系 | **Albers 等积圆锥**，Krassovsky 1942 椭球，中央经线 105°E，标准纬线 25°N / 47°N（无 EPSG 代码，以 WKT 写入文件） |
| 分辨率 | 100 m × 100 m，`Int16`，单位 = **每像元人数**（1 像元 = 1 人，非密度） |
| 精度 | 全国总量守恒于七普公报 1,411,778,724 人；乡镇级验证 R² = 0.8936 |

裁剪结果（两个文件内容一致，只是投影/网格不同）：

| 文件 | 坐标系 | 尺寸 | 范围 |
|---|---|---|---|
| `PopSE_2020_100m_lhasa_chengguan_albers.tif` | 原生 Albers（100 m 网格，值未经重采样，**做统计用这个**） | 144 × 135 | 研究区在 Albers 下的外接框（约 14.4 × 13.5 km，因投影旋转比经纬度框略大） |
| `PopSE_2020_100m_lhasa_chengguan_wgs84.tif` | EPSG:4326，最近邻重采样 | 164 × 154 | 91.0228°E – 91.1923°E，29.5881°N – 29.7265°N |

汇总（研究区内）：

| 指标 | 值 |
|---|---|
| 裁剪框内总人口 | **472,542 人**（与城关区七普常住人口约 47 万的量级一致） |
| 严格落在 bbox 内的人口 | **446,485 人**（占裁剪框 94.5%，另 5.5% 在 bbox 外的外接框边缘） |
| 有人像元 | 16,925 个（共 19,440 个） |
| 单像元最大值 | 558 人 / 100 m 像元（≈ 5.6 万人/km²，八廓街老城） |
| 有人像元均值 | 27.9 人 / 像元 |
| 人口加权重心 | 91.1201°E, 29.6594°N（布达拉宫—八廓街之间，与城区位置吻合） |

处理口径：
- 原始 nodata `32767` → **改写为 0**，`nodata` 字段置空。这样"空"和"无人"不再区分，做栅格统计不会踩到 32767。需要原始掩膜请回源文件。
- 类型由 `Int16` 升为 `Int32`：方便直接求和/分区统计，避免 Int16 累加溢出（全国和值 1.39×10⁹，裁到本区虽小，但保持与源一致的处理习惯）。
- WGS84 版本用最近邻，像元值是整数人数，不做双线性插值（会把人数抹成小数且改变总量）。两者和差 194 人（0.04%），来自重采样边界像元。

---

## 4. Road/ — 路网

| 项 | 说明 |
|---|---|
| 来源 | OpenStreetMap，https://www.openstreetmap.org/ （同一份 BBBike 拉萨市矩形包，图层 `lines`） |
| 格式 | GeoJSON，`LineString` 2672 + `MultiLineString` 33，4326 |
| 时间 | OSM 快照 **2026-11-09** |
| 规模 | **2705 段**，机动车道 1781 段 / **690.29 km**，步行与非机动车道 924 段；全部路网合计 842.32 km（长度按 UTM 46N 投影量算，不是经纬度量算） |
| 字段 | `osm_id`、`name`、`highway`（原始分级）、`road_group`（`motor` / `walk`）、`oneway`、`lanes`、`maxspeed_kmh`、`surface`、`bridge`、`tunnel`、`access` |

路网分级构成（段数）：

| `highway` | 段数 | | `highway` | 段数 |
|---|---|---|---|---|
| footway | 627 | | path | 103 |
| service | 623 | | cycleway | 63 |
| residential | 380 | | road | 54 |
| secondary | 183 | | primary | 52 |
| unclassified | 134 | | trunk_link | 32 |
| trunk | 127 | | track | 26 |
| tertiary | 121 | | steps | 22 |
| pedestrian | 109 | | motorway | 10 |
| 其余（links / living_street / construction） | | | 43 | |

属性完整度（OSM 西藏区域的通病，**不要假设字段齐全**）：
- `name` 有值 **476 / 2705**（17.6%）
- `oneway` 有值 477（yes 466 / no 11），其余空
- `lanes` 极少；`maxspeed_kmh` **全部为空**；`surface`、`bridge`、`tunnel` 也基本为空

处理口径：
- 只保留 `highway` 非空的线（铁路、水系在 `lines` 图层里也有，已剔除；`railway` 字段保留但为空，如后续需要铁路可从源包再取）。
- 部分 OSM 面要素自相交（`TopologyException: side location conflict`），裁切前统一 `make_valid` 修复，只保留面/线目标类型，不掉要素。
- `road_group` 是便于分析的粗分类：`motor` = motorway…track 等可通行机动车的等级；`walk` = footway / path / steps / pedestrian / cycleway。

---

## 坐标与计量口径

1. **水平**：除人口 Albers 版外，全部 WGS84 经纬度，可直接与 `worlds/lhasa_chengguan` 的 `frame` 对接（该 frame 以研究区 bbox 左下角 91.040 / 29.605 为原点）。
2. **垂直**：DEM 是绝对高程（EGM96 大地水准面）。建筑高度 `h_new` / `Height` 是**相对地面**的高度，不是绝对高程，两者不要相加。
3. **面积/长度**：不要用经纬度直接量算。长度已按 UTM 46N（32646）给出；如需面积，同样先投到 32646 或等积投影。
4. **人口**：值是"人/像元"，不是"人/km²"。要密度就除以 0.01 km²（即乘 100）。

## 复现

```bash
cd apps/server/python-fastapi-backend
# 必须用项目 uv 环境；--no-sync 避免去 GitHub 拉 wheel
uv run --no-sync python scripts/build_data_package.py
```

脚本：`apps/server/python-fastapi-backend/scripts/build_data_package.py`。
四个源路径写在脚本顶部常量里，改一行即可换区域/换瓦片。跑完会重写 `_build_stats.json`。

> 脚本里有一处必须保留的写法：`os.environ["PROJ_LIB"] = pyproj.datadir.get_data_dir()`
> 要在 `import rasterio` **之前**执行。本机系统 `PROJ_LIB` 指向 PostgreSQL 自带的旧 `proj.db`
> （LAYOUT 2），不清掉会报 `The EPSG code is unknown`。

## 引用与许可

- **OSM**：© OpenStreetMap contributors，ODbL 1.0。对外发布成果需署名并保留 ODbL 传染性说明。
- **ASTER GDEM v3**：NASA/METI，日本经济产业省与美国 NASA 共同制作，ASTER GDEM 使用需注明出处（"ASTER GDEM is a product of METI and NASA"）。
- **PopSE**：Chen et al. 2024, ESSD，CC BY 4.0，引用请用上方 DOI。

## 已知限制

1. OSM 建筑无高度、路网无 `maxspeed`/`lanes`，做无人机低空风险建模时需要外挂假设（如按 `building_use` 或面积回归高度）。
2. DEM 30 m 网格会削平城区建筑与陡坎，贴地飞行高度建议叠加建筑高度场后再算净空。
3. 人口 100 m 与建筑、路网尺度不匹配（建筑单体 10–30 m），做街区级分析需按建筑面积权重分摊。
4. 人口 Albers 版的外接框比经纬度框大一圈（投影旋转所致），裁剪框内 472,542 人里约 5.5%（25,857 人）落在 bbox 之外；要按运营区严格统计，先用 `study_area.geojson` 做掩膜（结果为 446,485 人）。
