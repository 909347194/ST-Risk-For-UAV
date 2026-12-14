<template>
  <div class="map-shell">
    <div ref="host" class="cesium-host"></div>

    <div class="map-toolbar">
      <div class="seg">
        <button :class="{ active: mode === '3d' }" @click="setMode('3d')">三维</button>
        <button :class="{ active: mode === '2d' }" @click="setMode('2d')">二维</button>
      </div>
      <div class="chips">
        <button class="chip" :class="{ on: showBuildings }" @click="toggleBuildings">空域</button>
        <button class="chip" :class="{ on: showRoute }" @click="toggleRoute">航线</button>
        <button class="chip" :class="{ on: showFleet }" @click="toggleFleet">机队</button>
      </div>
    </div>

    <div class="map-zoom">
      <button class="icon-btn" title="放大" aria-label="放大" @click="zoom(1)">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M12 5v14M5 12h14" stroke-linecap="round" />
        </svg>
      </button>
      <button class="icon-btn" title="缩小" aria-label="缩小" @click="zoom(-1)">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M5 12h14" stroke-linecap="round" />
        </svg>
      </button>
      <button class="icon-btn" title="回到初始视角" aria-label="回到初始视角" @click="resetView">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M4 11.5 12 4l8 7.5M6.5 10v9.5h11V10" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
    </div>

    <div v-if="mission.picking" class="pick-hint">
      点击地图选择{{ pickLabel }}
      <button @click="cancelPick">取消</button>
    </div>

    <div class="map-bottom">
      <div class="map-status">
        <span v-if="hoverCoord" class="mono">{{ hoverCoord }}</span>
        <span v-if="mission.mapNotice">{{ mission.mapNotice }}</span>
        <span v-if="buildingState">{{ buildingState }}</span>
      </div>

      <div class="map-legend" :class="{ collapsed: legendCollapsed }">
        <button
          class="legend-toggle"
          :title="legendCollapsed ? '展开图例' : '收起图例'"
          @click="legendCollapsed = !legendCollapsed"
        >
          {{ legendCollapsed ? '图例' : '收起' }}
        </button>
        <template v-if="!legendCollapsed">
          <span><i class="dot start"></i>起点</span>
          <span><i class="dot goal"></i>终点</span>
          <span v-if="mission.clarify.open"><i class="dot clarify"></i>待确认任务点</span>
          <span><i class="dot return"></i>返航</span>
          <span><i class="dot uav"></i>无人机</span>
          <span class="credit">© OpenStreetMap</span>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import * as Cesium from 'cesium';
import 'cesium/Build/Cesium/Widgets/widgets.css';
import { useFleetStore } from '../stores/fleet';
import { useMissionStore, type MissionRoute } from '../stores/mission';
import { localToLonLat } from '../lib/geo';
import { statusMeta } from '../lib/format';

const host = ref<HTMLDivElement | null>(null);
const fleet = useFleetStore();
const mission = useMissionStore();

const mode = ref<'3d' | '2d'>('3d');
const showBuildings = ref(true);
const showRoute = ref(true);
const showFleet = ref(true);
const hoverCoord = ref('');
const buildingState = ref('');
const legendCollapsed = ref(false);

let viewer: Cesium.Viewer | null = null;
let buildingPrimitive: Cesium.Primitive | null = null;
let routeSource: Cesium.CustomDataSource | null = null;
let draftSource: Cesium.CustomDataSource | null = null;
let taskSource: Cesium.CustomDataSource | null = null;
let clarifySource: Cesium.CustomDataSource | null = null;
let fleetSource: Cesium.CustomDataSource | null = null;
let clickHandler: Cesium.ScreenSpaceEventHandler | null = null;
let resizeObserver: ResizeObserver | null = null;
let buildingsLoaded = false;

const START_COLOR = Cesium.Color.fromCssColorString('#16a34a');
const GOAL_COLOR = Cesium.Color.fromCssColorString('#ef4444');
const ROUTE_COLOR = Cesium.Color.fromCssColorString('#0369a1');
const REGION_COLOR = Cesium.Color.fromCssColorString('#2563eb');
/** 返航段用紫色虚线，和去程明确区分 */
const RETURN_COLOR = Cesium.Color.fromCssColorString('#f59e0b');
const STOP_COLOR = Cesium.Color.fromCssColorString('#f59e0b');
const STOP_TEXT_COLOR = Cesium.Color.fromCssColorString('#92400e');
/** 补点弹框预览用天蓝，和起点绿、终点红、停靠橙都不撞 */
const CLARIFY_COLOR = Cesium.Color.fromCssColorString('#0ea5e9');
const CLARIFY_TEXT_COLOR = Cesium.Color.fromCssColorString('#0369a1');

/**
 * 多条航线并排时的区分色，取 main.css 的 --series-1..8（token 唯一来源）。
 * 读不到（样式没加载完 / SSR）就退回单条航线的深蓝。
 */
