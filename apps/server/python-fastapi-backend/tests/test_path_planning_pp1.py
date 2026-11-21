"""pp1 引擎口径测试 —— 对齐 path_planning1 v0.4.0 使用说明

覆盖文档里最容易被服务层做错的几条：
- 请求 z 是**绝对高程**，``z<=0`` 才当"未指定"；带外必须报 ``out_of_flight_band`` 而不是静默抬高；
- ``params`` 认库的原生键（roi / vehicle / agl_* ...），未知键不能静默忽略；
- 回执要区分 不可行 / 降级 / 正常，距离与时长以库的 ``length_m`` / ``duration_s`` 为准；
- ``ctx`` 按"区域 + 障碍 + 参数"复用，不是每请求新建。
"""

from fastapi.testclient import TestClient

from src.algorithms.path_planning import pp1_adapter
from src.main import app

client = TestClient(app, raise_server_exceptions=False)

URL = "/api/v1/paths/plan"


def _payload(**over) -> dict:
    body = {
        "uav_id": "uav-0",
        "task_id": "task-0",
        "start": {"x": 0.0, "y": 0.0, "z": 0.0},
        "goal": {"x": 120.0, "y": 0.0, "z": 0.0},
        "obstacles": [{"center": {"x": 60.0, "y": 0.0, "z": 0.0}, "radius": 12.0}],
        "algorithm": "pp1",
    }
    body.update(over)
    return body


def test_plan_reports_library_metrics_verbatim():
    """长度 / 时长直接用库的 length_m、duration_s，不拿 length/speed 重算"""
    resp = client.post(URL, json=_payload())

    assert resp.status_code == 200, resp.text
    plan = resp.json()["plan"]
    metrics = plan["metrics"]
    assert metrics["length_m"] == plan["total_distance"]
    assert metrics["duration_s"] == plan["estimated_time"]
    assert metrics["failure_code"] == "none"
    assert plan["degraded"] is False
    assert len(plan["waypoints"]) > 2


def test_plan_zero_z_means_unspecified_altitude():
    """z=0 是"没给高度"，按默认巡航真高补，输出落在飞行带内"""
    resp = client.post(URL, json=_payload())

    assert resp.status_code == 200, resp.text
    zs = [w["position"]["z"] for w in resp.json()["plan"]["waypoints"]]
    assert min(zs) >= 10.0 - 1e-6
    assert max(zs) <= 120.0 + 1e-6


def test_plan_out_of_flight_band_is_4xx_not_silently_clamped():
    """z=200 m 绝对高程 → 真高带外，必须报错并带 failure_code，不能悄悄改成 120"""
    resp = client.post(URL, json=_payload(start={"x": 0.0, "y": 0.0, "z": 200.0}))

    assert resp.status_code == 400, resp.text
    assert "out_of_flight_band" in resp.json()["detail"]


def test_plan_accepts_native_pp1_params():
    """原生参数（嵌套 roi / vehicle + agl_*）透传给库，飞行带随之收窄"""
    resp = client.post(URL, json=_payload(params={
        "roi": {"width_ratio": 0.35},
        "vehicle": {"v_max_mps": 15.0},
        "agl_min_m": 20.0,
        "agl_max_m": 60.0,
    }))

    assert resp.status_code == 200, resp.text
    zs = [w["position"]["z"] for w in resp.json()["plan"]["waypoints"]]
    assert min(zs) >= 20.0 - 1e-6
    assert max(zs) <= 60.0 + 1e-6


def test_plan_unknown_param_is_400_with_library_message():
    """拼错的参数不能被吞掉（Node 转发的是自由 dict，最容易出这种）"""
    resp = client.post(URL, json=_payload(params={"max_iteration": 10}))

    assert resp.status_code == 400, resp.text
    assert "未知键" in resp.json()["detail"]


def test_plan_start_inside_obstacle_is_endpoint_error():
    """起终点落在障碍里 → 端点类失败码，400（改点就能解决）"""
    resp = client.post(URL, json=_payload(start={"x": 60.0, "y": 0.0, "z": 0.0}))

    assert resp.status_code == 400, resp.text
    assert "start_or_goal_blocked" in resp.json()["detail"]


def test_plan_reuses_context_for_same_world_and_params():
    """同样的区域 + 障碍 + 参数只建一次 ctx"""
    pp1_adapter.clear_cache()

    assert client.post(URL, json=_payload()).status_code == 200
    assert client.post(URL, json=_payload()).status_code == 200

    info = pp1_adapter.cache_info()
    assert info["misses"] == 1
    assert info["hits"] == 1


def test_plan_rebuilds_context_when_params_change():
    pp1_adapter.clear_cache()

    assert client.post(URL, json=_payload()).status_code == 200
    assert client.post(URL, json=_payload(params={"seed": 7})).status_code == 200

    assert pp1_adapter.cache_info()["misses"] == 2


def test_param_translation_keeps_native_sections_and_legacy_aliases():
    """原生嵌套参数与旧平铺参数可以混用，旧名翻译成等价旋钮"""
    from src.algorithms.path_planning.pp1_adapter import _translate_params

    out = _translate_params(
        {"grid_resolution": 6, "max_iterations": 900,
         "roi": {"width_ratio": 0.4}, "spacing_m": 8},
        5.0,
    )

    assert out["spacing_m"] == [8.0, 8.0, 8.0]          # 原生 spacing_m 优先且归一成三轴
    assert out["planner"]["rrt_max_iters"] == 900
    assert out["roi"] == {"width_ratio": 0.4}


def test_service_marks_degraded_when_trajectory_missing(monkeypatch):
    """ok + 无轨迹时间是降级：estimated_time 退化成 length/speed，degraded=true"""
    from src.algorithms.path_planning.pp1_adapter import WaypointList
    from src.domain.models import Position, Waypoint
    from src.services.route_planning import service as svc

    fake = WaypointList(
        [Waypoint(position=Position(x=0, y=0, z=30), arrival_time=0.0),
         Waypoint(position=Position(x=100, y=0, z=30), arrival_time=0.0)],
        {"status": "ok", "failure_code": "none", "degraded": True,
         "length_m": 100.0, "duration_s": None},
    )
    monkeypatch.setattr(svc, "get_algorithm", lambda *a, **k: lambda **kw: fake)

    plan = svc.plan_path(
        uav_id="u", task_id="t",
        start=Position(x=0, y=0), goal=Position(x=100, y=0),
        obstacles=[], speed=10.0,
    )

    assert plan.degraded is True
    assert plan.total_distance == 100.0
    assert plan.estimated_time == 10.0       # 100 m / 10 m/s，仅降级时允许这样估
