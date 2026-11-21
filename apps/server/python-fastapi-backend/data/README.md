# data/ — 拉萨城关区数据目录

按 `docs/数据准备与处理.md`（第 6–11 节）组织：**世界**（慢变，一城一份）与**任务包**
（每轮一批）分开，场产物跟世界走，结果跟世界+任务走。

```
data/
├─ worlds/lhasa_chengguan/          # 世界（pp1 的地形/建筑真源）
│  ├─ region.geojson                # 运营区 bbox，frame 的唯一真源
│  ├─ building/buildings.geojson    # 10869 栋，properties.Height（米，相对地面）
│  ├─ dem.tif                       # ASTER GDEM 裁切，EPSG:4326 / int16 / 米
│  └─ world.json                    # schema + frame + frame_hash + dataset_digest
├─ missions/lhasa_chengguan_demo/   # 任务包（只写经纬度 + 绝对 z）
│  ├─ mission.json                  # world_id + frame_hash + 场景/配置
│  ├─ nests.json / uavs.json / tasks.json
├─ results/lhasa_chengguan_demo/
│  └─ run.json                      # 全流程结果（分配 + 逐段航迹指标）
└─ artifacts/                       # 世界级场产物；on_demand 模式不产出，预留
```

## 数据来源

| 文件 | 来源 | 处理 |
|---|---|---|
| `building/buildings.geojson` | `D:/西藏/输出_v3/geojson/拉萨市_建筑轮廓_合并OSM+高德.geojson`（21584 栋） | 裁到运营区、几何裁切→MultiPolygon、`h_new` → `Height`（米、相对地面、3.0–46.7 m） |
| `dem.tif` | `D:/西藏/高程数据/ASTGTMV003_N29E091/ASTGTMV003_N29E091_dem.tif` | 裁到 bbox+0.03°，保留 33550（PixelScale 1″）+ 33922（Tiepoint），3585–5447 m |
| `region.geojson` | 手选 | `(91.040, 29.605) – (91.175, 29.710)`，约 13.1 × 11.6 km，对角 17.5 km（< 25 km） |
| `missions/*` | `scripts/run_lhasa_pipeline.py` 生成 | 地名取 pois 表 1687 条；机队取 `uavs` 表 10 架拉萨机 |

`Height` 用的是 `h_new`（层数×层高 / 高德瓦片推断），是源成果里**推荐使用**的那一列；
`h_orig` 是栅格原值（只有 41.9% 覆盖）、`h_med/h_max` 是栅格统计值，都不作接口字段。

## 三条口径

1. **水平**：任务包只存 WGS84 `lon/lat`；ENU 由 `world.frame` 现算。世界 frame 的原点是
   `region.geojson` 的 bbox 左下角（91.040, 29.605），`lat_ref` = bbox 中心纬度。
2. **垂直**：`z_abs` 是绝对高程（`ground_z` 从 `dem.tif` 采样 + 巡航真高）。
   任务点 = 地面 + 30 m；机巢 = 地面（起飞时按地面 + 30 m 爬升）。
   **不要填 AGL**，AGL 是库内部派生的校验量。
3. **与系统 ENU 的区别**：Node / 空域模型 / `uavs` 表用的是「UTM 46N − 原点(91.13, 29.65)」，
   与世界 frame（等距圆柱 + bbox 左下角）差 **20–30 m**。跨系统传坐标时必须先回经纬度，
   不能把两套 x/y 直接混用。

## 重建与校验

```bash
# 全部命令都走项目 uv 环境（backend/.venv）。不要用 conda，也不要裸 python。
# --no-sync：lock 里的 wheel 指向 GitHub release，受限网络下拉不到；直接复用已装好的 .venv
UV="uv run --no-sync python"

# 1) 建世界（geopandas / rasterio / pyogrio 已装进 .venv）
$UV scripts/build_world_lhasa.py

# 2) 全流程（自然语言 → 分配 → 规划；需 Python 服务在 8000，Node 在 3000）
$UV scripts/run_lhasa_pipeline.py --max-uavs 2
$UV scripts/run_lhasa_pipeline.py --instruction "派两架无人机去大昭寺和八廓街巡检" --algorithm de
$UV scripts/run_lhasa_pipeline.py --no-nl        # 不起 Node，只做地名匹配

# 3) 只校验世界（不建场）
$UV -c "import scene_io; w=scene_io.load_world('data/worlds/lhasa_chengguan'); print(w.frame, w.frame_hash)"
```

脚本内部已把 `PROJ_LIB` / `PROJ_DATA` 指到 `.venv` 里 pyproj 自带的 `proj_dir`；
本机系统变量指向 PostgreSQL 的旧 `proj.db`（LAYOUT 2），不覆盖会报 `The EPSG code is unknown`。

## 地名解析：pois 优先，地理编码兜底

- `pois`（1687 行）是主路径：毫秒级、离线、带 `name_norm` + 别名；覆盖率以 OSM 为主（1320 行），
  百度来源 367 行。
- `pois` 未命中时，流水线用 NL 422 返回的 `unrecognized` 地名调百度地理编码
  （`BAIDU_MAP_AK` 走 v3，`BAIDU_MAP_AUTH_TOKEN` 走 Agent Plan），纠偏成 WGS84 后使用。
- 必须过滤，否则会把"查不到"当成"查到了"：`confidence < 50`、`level ∈ {国家, 省, 城市, 区县, 乡镇}`、
  坐标落在运营区外 → 一律判 miss。百度对不存在的地名不报错，而是返回 `confidence=20 / level=城市`
  的兜底点（实测「垂琼村」偏差 177 km、「拉萨市火星基地」落到市中心）。
- 关掉兜底：`--no-geocode`。实现见 `src/services/geocoding/service.py`。

## 已知限制

- **布达拉宫高度偏低**：源数据里布宫周边最高 46.7 m（实际约 115 m），航迹在布宫上空会偏乐观。
  源成果的高度上限就是 46.7 m，属于输入数据问题，不是世界目录的问题。
- **POI 质心落在楼里**：地标点是建筑轮廓质心，直接当起终点会报 `start_or_goal_blocked`。
  流水线按 12 m 净空做螺旋外扩（实测外移 40–80 m），`tasks.json` 的 `snap_m` 记录了外移距离。
- **分配不含顺序**：`/tasks/allocate` 只回「谁做哪些」，航段顺序由流水线按最近邻排列；
  带时序/时间窗的路线规划还没接。
- **`artifacts/` 为空**：世界按 `on_demand` 建场，不落全域场产物；要预建得走
  `field_mode=startup` + `field_artifact`（单次约 120 s）。