function seriesColor(index: number): Cesium.Color {
  const styles = getComputedStyle(document.documentElement);
  const raw = styles.getPropertyValue(`--series-${(index % 8) + 1}`).trim();
  return raw ? Cesium.Color.fromCssColorString(raw) : ROUTE_COLOR;
}

/** 选点提示文案：任务点要带上是哪一行 */
const pickLabel = computed(() => {
  if (mission.picking === 'start') return '起点';
  if (mission.picking === 'goal') return '终点';
  if (mission.picking === 'task') {
    const row = mission.clarify.rows.find((item) => item.key === mission.clarify.pickingKey);
    return row ? `「${row.name}」的位置` : '任务点位置';
  }
  return '';
});

function cancelPick() {
  if (mission.picking === 'task') mission.clarifyCancelPick();
  else mission.picking = null;
}

function setMode(next: '3d' | '2d') {
  if (!viewer || mode.value === next) return;
  mode.value = next;
  const scene = viewer.scene;

  const off = scene.morphComplete.addEventListener(() => {
    off();
    if (!viewer) return;
    if (mode.value === '2d') {
      viewer.camera.setView({
        destination: Cesium.Rectangle.fromDegrees(91.04, 29.605, 91.175, 29.71),
      });
    } else {
      viewer.camera.lookAt(
        cartesian(91.126, 29.655, 0),
        new Cesium.HeadingPitchRange(0, Cesium.Math.toRadians(-42), 4200),
      );
      viewer.camera.lookAtTransform(Cesium.Matrix4.IDENTITY);
    }
  });

  if (next === '2d') scene.morphTo2D(0.8);
  else scene.morphTo3D(0.8);
}

function toggleBuildings() {
  showBuildings.value = !showBuildings.value;
  if (buildingPrimitive) buildingPrimitive.show = showBuildings.value;
  if (showBuildings.value && !buildingsLoaded) void loadBuildings();
}

function toggleRoute() {
  showRoute.value = !showRoute.value;
  if (routeSource) routeSource.show = showRoute.value;
}

function toggleFleet() {
  showFleet.value = !showFleet.value;
  if (fleetSource) fleetSource.show = showFleet.value;
}

/** 按当前视高缩放：三维看相机高度，二维看矩形范围 */
function zoom(direction: 1 | -1) {
  if (!viewer) return;
  const camera = viewer.camera;
  const height = camera.positionCartographic?.height ?? 2000;
  if (direction > 0) camera.zoomIn(Math.max(60, height * 0.35));
  else camera.zoomOut(Math.max(60, height * 0.5));
}

/** 回到初始视角（不锁相机 transform，和 setMode 的 lookAt 区分开） */
function resetView() {
  if (!viewer) return;
  if (mode.value === '2d') {
    viewer.camera.flyTo({
      destination: Cesium.Rectangle.fromDegrees(91.04, 29.605, 91.175, 29.71),
      duration: 0.8,
    });
    return;
  }
  viewer.camera.flyToBoundingSphere(new Cesium.BoundingSphere(cartesian(91.126, 29.655, 0), 600), {
    offset: new Cesium.HeadingPitchRange(0, Cesium.Math.toRadians(-42), 4200),
    duration: 0.8,
  });
}

