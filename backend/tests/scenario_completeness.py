"""站点完整率新口径验收脚本：按任务情景逐步调用真实接口并断言。

情景：S14 九点时段四次应报，三次已审核，09:45 迟到审核与签认同时提交；
重传两遍 09:30 观测；两处核查实报数与补评资格；补评办结后再送十点观测，
验证各站点各考核时段仍按原标准分开计分。

用法：先启动后端（./run.sh），再执行
    .venv/bin/python tests/scenario_completeness.py
"""
from __future__ import annotations

import json
import sys
import urllib.request
from urllib.parse import urlencode

BASE = "http://127.0.0.1:8000"
PERIOD_09 = "2026-11-30 09:00"
PERIOD_10 = "2026-11-30 10:00"
FAILURES: list[str] = []


def api(method: str, path: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode("utf-8"))


def check(label: str, actual, expected) -> None:
    ok = actual == expected
    print(f"  [{'OK' if ok else 'FAIL'}] {label}：实际={actual!r} 期望={expected!r}")
    if not ok:
        FAILURES.append(f"{label}: 实际={actual!r} 期望={expected!r}")


def completeness(station: str, period: str) -> dict:
    return api("GET", f"/api/cross/quality/completeness/{station}?{urlencode({'period': period})}")["data"]


