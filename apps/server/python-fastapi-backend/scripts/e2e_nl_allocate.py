"""自然语言 → 任务分配端到端自测 —— NL(Node) → Python(:8000)

验证 Node 的 `/api/v1/nl/parse` 能把中文指令解析成 **Python /tasks/allocate 可直接
消费的报文**，并且算法推导、坐标注入、不支持场景识别都按预期走。

四条用例：
  1. 单机单目标   → access_mode=single，算法 hungarian，1 个 urgent 任务
  2. 多目标+坐标  → access_mode=multi，算法 cw，坐标按注入生效，代调 Python 分配成功
  3. 机型异构     → heterogeneous=true，算法 de，带 de 的种群参数
  4. 闲聊         → 任务为空，且有明确 warning（不静默返回空报文）

为什么必须校验第 2 条到最后：只跑通解析不算通，报文还得真的能被 Python 接受。
分配结果里的 estimated_cost 必须非零，否则说明坐标没进去、所有任务挤在原点。

用法（Node + Python 都起好，且 .env 里配了 DEEPSEEK_API_KEY）：
    python scripts/e2e_nl_allocate.py
    python scripts/e2e_nl_allocate.py --skip-llm     # 只查端点存活，不烧 token

退出码 0 = 全部通过。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

# 允许指向非默认端口的实例（如并行验证时用 PORT=3100 起的那份）
NODE = os.environ.get("NL_NODE_URL", "http://127.0.0.1:3000")
PY = os.environ.get("NL_PY_URL", "http://127.0.0.1:8000")

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 忽略系统代理


def call(method: str, url: str, body: dict | None = None, timeout: int = 120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with _opener.open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"raw": raw[:400]}
    except urllib.error.URLError as e:
        return 0, {"error": f"连不上 {url}: {e.reason}"}


class Check:
    def __init__(self) -> None:
        self.items: list[tuple[str, bool, str]] = []

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.items.append((name, bool(ok), detail))

    def summary(self) -> int:
        print()
        print("─" * 68)
        bad = 0
        for name, ok, detail in self.items:
            mark = "PASS" if ok else "FAIL"
            print(f"  [{mark}] {name}" + (f"  —— {detail}" if detail else ""))
            bad += 0 if ok else 1
        print("─" * 68)
        print(f"  {len(self.items) - bad}/{len(self.items)} 项通过")
        return 0 if bad == 0 else 1


ALLOC_KEYS = {"uavs", "tasks", "stations", "algorithm", "params", "energy_strategy"}


def parse(instruction: str, **extra) -> tuple[int, dict]:
    body = {"instruction": instruction, **extra}
    st, data = call("POST", f"{NODE}/api/v1/nl/parse", body, timeout=180)
    if st != 200:
        detail = data.get("message") if isinstance(data, dict) else data
        print(f"    ! HTTP {st}: {str(detail)[:300]}")
    return st, data


def main(args: argparse.Namespace) -> int:
    ck = Check()

    st, _ = call("GET", f"{NODE}/api/v1/health")
    ck.add("Node 存活", st == 200, f"HTTP {st}")
    st, health = call("GET", f"{NODE}/api/v1/nl/health")
    ck.add(
        "NL 模型可用",
        st == 200 and bool(health.get("apiKeyConfigured")),
        f"{health.get('provider')}/{health.get('model')} key={'有' if health.get('apiKeyConfigured') else '缺'}",
    )
    st, _ = call("GET", f"{PY}/api/v1/health")
    ck.add("Python 存活", st == 200, f"HTTP {st}")
    if args.skip_llm:
        return ck.summary()

    # ── 用例 1：单机单目标 + 真实地名 ──────────────────────
    print("\n[1/5] 单机单目标（地名落坐标）…")
    t0 = time.time()
    st, r1 = parse("3架无人机待命，派最近的一架去色拉寺侦察，那边是紧急情况")
    dt = time.time() - t0
    ck.add("① 返回 200", st == 200, f"HTTP {st} · {dt:.1f}s")
    if st == 200:
        ck.add(
            "① access_mode=single",
            r1["scenario"]["access_mode"] == "single",
            str(r1["scenario"]["access_mode"]),
        )
        ck.add(
            "① 算法 hungarian",
            r1["request"]["algorithm"] == "hungarian",
            r1["request"]["algorithm"],
        )
        ck.add("① 识别 1 个任务", len(r1["tasks"]) == 1, f"{len(r1['tasks'])} 个")
        if r1["tasks"]:
            t = r1["tasks"][0]
            ck.add("① 紧急 → urgent", t["priority"] == "urgent", t["priority"])
            ck.add(
                "① 地名命中 POI 库（色拉寺）",
                bool(t.get("poi")) and "色拉寺" in t["poi"]["name"],
                f'{t.get("place")} → {(t.get("poi") or {}).get("name")}',
            )
            ck.add(
                "① 坐标来自库不是模型编的",
                t["positionSource"] == "poi" and not t["coordinateMissing"],
                f'via {t["positionSource"]} ({t["position"]["x"]:.0f},{t["position"]["y"]:.0f})',
            )
        ck.add(
            "① 报文符合 AllocateRequest",
            set(r1["request"]) == ALLOC_KEYS,
            f"缺 {ALLOC_KEYS - set(r1['request'])}" if set(r1["request"]) != ALLOC_KEYS else "字段齐",
        )

    # ── 用例 2：多目标巡回（三个地名）+ 代调 Python ────────
    print("\n[2/5] 多目标巡回 + 地名落坐标 + 代调分配 …")
    t0 = time.time()
    st, r2 = parse("一架无人机依次去大昭寺、色拉寺、罗布林卡巡检，色拉寺那个最急", execute=True)
    dt = time.time() - t0
    ck.add("② 返回 200", st == 200, f"HTTP {st} · {dt:.1f}s")
    if st == 200:
        ck.add(
            "② access_mode=multi",
            r2["scenario"]["access_mode"] == "multi",
            str(r2["scenario"]["access_mode"]),
        )
        ck.add("② 算法 cw", r2["request"]["algorithm"] == "cw", r2["request"]["algorithm"])
        ck.add("② 识别 3 个任务", len(r2["tasks"]) == 3, f"{len(r2['tasks'])} 个")
        got = [t["position"] for t in r2["tasks"]]
        ck.add(
            "② 三个地名全部命中",
            all(t.get("poi") for t in r2["tasks"])
            and all(t["positionSource"] == "poi" for t in r2["tasks"]),
            str([(t.get("place"), (t.get("poi") or {}).get("match")) for t in r2["tasks"]]),
        )
        ck.add(
            "② 坐标互不相同（没挤到原点）",
            len({(round(g["x"]), round(g["y"])) for g in got}) == 3,
            str([(round(g["x"]), round(g["y"])) for g in got]),
        )
        alloc = r2.get("allocation")
        ck.add("② Python 分配有返回", isinstance(alloc, dict), type(alloc).__name__)
        if isinstance(alloc, dict):
            ck.add(
                "② 全部任务已分配",
                len(alloc.get("allocations", [])) == 3 and not alloc.get("unassigned_tasks"),
                f"{len(alloc.get('allocations', []))} 条 / 未分配 {len(alloc.get('unassigned_tasks', []))}",
            )
            costs = [a["estimated_cost"] for a in alloc.get("allocations", [])]
            ck.add(
                "② 代价非零（坐标确实进了求解器）",
                bool(costs) and min(costs) > 0,
                f"min={min(costs):.1f}" if costs else "无代价",
            )
            ck.add(
                "② 用的就是推导出的算法",
                alloc.get("algorithm_used") == r2["request"]["algorithm"],
                str(alloc.get("algorithm_used")),
            )

    # ── 用例 3：机型异构 → de ─────────────────────────────
    print("\n[3/5] 机型异构 …")
    st, r3 = parse("两架无人机机型不一样，一架载重5kg一架载重2kg，去大昭寺和罗布林卡送药")
    ck.add("③ 返回 200", st == 200, f"HTTP {st}")
    if st == 200:
        ck.add(
            "③ heterogeneous=true",
            r3["scenario"]["heterogeneous"] is True,
            str(r3["scenario"]["heterogeneous"]),
        )
        ck.add("③ 算法 de", r3["request"]["algorithm"] == "de", r3["request"]["algorithm"])
        ck.add(
            "③ 带 de 种群参数",
            isinstance(r3["request"]["params"], dict)
            and "pop_size" in (r3["request"]["params"] or {}),
            str(r3["request"]["params"]),
        )

    # ── 用例 4：闲聊不应编任务 ────────────────────────────
    print("\n[4/5] 闲聊 …")
    st, r4 = parse("你好")
    ck.add("④ 返回 200", st == 200, f"HTTP {st}")
    if st == 200:
        ck.add("④ 不编造任务", len(r4["tasks"]) == 0, f"{len(r4['tasks'])} 个")
        ck.add(
            "④ 明确告警而非静默",
            any("未从自然语言识别到任务" in w for w in r4["warnings"]),
            f"{len(r4['warnings'])} 条 warning",
        )

    # ── 用例 5：查不到地名必须整单拒绝 ─────────────────────
    print("\n[5/5] 未识别地名 …")
    st, r5 = parse("派无人机去火星基地和赛博坦广场巡检")
    ck.add("⑤ 返回 422", st == 422, f"HTTP {st}")
    if st == 422:
        ck.add(
            "⑤ 明说未识别到真实地名",
            r5.get("message") == "未识别到真实地名",
            str(r5.get("message")),
        )
        ck.add(
            "⑤ 列出全部未识别地名",
            set(r5.get("unrecognized", [])) >= {"火星基地"},
            str(r5.get("unrecognized")),
        )

    return ck.summary()


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="自然语言 → 任务分配端到端自测")
    ap.add_argument("--skip-llm", action="store_true", help="只检查端点存活，不调用模型")
    raise SystemExit(main(ap.parse_args()))