function droneIcon(color: string): string {
  const canvas = document.createElement('canvas');
  canvas.width = 64;
  canvas.height = 64;
  const ctx = canvas.getContext('2d');
  if (!ctx) return '';
  ctx.clearRect(0, 0, 64, 64);
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = 3;
  ctx.beginPath();
  ctx.moveTo(16, 16);
  ctx.lineTo(48, 48);
  ctx.moveTo(48, 16);
  ctx.lineTo(16, 48);
  ctx.stroke();
  for (const [x, y] of [[16, 16], [48, 16], [16, 48], [48, 48]]) {
    ctx.beginPath();
    ctx.ellipse(x, y, 9, 3.5, 0, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.beginPath();
  ctx.arc(32, 32, 7, 0, Math.PI * 2);
  ctx.fill();
  return canvas.toDataURL('image/png');
}

function uavIcon(status: string): string {
  return droneIcon(statusMeta(status).color);
}

function cartesian(lon: number, lat: number, z: number) {
  return Cesium.Cartesian3.fromDegrees(lon, lat, z);
}

function setupViewer() {
  if (!host.value) return;
  viewer = new Cesium.Viewer(host.value, {
    baseLayer: new Cesium.ImageryLayer(
      // OSM 德国镜像：WGS84 / Web Mercator，与空域数据同基准，无 key。
      // 官方 tile.openstreetmap.org 在国内部分网络不可达，故用镜像。
      new Cesium.UrlTemplateImageryProvider({
        url: 'https://{s}.tile.openstreetmap.de/{z}/{x}/{y}.png',
        subdomains: ['a', 'b', 'c'],
        credit: new Cesium.Credit('© OpenStreetMap contributors'),
        // 上限 16 时，镜头一拉近（实测相机高 320 m、俯角 40°）影像层级就顶在 16，
        // 实际需要 17~18 级，底图被放大 4 倍，路名汉字糊成一片巨型贴图。
        // 放到 18 后同一视角实测影像层级分布 16/17/18，304 个瓦片请求 0 失败。
        maximumLevel: 18,
      }),
    ),
    terrainProvider: new Cesium.EllipsoidTerrainProvider(),
    animation: false,
    timeline: false,
    baseLayerPicker: false,
    geocoder: false,
    homeButton: false,
    sceneModePicker: false,
    navigationHelpButton: false,
    fullscreenButton: false,
    infoBox: false,
    selectionIndicator: false,
  });

  const scene = viewer.scene;
  scene.globe.baseColor = Cesium.Color.fromCssColorString('#e8edf4');
  scene.backgroundColor = Cesium.Color.fromCssColorString('#eef2f7');
  if (scene.skyAtmosphere) scene.skyAtmosphere.show = false;
  if (scene.skyBox) scene.skyBox.show = false;
  scene.fog.enabled = false;
  scene.globe.showGroundAtmosphere = false;
  if (scene.sun) scene.sun.show = false;
  if (scene.moon) scene.moon.show = false;
  scene.screenSpaceCameraController.minimumZoomDistance = 40;

  const credit = viewer.cesiumWidget.creditContainer as HTMLElement;
  credit.style.display = 'none';

  const base = viewer.imageryLayers.get(0);
  if (base) {
    // 底图压得更灰：路网地名还能认，但不再和建筑体块、航线抢注意力
    base.saturation = 0.28;
    base.brightness = 0.99;
    base.contrast = 1.06;
  }
  (window as unknown as { __stViewer?: Cesium.Viewer }).__stViewer = viewer;

  routeSource = new Cesium.CustomDataSource('route');
  draftSource = new Cesium.CustomDataSource('draft');
  taskSource = new Cesium.CustomDataSource('tasks');
  clarifySource = new Cesium.CustomDataSource('clarify');
  fleetSource = new Cesium.CustomDataSource('fleet');
  void viewer.dataSources.add(routeSource);
  void viewer.dataSources.add(draftSource);
  void viewer.dataSources.add(taskSource);
  void viewer.dataSources.add(clarifySource);
  void viewer.dataSources.add(fleetSource);

  viewer.camera.lookAt(
    cartesian(91.126, 29.655, 0),
    new Cesium.HeadingPitchRange(0, Cesium.Math.toRadians(-42), 4200),
  );
  viewer.camera.lookAtTransform(Cesium.Matrix4.IDENTITY);

  clickHandler = new Cesium.ScreenSpaceEventHandler(scene.canvas);
  clickHandler.setInputAction((movement: { position: Cesium.Cartesian2 }) => {
    const lonLat = pickLonLat(movement.position);
    if (!lonLat) return;
    if (mission.picking === 'start') {
      mission.draft.start = lonLat;
      mission.picking = null;
      drawDraft();
    } else if (mission.picking === 'goal') {
      mission.draft.goal = lonLat;
      mission.picking = null;
      drawDraft();
    } else if (mission.picking === 'task') {
      // 补点弹框等着的那个任务点：坐标直接回填到对应行
      mission.clarifyApplyPoint(lonLat.lon, lonLat.lat);
      drawClarify();
    } else {
      void mission.queryClearance(lonLat.lon, lonLat.lat);
    }
  }, Cesium.ScreenSpaceEventType.LEFT_CLICK);

  clickHandler.setInputAction((movement: { endPosition: Cesium.Cartesian2 }) => {
    const lonLat = pickLonLat(movement.endPosition);
    hoverCoord.value = lonLat ? `${lonLat.lon.toFixed(5)}, ${lonLat.lat.toFixed(5)}` : '';
  }, Cesium.ScreenSpaceEventType.MOUSE_MOVE);

  resizeObserver = new ResizeObserver(() => viewer?.resize());
  resizeObserver.observe(host.value);

  void drawRegion();
  void loadBuildings();
}

function pickLonLat(position: Cesium.Cartesian2): { lon: number; lat: number } | null {
  if (!viewer) return null;
  const scene = viewer.scene;
  const ray = viewer.camera.getPickRay(position);
  const cartesian = ray ? scene.globe.pick(ray, scene) : undefined;
  const fallback = cartesian ?? viewer.camera.pickEllipsoid(position, scene.globe.ellipsoid);
  if (!fallback) return null;
  const carto = Cesium.Cartographic.fromCartesian(fallback);
  if (!carto) return null;
  return {
    lon: Cesium.Math.toDegrees(carto.longitude),
    lat: Cesium.Math.toDegrees(carto.latitude),
  };
}

async function drawRegion() {
  if (!viewer) return;
  try {
    const res = await fetch('/worlds/lhasa_chengguan/region.geojson');
    if (!res.ok) return;
    const data = (await res.json()) as {
      features: Array<{ geometry: { type: string; coordinates: number[][][] } }>;
    };
    for (const feature of data.features ?? []) {
      if (feature.geometry.type !== 'Polygon') continue;
      const ring = feature.geometry.coordinates[0].map(([lon, lat]) => cartesian(lon, lat, 1.5));
      viewer.entities.add({
        polyline: {
          positions: ring,
          width: 2,
          material: new Cesium.PolylineDashMaterialProperty({
            color: REGION_COLOR.withAlpha(0.75),
            dashLength: 12,
          }),
          arcType: Cesium.ArcType.NONE,
        },
      });
    }
  } catch {
    /* 区域边界是锦上添花，失败不影响主流程 */
  }
}

async function loadBuildings() {
  if (!viewer || buildingsLoaded) return;
  buildingsLoaded = true;
  buildingState.value = '空域模型加载中…';
  try {
    const res = await fetch('/worlds/lhasa_chengguan/building/buildings.geojson');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = (await res.json()) as {
      features: Array<{
        properties: { Height?: number };
        geometry: { type: string; coordinates: number[][][][] | number[][][] };
      }>;
    };

    const instances: Cesium.GeometryInstance[] = [];
    for (const feature of data.features) {
      const height = Math.max(2.5, Number(feature.properties?.Height ?? 6));
      // 蓝灰体块：底图已经压灰，体块要比底图更深一档才立得住，越高的楼略深
      const light = 0.66 - Math.min(0.2, height / 300);
      const color = Cesium.Color.fromHsl(0.58, 0.3, light, 1);
      const attr = Cesium.ColorGeometryInstanceAttribute.fromColor(color);
      const polygons =
        feature.geometry.type === 'MultiPolygon'
          ? (feature.geometry.coordinates as number[][][][])
          : [feature.geometry.coordinates as number[][][]];

      for (const polygon of polygons) {
        if (!polygon.length) continue;
        const outer = polygon[0].map(([lon, lat]) => cartesian(lon, lat, 0));
        if (outer.length < 3) continue;
        const holes = polygon.slice(1).map(
          (ring) => new Cesium.PolygonHierarchy(ring.map(([lon, lat]) => cartesian(lon, lat, 0))),
        );
        instances.push(
          new Cesium.GeometryInstance({
            geometry: new Cesium.PolygonGeometry({
              polygonHierarchy: new Cesium.PolygonHierarchy(outer, holes),
              height: 0,
              extrudedHeight: height,
              vertexFormat: Cesium.PerInstanceColorAppearance.VERTEX_FORMAT,
            }),
            attributes: { color: attr },
          }),
        );
      }
    }

    buildingPrimitive = new Cesium.Primitive({
      geometryInstances: instances,
      appearance: new Cesium.PerInstanceColorAppearance({ flat: false, translucent: false }),
      asynchronous: true,
    });
    buildingPrimitive.show = showBuildings.value;
    viewer.scene.primitives.add(buildingPrimitive);
    buildingState.value = `空域模型 · ${data.features.length.toLocaleString()} 栋`;
  } catch {
    buildingState.value = '空域模型加载失败';
  }
}

function drawRoute() {
  const source = routeSource;
  if (!source) return;
  source.entities.removeAll();

  // 默认把全部已算好的航线都画出来：派三架只看得到一条线时，用户没法判断
  // 航线之间有没有打架。当前选中的那条保持醒目，其余降为半透明。
  const items = mission.visibleRoutes;
  if (items.length === 0) return;
  const multi = items.length > 1;
  items.forEach((item) => {
    const color = multi ? seriesColor(item.colorIndex) : ROUTE_COLOR;
    const dim = multi && !item.active;
    if (item.route) {
      drawMissionRoute(source, item.route, { color, dim });
      return;
    }
    if (item.plan) drawPlanRoute(source, item.plan, { color, dim });
  });
}

/** 单段航线：白描边 + 芯线 + 微弱辉光，起终点各一个标记 */
function drawPlanRoute(
  source: Cesium.CustomDataSource,
  plan: NonNullable<typeof mission.plan>,
  opts: { color: Cesium.Color; dim: boolean },
) {
  const { color, dim } = opts;
  const points = plan.plan.waypoints
    .filter((w) => w.lon !== null && w.lat !== null)
    .map((w) => cartesian(w.lon!, w.lat!, w.z));

  if (points.length >= 2) {
    // 浅色底图上用白色描边 + 深色芯线，保证任何缩放下都清晰
    source.entities.add({
      polyline: {
        positions: points,
        width: dim ? 6 : 9,
        arcType: Cesium.ArcType.NONE,
        material: Cesium.Color.WHITE.withAlpha(dim ? 0.55 : 0.85),
      },
    });
    source.entities.add({
      polyline: {
        positions: points,
        width: dim ? 3 : 4.5,
        arcType: Cesium.ArcType.NONE,
        material: dim ? color.withAlpha(0.55) : color,
      },
    });
    if (!dim) {
      source.entities.add({
        polyline: {
          positions: points,
          width: 16,
          arcType: Cesium.ArcType.NONE,
          material: new Cesium.PolylineGlowMaterialProperty({
            glowPower: 0.12,
            color: color.withAlpha(0.22),
          }),
        },
      });
    }
  }

  const start = plan.start;
  const goal = plan.goal;
  const alt = plan.flightAltitude ?? 80;
  // 终点高度由后端按「终点与建筑的关系」判定（楼内 → 楼顶 + 10 m，空地 → 10 m），
  // 不再跟巡航高度画在一起，否则标记会飘在 80 m 上看不出低了
  const goalAlt = goal.z > 0 ? goal.z : alt;
  source.entities.add({
    position: cartesian(start.lon, start.lat, alt),
    point: { pixelSize: dim ? 8 : 11, color: START_COLOR, outlineColor: Cesium.Color.WHITE, outlineWidth: 2 },
    label: dim ? undefined : labelOpts('起点', START_COLOR),
  });
  source.entities.add({
    position: cartesian(goal.lon, goal.lat, goalAlt),
    point: { pixelSize: dim ? 8 : 11, color: GOAL_COLOR, outlineColor: Cesium.Color.WHITE, outlineWidth: 2 },
    label: dim ? undefined : labelOpts('终点', GOAL_COLOR),
  });

  if (dim) return;
  for (const [lon, lat, top] of [
    [start.lon, start.lat, alt],
    [goal.lon, goal.lat, goalAlt],
  ] as Array<[number, number, number]>) {
    source.entities.add({
      polyline: {
        positions: [cartesian(lon, lat, 0), cartesian(lon, lat, top)],
        width: 1,
        arcType: Cesium.ArcType.NONE,
        material: new Cesium.PolylineDashMaterialProperty({
          color: Cesium.Color.fromCssColorString('#94a3b8').withAlpha(0.8),
          dashLength: 8,
        }),
      },
    });
  }
}

/** 单机巡回航线：去程实线，返航橙色虚线，停靠点按顺序编号 */
function drawMissionRoute(
  source: Cesium.CustomDataSource,
  route: MissionRoute,
  opts: { color: Cesium.Color; dim: boolean },
) {
  const { color, dim } = opts;
  const alt = route.altitude;
  for (const leg of route.legs) {
    const points = leg.waypoints.map((w) => cartesian(w.lon, w.lat, w.z || alt));
    if (points.length < 2) continue;

    if (leg.kind === 'return') {
      // 返程与去程共用同一条走廊（实测对应点偏差中位 0.5 m、最大 2.2 m），
      // 两条线在视觉上几乎完全重合。原来给返程套了 6 px 白描边，
      // 反而把去程芯线盖成一条浅色带，看起来像"只有一条线"。
      // 这里去掉白描边，改用高对比的橙色虚线叠在去程之上。
      source.entities.add({
        polyline: {
          positions: points,
          width: dim ? 2.6 : 3.6,
          arcType: Cesium.ArcType.NONE,
          material: new Cesium.PolylineDashMaterialProperty({
            color: dim ? RETURN_COLOR.withAlpha(0.6) : RETURN_COLOR,
            dashLength: 20,
          }),
        },
      });
      if (!dim) {
        const mid = points[Math.floor(points.length / 2)];
        source.entities.add({ position: mid, label: labelOpts('返航', RETURN_COLOR) });
      }
      continue;
    }

    source.entities.add({
      polyline: {
        positions: points,
        width: dim ? 6 : 8.5,
        arcType: Cesium.ArcType.NONE,
        material: Cesium.Color.WHITE.withAlpha(dim ? 0.55 : 0.85),
      },
    });
    source.entities.add({
      polyline: {
        positions: points,
        width: dim ? 3 : 4.2,
        arcType: Cesium.ArcType.NONE,
        material: dim ? color.withAlpha(0.55) : color,
      },
    });
  }

  // 起飞点（返航终点也是这里）——高度取第一段实际起点，别用巡航高度顶替
  source.entities.add({
    position: cartesian(
      route.legs[0]?.from.lon ?? route.stops[0].lon,
      route.legs[0]?.from.lat ?? route.stops[0].lat,
      route.legs[0]?.waypoints[0]?.z ?? alt,
    ),
    point: { pixelSize: dim ? 8 : 11, color: START_COLOR, outlineColor: Cesium.Color.WHITE, outlineWidth: 2 },
    label: dim ? undefined : labelOpts(route.returnHome ? '起飞 / 返航点' : '起飞点', START_COLOR),
  });

  // 依次经过的停靠点：高度取该段航点末点的 z（楼顶+10 / 空地 10 的实际值），
  // 不能再用巡航高度，否则标记飘在 100 m，和实际飞到的高度对不上
  const goLegs = route.legs.filter((l) => l.kind === 'go');
  route.stops.forEach((stop, index) => {
    const leg = goLegs[index];
    const stopZ = leg?.waypoints[leg.waypoints.length - 1]?.z ?? alt;
    source.entities.add({
      position: cartesian(stop.lon, stop.lat, stopZ),
      point: {
        pixelSize: dim ? 9 : 13,
        color: STOP_COLOR,
        outlineColor: Cesium.Color.WHITE,
        outlineWidth: dim ? 1.5 : 2.5,
      },
      label: dim ? undefined : labelOpts(`${index + 1} ${stop.name}`, STOP_TEXT_COLOR),
    });
  });
}

function labelOpts(text: string, color: Cesium.Color) {
  return {
    text,
    font: '500 12px system-ui, sans-serif',
    fillColor: color,
    outlineColor: Cesium.Color.WHITE,
    outlineWidth: 3,
    style: Cesium.LabelStyle.FILL_AND_OUTLINE,
    pixelOffset: new Cesium.Cartesian2(0, -22),
    disableDepthTestDistance: Number.POSITIVE_INFINITY,
  };
}

function drawDraft() {
  const source = draftSource;
  if (!source) return;
  source.entities.removeAll();
  // 只有在地图上选点时才画草稿点：否则那两个默认点会长期停在布达拉宫，
  // 和真实航线混在一起，看起来像「起点永远在布达拉宫」。
  if (mission.picking !== 'start' && mission.picking !== 'goal') return;
  const alt = mission.draft.flightAltitude;
  source.entities.add({
    position: cartesian(mission.draft.start.lon, mission.draft.start.lat, alt),
    point: { pixelSize: 9, color: START_COLOR.withAlpha(0.9), outlineColor: Cesium.Color.WHITE, outlineWidth: 2 },
    label: labelOpts('起点', START_COLOR),
  });
  source.entities.add({
    position: cartesian(mission.draft.goal.lon, mission.draft.goal.lat, alt),
    point: { pixelSize: 9, color: GOAL_COLOR.withAlpha(0.9), outlineColor: Cesium.Color.WHITE, outlineWidth: 2 },
    label: labelOpts('终点', GOAL_COLOR),
  });
}

/** 簇内取"最需要关注"的状态：维护 > 离线 > 飞行中 > 返航 > 已指派 > 待命 */
const STATUS_PRIORITY: Record<string, number> = {
  maintenance: 6,
  offline: 5,
  in_flight: 4,
  returning: 3,
  assigned: 2,
  idle: 1,
};

type FleetUav = (typeof fleet.uavs)[number];

function dominantStatus(list: FleetUav[]): string {
  return [...list].sort(
    (a, b) => (STATUS_PRIORITY[b.status] ?? 0) - (STATUS_PRIORITY[a.status] ?? 0),
  )[0].status;
}

function drawFleet() {
  const source = fleetSource;
  if (!source) return;
  source.entities.removeAll();

  // 单基站下 10 架机坐标完全重合：逐个画会被压成 1 个图标、标签叠 10 层。
  // 按坐标分组，>1 架的组聚成一个簇（图标 + 数量），组内状态一致才带状态词。
  const groups = new Map<string, FleetUav[]>();
  for (const uav of fleet.uavs) {
    const key = `${uav.position.x.toFixed(1)},${uav.position.y.toFixed(1)}`;
    const list = groups.get(key);
    if (list) list.push(uav);
    else groups.set(key, [uav]);
  }

  for (const group of groups.values()) {
    const head = group[0];
    const pos = fleet.frame
      ? localToLonLat(head.position.x, head.position.y, fleet.frame)
      : null;
    if (!pos) continue;

    const isCluster = group.length > 1;
    const status = isCluster ? dominantStatus(group) : head.status;
    const meta = statusMeta(status);
    // 选中那架可能藏在簇里：高亮簇并在标签上点名，让人知道选的是哪一架
    const selected = group.find((u) => u.id === fleet.selectedUavId);
    const uniform = group.every((u) => u.status === head.status);
    const text = isCluster
      ? selected
        ? `${selected.id} · ${group.length} 架`
        : uniform
          ? `基站 · ${group.length} 架${meta.text}`
          : `基站 · ${group.length} 架`
      : selected
        ? `${head.id} · ${meta.text}`
        : head.id;

    source.entities.add({
      position: cartesian(pos.lon, pos.lat, Math.max(head.position.z ?? 0, 2)),
      billboard: {
        image: uavIcon(status),
        width: selected ? 30 : isCluster ? 28 : 24,
        height: selected ? 30 : isCluster ? 28 : 24,
        verticalOrigin: Cesium.VerticalOrigin.CENTER,
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
        distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, 12000),
      },
      label: {
        text,
        font: selected ? '600 12px system-ui, sans-serif' : '500 11px system-ui, sans-serif',
        show: mode.value === '3d',
        fillColor: Cesium.Color.fromCssColorString('#0f172a'),
        outlineColor: Cesium.Color.WHITE,
        outlineWidth: 3.5,
        style: Cesium.LabelStyle.FILL_AND_OUTLINE,
        pixelOffset: new Cesium.Cartesian2(0, 26),
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
        // 簇比单架重要：拉远也要看得见数量；单架维持原来的 3500 m 防重叠
        distanceDisplayCondition: isCluster
          ? new Cesium.DistanceDisplayCondition(0, 12000)
          : selected
            ? new Cesium.DistanceDisplayCondition(0, 9000)
            : new Cesium.DistanceDisplayCondition(0, 3500),
      },
    });
  }
}

function drawTasks() {
  const source = taskSource;
  if (!source) return;
  source.entities.removeAll();
  mission.taskPoints.forEach((task, index) => {
    source.entities.add({
      position: cartesian(task.lon, task.lat, 4),
      point: {
        pixelSize: 9,
        color: Cesium.Color.fromCssColorString('#f59e0b'),
        outlineColor: Cesium.Color.WHITE,
        outlineWidth: 2,
      },
      label: {
        text: `${index + 1}. ${task.name}`,
        font: '500 11px system-ui, sans-serif',
        fillColor: Cesium.Color.fromCssColorString('#92400e'),
        outlineColor: Cesium.Color.WHITE,
        outlineWidth: 3,
        style: Cesium.LabelStyle.FILL_AND_OUTLINE,
        pixelOffset: new Cesium.Cartesian2(0, -18),
        disableDepthTestDistance: Number.POSITIVE_INFINITY,
      },
    });
  });
}

/** 补点弹框打开时，把每行的位置/高度画出来：改一个数就能立刻看到点在哪、多高 */
function drawClarify() {
  const source = clarifySource;
  if (!source) return;
  source.entities.removeAll();
  if (!mission.clarify.open) return;

  mission.clarify.rows.forEach((row, index) => {
    if (row.lon === null || row.lat === null) return;
    // 高度留空（null）= 自动：有按楼顶/空地算出来的值就直接画在那个高度，没有先贴地
    const alt =
      row.alt !== null && Number.isFinite(row.alt)
        ? Math.max(1, row.alt)
        : row.autoAlt !== null && Number.isFinite(row.autoAlt)
          ? Math.max(1, row.autoAlt)
          : 1;
    source.entities.add({
      position: cartesian(row.lon, row.lat, alt),
      point: {
        pixelSize: 12,
        color: CLARIFY_COLOR,
        outlineColor: Cesium.Color.WHITE,
        outlineWidth: 2.5,
      },
      label: labelOpts(`${index + 1} ${row.name} · ${alt}m`, CLARIFY_TEXT_COLOR),
    });
    // 点到地面的虚线，一眼看出这个任务点定在多高
    source.entities.add({
      polyline: {
        positions: [cartesian(row.lon, row.lat, 0), cartesian(row.lon, row.lat, alt)],
        width: 1.5,
        arcType: Cesium.ArcType.NONE,
        material: new Cesium.PolylineDashMaterialProperty({
          color: CLARIFY_COLOR.withAlpha(0.75),
          dashLength: 8,
        }),
      },
    });
  });
}

onMounted(() => {
  setupViewer();
  window.addEventListener('keydown', onEscape);
  watch(
    () => mission.routeVersion,
    () => drawRoute(),
    { immediate: true },
  );
  watch(
    () => fleet.uavs,
    () => drawFleet(),
    { deep: true, immediate: true },
  );
  watch(
    () => mission.taskPoints,
    () => drawTasks(),
    { deep: true, immediate: true },
  );
  watch(
    () => [mission.clarify.open, mission.clarify.rows, mission.clarify.pickingKey] as const,
    () => drawClarify(),
    { deep: true, immediate: true },
  );
  watch(
    () => [mission.draft.start, mission.draft.goal, mission.draft.flightAltitude, mission.picking],
    () => drawDraft(),
    { deep: true, immediate: true },
  );
  watch(
    () => mission.focus,
    (focus) => {
      if (!focus || !viewer) return;
      viewer.camera.flyToBoundingSphere(
        new Cesium.BoundingSphere(cartesian(focus.lon, focus.lat, 0), 600),
        {
          offset: new Cesium.HeadingPitchRange(0, Cesium.Math.toRadians(-48), Math.max(1100, focus.alt)),
          duration: 1.1,
        },
      );
    },
  );
  watch(
    () => fleet.model?.bbox,
    (bbox) => {
      if (bbox) warmTiles(bbox);
    },
    { immediate: true },
  );
});

/** 预取运营区底图瓦片，让 Cesium 首屏直接命中浏览器缓存 */
function warmTiles(bbox: { lonMin: number; lonMax: number; latMin: number; latMax: number }) {
  const hosts = ['a', 'b', 'c'];
  const jobs: string[] = [];
  for (const z of [14, 15]) {
    const n = 2 ** z;
    const xt = (lon: number) => Math.floor(((lon + 180) / 360) * n);
    const yt = (lat: number) => {
      const rad = (lat * Math.PI) / 180;
      return Math.floor(
        ((1 - Math.log(Math.tan(rad) + 1 / Math.cos(rad)) / Math.PI) / 2) * n,
      );
    };
    for (let x = xt(bbox.lonMin); x <= xt(bbox.lonMax); x += 1) {
      for (let y = yt(bbox.latMax); y <= yt(bbox.latMin); y += 1) {
        jobs.push(`https://${hosts[jobs.length % hosts.length]}.tile.openstreetmap.de/${z}/${x}/${y}.png`);
      }
    }
  }
  let i = 0;
  const worker = async () => {
    while (i < jobs.length) {
      const url = jobs[i++];
      // 用 Image 预加载，与 Cesium 的图片请求同模式，命中同一份 HTTP 缓存
      await new Promise<void>((resolve) => {
        const img = new Image();
        img.onload = () => resolve();
        img.onerror = () => resolve();
        img.src = url;
      });
    }
  };
  void Promise.all([worker(), worker(), worker(), worker()]);
}

function onEscape(event: KeyboardEvent) {
  if (event.key === 'Escape') mission.picking = null;
}

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onEscape);
  resizeObserver?.disconnect();
  clickHandler?.destroy();
  if (viewer && !viewer.isDestroyed()) viewer.destroy();
  viewer = null;
});