def main() -> int:
    print("== 0. 健康检查 ==")
    health = api("GET", "/api/health")
    check("服务可用", health["ok"], True)

    print("== 1. 签认前：S14 九点时段实时完整率（应报4，已审核3） ==")
    live = completeness("S14", PERIOD_09)
    check("应报数(分母=本时段应报计划)", live["planned"], 4)
    check("实报数(去重后)", live["reported"], 3)
    check("缺报时刻", live["missing_slots"], ["2026-11-30 09:45"])
    check("完整率", live["completeness"], 75.0)

    print("== 2. 重传两遍 09:30 的观测（审核通过后仍只算一次实报） ==")
    for seq in (1, 2):
        created = api("POST", "/api/observation", {"values": {
            "观测站点": "S14", "气温": "12.9", "气压": "1018.1", "能见度": "9400",
            "风速风向": "4.8", "云底高度": "1400", "观测时间": "2026-11-30 09:30",
            "备注说明": f"重传第{seq}遍",
        }})
        obs_id = created["entry"]["id"]
        approved = api("POST", f"/api/observation/{obs_id}/actions", {"action": "审核记录"})
        check(f"第{seq}遍重传审核通过", approved["ok"], True)
    live = completeness("S14", PERIOD_09)
    check("重传后实报数仍去重", live["reported"], 3)
    check("重传去重条数", live["duplicate_reports"], 2)
    check("重传不能掩盖漏报，缺报仍在", live["missing_slots"], ["2026-11-30 09:45"])

    print("== 3. 专员签认评估，09:45 迟到审核与签认同时提交 ==")
    quality_id = api("GET", f"/api/quality?{urlencode({'站点代码': 'S14'})}")["items"][0]["id"]
    # 计分回执以签认处理时刻已审核的观测为准；同时提交的迟到审核计入补审。
    signed = api("POST", f"/api/quality/{quality_id}/actions", {"action": "签认评估"})
    check("签认成功", signed["ok"], True)
    print(f"  签认回执：{signed['message']}")
    late_obs = api("GET", f"/api/observation?{urlencode({'观测时间': '2026-11-30 09:45'})}")["items"][0]
    late = api("POST", f"/api/observation/{late_obs['id']}/actions", {"action": "审核记录"})
    check("09:45 迟到审核(补审)成功", late["ok"], True)

    receipts = api("GET", f"/api/score_receipt?{urlencode({'站点代码': 'S14'})}")["items"]
    check("已生成一张计分回执", len(receipts), 1)
    r1 = receipts[0]
    check("回执分母=本时段应报计划", r1["应报数"], "4")
    check("回执实报(交付时)", r1["实报数"], "3")
    check("回执完整率", r1["数据完整率"], "75.0")
    check("回执缺报时刻", r1["缺报时刻"], "2026-11-30 09:45")
    check("回执记录重传去重", r1["重传去重"], "2")
    check("回执已交付气象中心", (r1["交付对象"], r1["status"]), ("气象中心", "已交付"))
    again = api("POST", f"/api/quality/{quality_id}/actions", {"action": "签认评估"})
    check("已签认记录不能重复签认", again["ok"], False)

    print("== 4. 两处核查：实报数与补评资格 ==")
    print("  -- 处一：完整率计分回执核对（值班员） --")
    recheck = api("GET", f"/api/cross/quality/receipts/{r1['id']}/recheck")["data"]
    check("回执交付实报数", recheck["receipt"]["实报数"], "3")
    check("回执交付分母", recheck["receipt"]["应报数"], "4")
    check("回执观测快照可还原(3条)", len(recheck["receipt"]["观测快照"]), 3)
    check("当前实报数(迟审后)", recheck["live"]["reported"], 4)
    check("迟审补齐时刻", recheck["迟审补齐"], ["2026-11-30 09:45"])
    check("补评资格", recheck["补评资格"], "具备")
    print(f"  资格说明：{recheck['资格说明']}")
    print("  -- 处二：补评申请登记与受理（凭回执判断） --")
    created = api("POST", "/api/reassess_request", {"values": {
        "关联回执": r1["回执编号"], "申请人": "补审值班员",
    }})
    check("补评申请登记成功", created["ok"], True)
    req = created["entry"]
    check("申请自动回到原站点", req["站点代码"], "S14")
    check("申请自动回到原评估时段", req["考核时段"], PERIOD_09)
    print(f"  申请依据：{req['申请原因']}")
    check("申请依据含交付实报与当前实报", ("交付实报3/4" in req["申请原因"], "当前实报4/4" in req["申请原因"]), (True, True))
    req_id = req["id"]
    check("提交申请", api("POST", f"/api/reassess_request/{req_id}/actions", {"action": "提交申请"})["ok"], True)
    accepted = api("POST", f"/api/reassess_request/{req_id}/actions", {"action": "受理申请"})
    check("受理申请(系统复核资格)", accepted["ok"], True)

    print("== 5. 办理补评：回到原评估时段按原应报计划重评 ==")
    settled = api("POST", f"/api/reassess_request/{req_id}/actions", {"action": "办理补评"})
    check("补评办结", settled["ok"], True)
    print(f"  办结回执：{settled['message']}")
    receipts = api("GET", f"/api/score_receipt?{urlencode({'站点代码': 'S14'})}")["items"]
    check("补评后共两张回执", len(receipts), 2)
    r1_after = next(r for r in receipts if r["回执编号"] == r1["回执编号"])
    r2 = next(r for r in receipts if r["回执编号"] != r1["回执编号"])
    check("补评回执类型", r2["回执类型"], "补评回执")
    check("补评回执分母=原应报计划", r2["应报数"], "4")
    check("补评回执实报", r2["实报数"], "4")
    check("补评回执完整率", r2["数据完整率"], "100.0")
    check("补评回执关联原回执", r2["原回执"], r1["回执编号"])
    check("原回执标记已补正", r1_after["status"], "已补正")
    check("原回执交付实报仍可还原", r1_after["实报数"], "3")
    check("原回执交付分母仍可还原", r1_after["应报数"], "4")
    recheck2 = api("GET", f"/api/cross/quality/receipts/{r1['id']}/recheck")["data"]
    check("补评后原回执快照仍是3条", len(recheck2["receipt"]["观测快照"]), 3)
    check("补评后补评资格关闭", recheck2["补评资格"], "不具备")
    quality_row = api("GET", f"/api/quality/{quality_id}")
    check("评估记录完整率更新为补评结果", quality_row["数据完整率"], "100.0")

    print("== 6. 再送十点的观测：按原考核标准分开计分 ==")
    created = api("POST", "/api/observation", {"values": {
        "观测站点": "S14", "气温": "13.5", "气压": "1017.5", "能见度": "9600",
        "风速风向": "5.2", "云底高度": "1300", "观测时间": "2026-11-30 10:00",
        "备注说明": "S14十点时段第1次实报",
    }})
    api("POST", f"/api/observation/{created['entry']['id']}/actions", {"action": "审核记录"})
    live09 = completeness("S14", PERIOD_09)
    check("十点观测不混入九点时段实报", live09["reported"], 4)
    check("九点时段分母不变", live09["planned"], 4)
    live10 = completeness("S14", PERIOD_10)
    check("十点时段分母=十点应报计划", live10["planned"], 4)
    check("十点时段实报单独计", live10["reported"], 1)
    check("十点时段完整率", live10["completeness"], 25.0)
    other = completeness("ZBAA", PERIOD_09)
    check("其他站点(ZBAA)分母各自独立", other["planned"], 2)
    check("其他站点(ZBAA)实报不受S14影响", other["reported"], 0)
    r1_final = api("GET", f"/api/score_receipt/{r1['id']}")
    check("已交付回执不受新观测影响(实报)", r1_final["实报数"], "3")
    r2_final = api("GET", f"/api/score_receipt/{r2['id']}")
    check("补评回执不受新观测影响(实报)", r2_final["实报数"], "4")

    print()
    if FAILURES:
        print(f"共 {len(FAILURES)} 项未通过：")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print("全部验收项通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
