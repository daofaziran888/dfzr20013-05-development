#!/usr/bin/env python3
"""撤场交接场景试演与不变量校验（仅用标准库，对运行中的后端发 HTTP 请求）。

试演剧本（与任务描述一致）：
  1. 重置到标准场景：第 1 车 CC-20261202-01 已装 12 箱灯架（DJ-01~DJ-12）；
     第 2 车 CC-20261202-02 已发布，待装 HJ-01~HJ-03、DD-01 共 4 箱。
  2. 司机断网补传同一装车上报 -> 幂等，不改变数量。
  3. 搭建负责人周磊更正清单：DJ-07 是下一场 DECO-YQ-20261203-B 预留，卸车留场。
  4. 布置工程受理第 1 车交接并逐箱校验 -> 11 箱可放行，DJ-07 不在本车。
  5. 预留箱挂到临时车单受理/出门 -> 被拦截。
  6. 第 1 车放行 11 箱；重复出门 / 跨车单重复挂单 -> 拒绝或幂等跳过。
  7. 租方林签收实际交还 11 箱 -> 仓库按 11 个箱号销账；重复签收/断网补传不多扣。
  8. 办理剩余 4 箱（第 2 车）的装车、受理、出门、签收 -> 累计归还 15 箱。
  9. DJ-07 始终预留留场、未销账；已归还箱号保留 DECO-YQ-20261202 布置清单快照。

用法：
  python3 scripts/verify_withdrawal.py [--base-url http://127.0.0.1:8000] [--keep-state]
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

LIGHT = [f"DJ-{i:02d}" for i in range(1, 13)]
TRUCK1 = "CC-20261202-01"
TRUCK2 = "CC-20261202-02"
RESERVED = "DJ-07"
TRUCK1_RETURNED = [b for b in LIGHT if b != RESERVED]
REMAIN = ["HJ-01", "HJ-02", "HJ-03", "DD-01"]
DECO_CODE = "DECO-YQ-20261202"
NEXT_DECO = "DECO-YQ-20261203-B"


class CheckFailure(AssertionError):
    pass


class Client:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")
        self.calls = 0

    def call(self, method: str, path: str, body: dict | None = None, *, expect_ok: bool = True):
        url = f"{self.base}{path}"
        data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {"detail": raw}
            status = exc.code
        if expect_ok and status >= 400:
            raise CheckFailure(f"{method} {path} HTTP {status}: {payload}")
        return status, payload

    def get(self, path: str) -> dict:
        _, payload = self.call("GET", path)
        return payload

    def post(self, path: str, body: dict | None = None) -> dict:
        _, payload = self.call("POST", path, body or {})
        return payload


def check(condition: bool, label: str, detail: str = "") -> None:
    mark = "PASS" if condition else "FAIL"
    print(f"  [{mark}] {label}" + (f" —— {detail}" if detail and not condition else ""))
    if not condition:
        raise CheckFailure(f"断言失败：{label} {detail}")


def vehicle(board: dict, code: str) -> dict:
    return next(v for v in board["vehicles"] if v["code"] == code)


def box(board: dict, box_no: str) -> dict:
    return next(b for b in board["boxes"] if b["box_no"] == box_no)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--keep-state", action="store_true", help="结束后不重置回演示起点")
    args = parser.parse_args()
    c = Client(args.base_url)

    print(f"== 撤场交接场景试演（后端 {args.base_url}）==")
    health = c.get("/api/health")
    check(health.get("ok") is True, "健康检查通过", str(health))

    # 0. 确定性重置
    board = c.post("/api/withdrawal/reset-demo")
    check(board["ok"] is True, "重置为标准演示场景")
    v1 = vehicle(board, TRUCK1)
    v2 = vehicle(board, TRUCK2)
    check(v1["counts"]["loaded"] == 12 and v1["counts"]["pending"] == 0,
          "起点：第1车 12 箱灯架均已装上", str(v1["counts"]))
    check(v2["counts"]["pending"] == 4, "起点：第2车 4 箱处于待装", str(v2["counts"]))
    s = board["summary"]
    check(s["loaded_accept_qty"] == 12 and s["not_loaded_accept_qty"] == 4
          and s["returned_accept_qty"] == 0,
          "三档验收数量起点：未装4 / 已装12 / 实际交还0", json.dumps(s, ensure_ascii=False))
    check([v["seq"] for v in board["vehicles"]] == [1, 2], "车单看板按车次先后排列")

    # 1. 司机断网补传同一装车上报（相同 submit_id）
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK1}/load", {
        "submit_id": "driver-offline-load-cc01-001", "actor": "王师傅", "box_nos": LIGHT})
    check(r["ok"] and len(r.get("already_loaded", [])) == 12, "首次装车补传被幂等识别为已装", r.get("message", ""))
    r2 = c.post(f"/api/withdrawal/vehicles/{TRUCK1}/load", {
        "submit_id": "driver-offline-load-cc01-001", "actor": "王师傅", "box_nos": LIGHT})
    check(r2.get("replayed") is True, "相同 submit_id 第二次补传返回原回执", r2.get("message", ""))
    board = c.get("/api/withdrawal/board")
    check(vehicle(board, TRUCK1)["counts"]["loaded"] == 12, "幂等补传后本车仍为 12 箱已装")

    # 2. 搭建负责人更正清单：DJ-07 下一场预留，卸车留场
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK1}/correct", {
        "submit_id": "correct-cc01-zhoulei-1", "actor": "周磊",
        "changes": [{"box_no": RESERVED, "action": "reserve_hold",
                     "reserve_for": f"{NEXT_DECO} 湖畔花园「晨雾」婚礼布置",
                     "reason": "复点发现该箱为下一场布置预留，不能随本批归还"}]})
    check(r["ok"], "搭建负责人更正清单成功", r.get("message", ""))
    check(r.get("moved_out") == [RESERVED], "DJ-07 从第1车卸出", str(r.get("moved_out")))
    board = c.get("/api/withdrawal/board")
    v1 = vehicle(board, TRUCK1)
    b7 = box(board, RESERVED)
    check(v1["counts"]["total"] == 11 and v1["counts"]["loaded"] == 11,
          "更正后第1车剩 11 箱且全部已装", str(v1["counts"]))
    check(b7["state"] == "on_site" and bool(b7.get("reserve")),
          "DJ-07 回到现场并带预留标记", json.dumps(b7.get("reserve"), ensure_ascii=False))
    check(NEXT_DECO in (b7.get("reserve") or {}).get("for_deco", ""),
          "预留标记保留下一场布置编号", str(b7.get("reserve")))
    s = board["summary"]
    check(s["reserved_accept_qty"] == 1 and s["loaded_accept_qty"] == 11
          and s["not_loaded_accept_qty"] == 5,
          "更正后验收数量：预留1 / 已装11 / 未装5（第2车4+预留1）", json.dumps(s, ensure_ascii=False))
    r_dup_correct = c.post(f"/api/withdrawal/vehicles/{TRUCK1}/correct", {
        "submit_id": "correct-cc01-zhoulei-1", "actor": "周磊",
        "changes": [{"box_no": RESERVED, "action": "reserve_hold", "reserve_for": NEXT_DECO}]})
    check(r_dup_correct.get("replayed") is True, "更正请求重复补传幂等")

    # 3. 重复挂单拦截：已在车上的 DJ-01 不能再凭第二份车单挂单
    r = c.post("/api/withdrawal/vehicles", {"code": "CC-DUP-LIST-1", "driver": "测试司机",
                                            "box_nos": ["DJ-01"]})
    check(r["ok"] is False and "重复挂单" in r.get("message", ""),
          "同一箱不能凭第二份车单重复挂单", r.get("message", ""))

    # 4. 布置工程受理第1车交接并逐箱校验
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK1}/accept", {"acceptor": "周磊"})
    check(r["ok"], "布置工程受理第1车交接", r.get("message", ""))
    check(sorted(r["releaseable_box_nos"]) == sorted(TRUCK1_RETURNED),
          "受理校验放行 11 箱（剔除预留 DJ-07）", str(r["releaseable_box_nos"]))
    check(r["blocked_box_nos"] == [], "第1车清单内无被扣留箱（DJ-07 已更正移出）", str(r["blocked_box_nos"]))
    hd = r["handover"]
    check(all(d["releaseable"] for d in hd["decisions"]), "11 条箱号校验结论全部可放行")
    check(all(d.get("deco_confirmed") is True for d in hd["decisions"]),
          "箱号关联的 DECO-YQ-20261202 布置清单已确认搭建验收",
          json.dumps([(d["box_no"], d.get("deco_confirmed")) for d in hd["decisions"]], ensure_ascii=False))
    board = c.get("/api/withdrawal/board")
    check(vehicle(board, TRUCK1)["status"] == "交接已受理", "车单状态推进到交接已受理")

    # 5. 预留箱即使被挂上临时车单，受理与出门也必须被拦截
    r = c.post("/api/withdrawal/vehicles", {"code": "CC-TEST-RESERVE", "driver": "临时司机",
                                            "plate": "测A·0000", "box_nos": [RESERVED]})
    check(r["ok"], "预留箱可被规划到新车单（受理环节再拦截）", r.get("message", ""))
    r = c.post("/api/withdrawal/vehicles/CC-TEST-RESERVE/accept", {"acceptor": "周磊"})
    check(r["ok"] and r["blocked_box_nos"] == [RESERVED] and not r["releaseable_box_nos"],
          "预留箱受理校验判定不可放行", r.get("message", ""))
    check(any("预留" in reason for d in r["handover"]["decisions"] for reason in d["reasons"]),
          "拦截原因写明下一场预留")
    r = c.post("/api/withdrawal/vehicles/CC-TEST-RESERVE/depart", {"box_nos": [RESERVED]})
    check(r["ok"] is False and "预留" in r.get("message", ""),
          "强行放行预留箱 DJ-07 被门岗校验拒绝，不随离场批次被扣掉", r.get("message", ""))
    r = c.post("/api/withdrawal/vehicles/CC-TEST-RESERVE/depart", {})
    check(r["ok"] is False, "空放行清单的车单不能办理出门", r.get("message", ""))

    # 6. 第1车放行出门：这趟车能先走的是 11 箱
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK1}/depart", {
        "submit_id": "gate-exit-cc01-1", "actor": "门岗老吴"})
    check(r["ok"], "第1车放行成功", r.get("message", ""))
    check(sorted(r["departed"]) == sorted(TRUCK1_RETURNED), "实际出门 11 箱", str(r["departed"]))
    board = c.get("/api/withdrawal/board")
    v1 = vehicle(board, TRUCK1)
    check(v1["status"] == "已离场" and v1["counts"]["departed"] == 11,
          "第1车状态=已离场，车上 11 箱进入已出门在途", str(v1["counts"]))
    s = board["summary"]
    check(s["departed_accept_qty"] == 11 and s["returned_accept_qty"] == 0,
          "出门但未签收：在途11、实际归还仍为0（装车/出门都不算归还）", json.dumps(s, ensure_ascii=False))

    # 6b. 重复出门：相同 submit_id 幂等；无键重复请求幂等跳过；跨车单挂已出门箱被拒
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK1}/depart", {
        "submit_id": "gate-exit-cc01-1", "actor": "门岗老吴"})
    check(r.get("replayed") is True, "出门请求相同提交补传返回原回执")
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK1}/depart", {"actor": "门岗老吴"})
    check(r["ok"] and len(r.get("skipped", [])) == 11 and r["departed"] == [],
          "无键重复出门逐箱幂等跳过，不重复登记", str(r.get("skipped"))[:120])
    r = c.post("/api/withdrawal/vehicles", {"code": "CC-DUP-LIST-2", "box_nos": ["DJ-02"]})
    check(r["ok"] is False and "CC-20261202-01" in r.get("message", ""),
          "已出门箱不能凭第二份车单重复办理", r.get("message", ""))
    audit = c.get("/api/withdrawal/audit")
    exit_events = [e for e in audit["events"] if e["type"] == "gate_depart" and e["vehicle_code"] == TRUCK1]
    check(len(exit_events) == 1 and len(exit_events[0]["box_nos"]) == 11,
          "第1车出门审计事件只有一条、覆盖11箱", f"{len(exit_events)} 条")

    # 7. 租方签收实际交还数 11 -> 仓库按箱号销账
    sign_body = {"signer": "林签收", "actual_count": 11,
                 "actual_box_nos": TRUCK1_RETURNED, "submit_id": "rent-sign-cc01-1"}
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK1}/sign", sign_body)
    check(r["ok"], "租方签收第1车", r.get("message", ""))
    check(r["actual_returned_count"] == 11 and len(r["written_off_box_nos"]) == 11,
          "签收后实际归还量=11，销账箱号=11", str((r["actual_returned_count"], len(r["written_off_box_nos"]))))
    check(r["inventory"]["returned_accept_qty"] == 11
          and r["inventory"]["written_off_accept_qty"] == 11
          and r["inventory"]["stock_on_hand_accept_qty"] == 5,
          "库存：已归还销账11，未销账在手5（预留1+第2车4）", json.dumps(r["inventory"], ensure_ascii=False))
    board = c.get("/api/withdrawal/board")
    check(vehicle(board, TRUCK1)["status"] == "已签收"
          and vehicle(board, TRUCK1)["counts"]["signed"] == 11,
          "第1车看板 11 箱显示租方已签收")
    for no in TRUCK1_RETURNED:
        b = box(board, no)
        if b["deco_code"] != DECO_CODE:
            raise CheckFailure(f"{no} 丢失所属布置清单快照：{b['deco_code']}")
        if not (b["state"] == "returned" and b["written_off"] and b["writeoff_code"]):
            raise CheckFailure(f"{no} 未按箱号销账：{b['state']}")
    check(True, "11 个已归还箱号均为 returned+已销账，并保留布置清单 " + DECO_CODE)
    b7 = box(board, RESERVED)
    check(b7["state"] == "on_site" and not b7["written_off"] and bool(b7.get("reserve")),
          "预留箱 DJ-07 仍在现场、未销账、未被第1车批次扣掉")

    # 7b. 同一签收重复补传（相同 submit_id）-> 原回执，销账记录仍为 11
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK1}/sign", sign_body)
    check(r.get("replayed") is True, "签收相同提交断网补传返回原回执")
    audit = c.get("/api/withdrawal/audit")
    check(len(audit["writeoffs"]) == 11, "销账台账仍为 11 条，未多扣库存", f"{len(audit['writeoffs'])} 条")

    # 7c. /sync 断网补传：先补传一个全新 event_id 的同一批签收（箱状态兜底），再整批重发
    sync_sign = {"event_id": "offline-sign-cc01-9001", "type": "sign", "vehicle_code": TRUCK1,
                 "signer": "林签收", "actual_count": 11, "actual_box_nos": TRUCK1_RETURNED}
    r = c.post("/api/withdrawal/sync", {"events": [sync_sign]})
    check(r["ok"] and r["results"][0]["ok"], "sync 接收断网补传签收事件", r.get("message", ""))
    check(len(r["results"][0]["result"].get("written_off_box_nos", [])) == 0,
          "箱号状态兜底：重复签收零新增销账")
    r = c.post("/api/withdrawal/sync", {"events": [sync_sign]})
    check(r["results"][0].get("replayed") is True, "同一 sync event_id 重发按幂等返回")
    audit = c.get("/api/withdrawal/audit")
    check(len(audit["writeoffs"]) == 11, "经过所有重复补传后销账仍为 11 条")

    # 8. 剩余箱件：第2车完整交接
    board = c.get("/api/withdrawal/board")
    v2 = vehicle(board, TRUCK2)
    check(v2["counts"]["pending"] == 4, "第2车 4 箱仍待装", str(v2["counts"]))
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK2}/load", {
        "submit_id": "load-cc02-zhang-1", "actor": "赵师傅", "box_nos": REMAIN})
    check(r["ok"] and len(r["loaded"]) == 4, "第2车 4 箱完成装车", r.get("message", ""))
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK2}/load", {
        "submit_id": "load-cc02-zhang-1", "actor": "赵师傅", "box_nos": REMAIN})
    check(r.get("replayed") is True, "第2车装车相同提交补传幂等")
    # 司机断网期间用 sync 补传一次装车事件（箱已在上面装车），应识别为重复确认且不改变数量
    r = c.post("/api/withdrawal/sync", {"events": [
        {"event_id": "offline-load-cc02-999", "type": "load", "vehicle_code": TRUCK2,
         "actor": "赵师傅", "box_nos": REMAIN}]})
    check(r["ok"] and r["results"][0]["ok"]
          and len(r["results"][0]["result"].get("already_loaded", [])) == 4,
          "sync 补传已装车事件按箱状态幂等确认", r.get("message", ""))
    r = c.post("/api/withdrawal/sync", {"events": [
        {"event_id": "offline-load-cc02-999", "type": "load", "vehicle_code": TRUCK2,
         "actor": "赵师傅", "box_nos": REMAIN}]})
    check(r["results"][0].get("replayed") is True, "同一 sync 装车事件重发返回原回执")
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK2}/accept", {"acceptor": "周磊"})
    check(r["ok"] and sorted(r["releaseable_box_nos"]) == sorted(REMAIN),
          "第2车受理校验 4 箱全部可放行", r.get("message", ""))
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK2}/depart", {"submit_id": "exit-cc02-1"})
    check(r["ok"] and sorted(r["departed"]) == sorted(REMAIN), "第2车放行 4 箱", r.get("message", ""))
    r = c.post(f"/api/withdrawal/vehicles/{TRUCK2}/sign", {
        "signer": "林签收", "submit_id": "sign-cc02-1"})
    check(r["ok"] and r["actual_returned_count"] == 4 and len(r["written_off_box_nos"]) == 4,
          "第2车租方签收 4 箱并销账", r.get("message", ""))

    # 9. 终态核对
    board = c.get("/api/withdrawal/board")
    s = board["summary"]
    check(s["returned_accept_qty"] == 15 and s["written_off_accept_qty"] == 15,
          "终态：实际归还/销账共 15 箱", json.dumps(s, ensure_ascii=False))
    check(s["stock_on_hand_accept_qty"] == 1 and s["reserved_accept_qty"] == 1,
          "终态：现场仅剩预留箱 DJ-07（1 验收数量），未被扣掉", json.dumps(s, ensure_ascii=False))
    check(vehicle(board, TRUCK1)["status"] == "已签收"
          and vehicle(board, TRUCK2)["status"] == "已签收", "两趟车单均闭环为已签收")
    check(box(board, RESERVED)["state"] == "on_site" and not box(board, RESERVED)["written_off"],
          "DJ-07 终态仍为现场预留")
    audit = c.get("/api/withdrawal/audit")
    check(len(audit["writeoffs"]) == 15, "销账台账共 15 条且箱号唯一",
          f"{len(audit['writeoffs'])} 条")
    writeoff_nos = [w["box_no"] for w in audit["writeoffs"]]
    check(len(set(writeoff_nos)) == 15, "15 条销账对应 15 个不同箱号（无重复销账）")
    check(all(w["deco_code"] == DECO_CODE for w in audit["writeoffs"]),
          "全部销账记录保留所属布置清单快照")
    check({w["vehicle_code"] for w in audit["writeoffs"]} == {TRUCK1, TRUCK2},
          "销账分别归属两趟实际车次", str({w["vehicle_code"] for w in audit["writeoffs"]}))

    # 10. 与善后收尾通用模块的联动数据仍在
    pw = c.get("/api/post_wedding?size=200")
    check(any(r.get("登记编号") == "POST-20261202-01" for r in pw["items"]),
          "善后收尾模块中可见本次归还事项 POST-20261202-01")
    alias = c.get("/api/post_wedding/withdrawal/board")
    check(alias.get("ok") is True, "善后收尾路径下的撤场交接别名入口可用")

    print("\n== 试演结果汇总 ==")
    print(f"  第1车 {TRUCK1}：装车12 → 更正预留1（DJ-07留场）→ 放行/签收实际归还 11 箱")
    print(f"  第2车 {TRUCK2}：剩余 4 箱（HJ-01~03、DD-01）完成交接并签收销账")
    print(f"  累计实际归还 {s['returned_accept_qty']} 箱；预留留场 {s['reserved_accept_qty']} 箱（{RESERVED}）")
    print(f"  HTTP 调用 {c.calls} 次，全部关键不变量校验通过。")

    if not args.keep_state:
        c.post("/api/withdrawal/reset-demo")
        print("  已重置回演示起点（第1车12箱已装、第2车4箱待装），可在界面中重新走查。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CheckFailure as exc:
        print(f"\n!! 场景校验未通过：{exc}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"\n!! 无法连接后端（请先启动 backend，默认 http://127.0.0.1:8000）：{exc}", file=sys.stderr)
        sys.exit(2)