defineExpose({ setMode });
</script>

<style scoped>
.map-shell {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
  background: var(--map-bg);
}
.cesium-host {
  position: absolute;
  inset: 0;
}

/* 左上：视图模式 + 图层开关 */
.map-toolbar {
  position: absolute;
  top: 12px;
  left: 12px;
  z-index: 5;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--sp-2);
}
.map-toolbar .seg,
.map-toolbar .chip,
.map-zoom,
.map-status,
.map-legend {
  background: rgba(255, 255, 255, 0.94);
  backdrop-filter: blur(6px);
  box-shadow: var(--shadow-md);
}

/* 底部信息条：状态在左、图例在右，地图被抽屉挤窄时自动换行而不是互相压住 */
.map-bottom {
  position: absolute;
  left: 12px;
  right: 12px;
  bottom: 12px;
  z-index: 5;
  display: flex;
  align-items: flex-end;
  flex-wrap: wrap-reverse;
  gap: var(--sp-2);
  pointer-events: none;
}
.map-bottom > * {
  pointer-events: auto;
}
.chips {
  display: flex;
  gap: 6px;
}
.map-toolbar .chip {
  border-color: rgba(15, 23, 42, 0.08);
}

/* 右上：缩放 / 复位 */
.map-zoom {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 5;
  display: flex;
  flex-direction: column;
  padding: 3px;
  border-radius: var(--r-lg);
  border: 1px solid rgba(15, 23, 42, 0.08);
}
.map-zoom .icon-btn {
  width: 28px;
  height: 28px;
}

