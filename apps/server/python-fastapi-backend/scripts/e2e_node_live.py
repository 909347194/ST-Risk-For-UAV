"""Node(:3000) → Python(:8000) 真机联调自测

两段链路各测一遍：
  1. Node 产参 → Python 求解：POST node /api/v1/nl/parse 拿到 `request`，
     原样转发给 python /api/v1/paths/solve（Node README 承诺的唯一通路）
  2. Node client 的 4 条快捷路径直连 Python：
     allocateTasks / planPath / assessRisk / evaluateAdaptability

用法（两个服务都起好之后）：
    python scripts/e2e_node_live.py
    NODE_BASE=http://127.0.0.1:3000 PY_BASE=http://127.0.0.1:8000 python scripts/e2e_node_live.py

退出码 0 表示全部通过。故意不依赖 pytest / requests，任何装了 Python 的机器都能跑。
"""

import json
import os
import sys
import urllib.error
import urllib.request

NODE = os.environ.get("NODE_BASE", "http://127.0.0.1:3000")
PY = os.environ.get("PY_BASE", "http://127.0.0.1:8000")
TIMEOUT = 10  # node client.ts 默认 10s —— 超了就是真机的超时契约问题
LLM_TIMEOUT = 30  # /nl/parse 走 LLM，比普通调用慢

results: list[tuple[str, int | None, str]] = []  # (label, status, ok|expected|fail)


def call(base: str, method: str, path: str, body: dict | None = None, timeout: int = TIMEOUT):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{base}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw.decode(errors="replace")[:200]
    except (urllib.error.URLError, TimeoutError, OSError) as e:  # 超时 / 连接被拒
        return None, f"{type(e).__name__}: {e}"


def brief(body, keys):
    if isinstance(body, dict):
        return {k: body.get(k) for k in keys if k in body}
    return body


def record(label, status, body, keys=(), expect="ok", hint=""):
    """expect: ok=必须 200；any=只记录状态；422=期望 422（契约约定内的拒绝）"""
    if expect == "ok":
        mark = "OK  " if status == 200 else "FAIL"
    elif expect == "422":
        mark = "OK  " if status == 422 else "FAIL"
    else:
        mark = "----"
    results.append((label, status, "fail" if mark == "FAIL" else "ok"))
    print(f"[{mark}] {label} -> {status}")
    if keys:
        shown = brief(body, keys)
        if shown:
            print("       ", json.dumps(shown, ensure_ascii=False)[:400])
    if mark == "FAIL" or expect == "any":
        detail = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        print("       ", (hint + " " if hint else "") + detail[:400])


def uav(i, x, battery=1000.0, max_payload=5.0, speed=10.0):
    return {"id": f"uav-{i}", "position": {"x": x, "y": 0.0, "z": 0.0},
            "speed": speed, "max_payload": max_payload, "battery": battery,
            "status": "idle"}


print("=" * 72)
print(f"0) 健康检查  node={NODE}  python={PY}")
print("=" * 72)
record("node /api/v1/health", *call(NODE, "GET", "/api/v1/health"))
record("node /api/v1/nl/health", *call(NODE, "GET", "/api/v1/nl/health"),
       ("provider", "model", "apiKeyConfigured"))
record("py   /api/v1/health", *call(PY, "GET", "/api/v1/health"))

print()
print("=" * 72)
print("1) Node 产参 → Python 求解（nl/parse 的 request 原样转发）")
print("=" * 72)
instruction = os.environ.get("INSTRUCTION", "5个巡检点，做完落到最近机巢，2秒内出结果")
st, parsed = call(NODE, "POST", "/api/v1/nl/parse", {"instruction": instruction}, timeout=LLM_TIMEOUT)
record("node /nl/parse", st, brief(parsed, ("unsupported", "warnings")),
       hint="LLM 未配置时会是 502/504，看 node 日志")
if not isinstance(parsed, dict) or "request" not in parsed:
    print("解析失败，链路无法继续")
    sys.exit(1)

req = parsed["request"]
print(f"       request: uavs={len(req['uavs'])} tasks={len(req['tasks'])} stations={len(req['stations'])}")
print(f"       scenario: {json.dumps(req['scenario'], ensure_ascii=False)}")

if req["uavs"]:
    # 正常路径：Node 从自己的库读到 idle 机 → 直接转发就该 200
    record("py /paths/solve（request 原样转发）", *call(PY, "POST", "/api/v1/paths/solve", req),
           ("algorithm_used", "strategy_report"))
else:
    # 空机池：Node README 的既定约定 —— 转发过去就是 422，此处按预期记录
    print("       注意：Node 返回 uavs=[]（读库失败或库中无 idle 机），转发预期 422")
    record("py /paths/solve（空机池，预期 422）", *call(PY, "POST", "/api/v1/paths/solve", req),
           ("detail",), expect="422")

req_ok = dict(req)
if not req_ok["uavs"]:
    req_ok["uavs"] = [uav(1, 0.0), uav(2, 500.0, battery=900.0, max_payload=3.0)]
st3, solved = call(PY, "POST", "/api/v1/paths/solve", req_ok)
record("py /paths/solve（补齐 uavs）", st3, solved,
       ("algorithm_used", "strategy_report", "recharge_plans"))

print()
print("=" * 72)
print("2) Node client 的 4 条快捷路径（直连 Python）")
print("=" * 72)
record("py /tasks/allocate", *call(PY, "POST", "/api/v1/tasks/allocate", {
    "uavs": req_ok["uavs"],
    "tasks": req["tasks"],
    "algorithm": "cw",
    "params": {"charging_strategy": "greedy"},
    "stations": [{"id": "st-1", "position": {"x": 250, "y": 0, "z": 0},
                  "power": 50.0, "slots": 2}],
}), ("algorithm_used", "allocations", "recharge_plans"))

record("py /adaptability/evaluate", *call(PY, "POST", "/api/v1/adaptability/evaluate",
       {"uav": req_ok["uavs"][0], "task": req["tasks"][0]}), ("result",))

record("py /risk/assess", *call(PY, "POST", "/api/v1/risk/assess", {
    "uav": req_ok["uavs"][0],
    "task": req["tasks"][0],
    "obstacles": [{"center": {"x": 50, "y": 0, "z": 0}, "radius": 5.0}],
    "weather_factor": 0.3,
}), ("assessment", "pass_check"))

record("py /paths/plan", *call(PY, "POST", "/api/v1/paths/plan", {
    "uav_id": req_ok["uavs"][0]["id"],
    "task_id": req["tasks"][0]["id"],
    "start": {"x": 0, "y": 0, "z": 0},
    "goal": {"x": 100, "y": 100, "z": 0},
    "obstacles": [{"center": {"x": 50, "y": 50, "z": 0}, "radius": 10.0}],
    "algorithm": "astar",
    "grid_resolution": 5.0,
    "params": {"grid_resolution": 5.0, "search_margin": 20.0},
}), ("algorithm_used",))

print()
print("=" * 72)
failed = [r for r in results if r[2] == "fail"]
print(f"汇总: {len(results) - len(failed)}/{len(results)} 通过")
for label, status, kind in failed:
    print(f"  - 未通过: {label} ({status})")
sys.exit(1 if failed else 0)