.pick-hint {
  position: absolute;
  top: 12px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 6;
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 7px 12px;
  border-radius: var(--r-full);
  background: rgba(31, 41, 55, 0.92);
  color: var(--on-brand);
  font-size: var(--fs-sm);
  box-shadow: var(--shadow-md);
}
.pick-hint button {
  border: 0;
  background: rgba(255, 255, 255, 0.16);
  color: var(--on-brand);
  border-radius: var(--r-full);
  padding: 3px 9px;
  font-size: var(--fs-xs);
  cursor: pointer;
}

.map-status {
  display: flex;
  gap: var(--sp-3);
  font-size: var(--fs-xs);
  color: var(--text-2);
  padding: 5px 10px;
  border-radius: var(--r-md);
  min-width: 0;
}

.map-legend {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  font-size: var(--fs-xs);
  color: var(--text-2);
  padding: 5px 10px;
  border-radius: var(--r-md);
  margin-left: auto;
}
.map-legend.collapsed {
  padding: 3px 4px;
}
.legend-toggle {
  border: 0;
  background: transparent;
  color: var(--brand);
  font-size: var(--fs-xs);
  cursor: pointer;
  padding: 2px 4px;
  border-radius: var(--r-sm);
}
.legend-toggle:hover {
  background: var(--brand-soft);
}
.map-legend .dot {
  display: inline-block;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin-right: 4px;
}
/* 图例色走 token；Cesium 那份字面量（START_COLOR / GOAL_COLOR / RETURN_COLOR …）
   不吃 CSS 变量，两边必须同值：起点 --ok、终点 --danger、返航 --warn、待确认 --info、无人机 --brand */
.dot.start {
  background: var(--ok);
}
.dot.goal {
  background: var(--danger);
}
.dot.uav {
  background: var(--brand);
}
.dot.clarify {
  background: var(--info);
}
.dot.return {
  background: var(--warn);
}
.credit {
  color: var(--muted);
}
.mono {
  font-family: var(--font-mono);
}
</style>
