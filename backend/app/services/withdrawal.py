"""撤场交接领域服务：归还装车单（撤场车单）按实际箱号驱动的批次交接。

核心不变量（对应善后收尾撤场场景）：
1. 车单按车次 seq 排列，每箱在车单上只有 待装 / 已装上 / 已出门 / 租方已签收 四个阶段；
2. 未装、已装、实际交还分别按搭建验收数量（accept_qty）保留，装车不等于归还；
3. 同一箱号在任意时刻只能挂在一个有效出门批次上，重复挂单 / 重复出门一律拒绝；
4. 所有司机上报动作支持 submit_id / event_id 幂等，断网补传同一交接只返回原回执，
   签收销账另有箱号状态兜底，绝不会多扣库存；
5. 只有租方签收实际交还箱号后才写销账记录，已归还箱号保留所属布置清单快照；
6. 下一场预留箱带 reserve 标记，受理校验不放行、离场批次不扣减。

公开方法各自开启一个 store.edit("withdrawal") 事务；sync 在单个事务内复用 *_impl。
路由层不做业务判断。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.withdrawal_demo import (
    DECO_CODE,
    DECO_NAME,
    RENT_PARTY,
    WITHDRAW_OWNER,
    build_demo_state,
)
from app.store import store

MODULE = "withdrawal"
DECO_OWNER_FALLBACK = "周磊"

# 箱件阶段（车单看板三档 + 出门在途）
STAGE_PENDING = "pending"      # 待装（未装）
STAGE_LOADED = "loaded"       # 已经装上
STAGE_DEPARTED = "departed"   # 已放行出门（在途，租方未签收）
STAGE_SIGNED = "signed"       # 租方已签收（已销账）

STAGE_LABELS = {
    STAGE_PENDING: "待装",
    STAGE_LOADED: "已装上",
    STAGE_DEPARTED: "已出门",
    STAGE_SIGNED: "租方已签收",
}

BOX_STATE_LABELS = {
    "on_site": "现场待装",
    "loaded": "已装上",
    "departed": "已出门",
    "returned": "已归还销账",
}

VEHICLE_ISSUED = "已发出"
VEHICLE_LOADING = "装车中"
VEHICLE_LOADED = "装车完成"
VEHICLE_ACCEPTED = "交接已受理"
VEHICLE_DEPARTED = "已离场"
VEHICLE_PART_DEPARTED = "部分离场"
VEHICLE_SIGNED = "已签收"
VEHICLE_PART_SIGNED = "部分签收"

DEPARTED_STATUSES = {VEHICLE_DEPARTED, VEHICLE_PART_DEPARTED}
SIGNED_STATUSES = {VEHICLE_SIGNED, VEHICLE_PART_SIGNED}
TERMINAL_VEHICLE_STATUSES = DEPARTED_STATUSES | SIGNED_STATUSES


class WithdrawalNotFound(LookupError):
    """请求的车单 / 交接单不存在。"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _qty(row: dict[str, Any]) -> int:
    try:
        return int(row.get("accept_qty") or row.get("list_qty") or 1)
    except (TypeError, ValueError):
        return 1


class WithdrawalService:
    MODULE = MODULE

    # ================================================================ 读取
    def board(self) -> dict[str, Any]:
        records = store.rows(MODULE)
        return self._board_payload(records)

    def audit(self) -> dict[str, Any]:
        records = store.rows(MODULE)
        meta = self._meta(records)
        events = sorted(
            (r for r in records if r.get("kind") == "event"),
            key=lambda r: (str(r.get("at")), int(r.get("id", 0))),
            reverse=True,
        )
        return {
            "ok": True,
            "events": [self._event_dto(e) for e in events],
            "writeoffs": list(meta.get("writeoffs", [])),
            "sync_events": list(meta.get("sync_events", [])),
            "submissions": len(meta.get("submissions", [])),
        }

    def get_vehicle(self, code: str) -> dict[str, Any]:
        records = store.rows(MODULE)
        vehicle = self._find_vehicle(records, code)
        if vehicle is None:
            raise WithdrawalNotFound(f"撤场车单 {code} 不存在")
        return {"ok": True, "vehicle": self._vehicle_dto(vehicle, records)}

    # ====================================================== 写：箱号台账登记
    def register_boxes(self, payload: dict[str, Any]) -> dict[str, Any]:
        with store.edit(MODULE):
            records = store.rows(MODULE)
            return self._register_boxes_impl(records, payload)

    def _register_boxes_impl(self, records: list[dict[str, Any]], payload: dict[str, Any]) -> dict[str, Any]:
        raw_boxes = payload.get("boxes")
        if isinstance(raw_boxes, dict):
            raw_boxes = [raw_boxes]
        if not isinstance(raw_boxes, list) or not raw_boxes:
            raw_boxes = [payload] if payload.get("box_no") else []
        if not raw_boxes:
            return {"ok": False, "message": "缺少箱号台账内容：boxes 列表或 box_no 必填"}

        meta = self._meta(records)
        created: list[dict[str, Any]] = []
        for raw in raw_boxes:
            if not isinstance(raw, dict):
                return {"ok": False, "message": "箱号台账条目必须是对象"}
            box_no = str(raw.get("box_no") or "").strip()
            if not box_no:
                return {"ok": False, "message": "存在缺少实际箱号的箱件，无法登记"}
            if self._find_box(records, box_no) is not None:
                return {"ok": False, "message": f"箱号 {box_no} 已在箱号台账中，不能重复登记"}
            box = {
                "kind": "box",
                "id": self._next_id(records),
                "box_no": box_no,
                "material": str(raw.get("material") or "租赁物料"),
                "spec": str(raw.get("spec") or ""),
                "deco_code": str(raw.get("deco_code") or meta.get("deco_code") or DECO_CODE),
                "deco_name": str(raw.get("deco_name") or meta.get("deco_name") or DECO_NAME),
                "rent_party": str(raw.get("rent_party") or meta.get("rent_party") or RENT_PARTY),
                "list_qty": int(raw.get("list_qty") or 1),
                "accept_qty": int(raw.get("accept_qty") or raw.get("list_qty") or 1),
                "accept_pieces": int(raw.get("accept_pieces") or 0),
                "accept_result": str(raw.get("accept_result") or "合格"),
                "state": "on_site",
                "vehicle_code": None,
                "reserve": None,
                "registered_at": _now(),
                "updated_at": _now(),
                "departed_at": None,
                "returned_at": None,
                "written_off": False,
                "writeoff_code": None,
            }
            records.append(box)
            created.append(self._box_dto(box))
        self._add_event(
            records, event_id=f"register-{self._next_id(records)}", at=_now(),
            type_="box_registered", vehicle_code=None,
            actor=str(payload.get("actor") or meta.get("deco_owner") or DECO_OWNER_FALLBACK),
            detail=f"布置工程登记箱号台账 {len(created)} 箱：{'、'.join(b['box_no'] for b in created)}",
            box_nos=[b["box_no"] for b in created],
        )
        return {"ok": True, "message": f"已登记 {len(created)} 个实际箱号", "boxes": created}

    # ====================================================== 写：发布归还装车单
    def create_vehicle(self, payload: dict[str, Any]) -> dict[str, Any]:
        with store.edit(MODULE):
            records = store.rows(MODULE)
            return self._create_vehicle_impl(records, payload)

    def _create_vehicle_impl(self, records: list[dict[str, Any]], payload: dict[str, Any]) -> dict[str, Any]:
        submit_id = str(payload.get("submit_id") or "").strip()
        if submit_id:
            cached = self._replay(records, f"create-vehicle:{submit_id}")
            if cached is not None:
                return cached

        box_inputs = self._normalize_items(payload)
        if not box_inputs:
            return {"ok": False, "message": "归还装车单至少需要关联一个实际箱号（box_nos 或 items）"}

        code = str(payload.get("code") or "").strip()
        meta = self._meta(records)
        if not code:
            seq = max((int(v.get("seq", 0)) for v in self._vehicles(records)), default=0) + 1
            code = f"CC-{datetime.now().strftime('%Y%m%d')}-{seq:02d}"
        if self._find_vehicle(records, code) is not None:
            return {"ok": False, "message": f"车单编号 {code} 已存在"}

        items: list[dict[str, Any]] = []
        for entry in box_inputs:
            box_no = entry["box_no"]
            box = self._find_box(records, box_no)
            if box is None:
                return {"ok": False, "message": f"箱号 {box_no} 不在布置箱号台账中，不能关联归还装车单"}
            owner = self._item_on_any_vehicle(records, box_no)
            if owner is not None and box.get("state") in ("loaded", "departed", "returned"):
                return {
                    "ok": False,
                    "message": f"箱号 {box_no} 已在车单 {owner} 上处于「{BOX_STATE_LABELS.get(box.get('state'), box.get('state'))}」，"
                               "不能凭同一份或另一份车单重复挂单",
                }
            qty = int(entry.get("qty") or 1)
            items.append({"box_no": box_no, "qty": qty, "stage": STAGE_PENDING,
                          "accepted_qty": _qty(box)})
            box["vehicle_code"] = code
            box["updated_at"] = _now()

        seq = int(payload.get("seq") or max((int(v.get("seq", 0)) for v in self._vehicles(records)), default=0) + 1)
        vehicle = {
            "kind": "vehicle",
            "id": self._next_id(records),
            "code": code,
            "seq": seq,
            "return_ref": str(payload.get("return_ref") or meta.get("return_ref") or ""),
            "deco_code": str(payload.get("deco_code") or meta.get("deco_code") or DECO_CODE),
            "driver": str(payload.get("driver") or "").strip() or "待派司机",
            "plate": str(payload.get("plate") or "").strip(),
            "vehicle_type": str(payload.get("vehicle_type") or "").strip(),
            "issued_by": str(payload.get("issued_by") or payload.get("actor") or meta.get("withdraw_owner") or WITHDRAW_OWNER),
            "issued_at": _now(),
            "status": VEHICLE_ISSUED,
            "remark": str(payload.get("remark") or f"第 {seq} 车归还装车单（{len(items)} 箱）"),
            "items": items,
            "corrections": [],
            "handovers": [],
            "handover_code": None,
            "departed_at": None,
            "signoff_code": None,
            "created_at": _now(),
            "updated_at": _now(),
        }
        records.append(vehicle)
        self._add_event(
            records, event_id=f"issue-{code}-{vehicle['id']}", at=_now(), type_="vehicle_issued",
            vehicle_code=code, actor=vehicle["issued_by"],
            detail=f"撤场负责人发出归还装车单 {code}（第 {seq} 车，{len(items)} 箱）",
            box_nos=[i["box_no"] for i in items],
        )
        receipt = {
            "ok": True,
            "message": f"归还装车单 {code} 已发布（第 {seq} 车，关联 {len(items)} 个实际箱号，等待装车）",
            "vehicle": self._vehicle_dto(vehicle, records),
        }
        if submit_id:
            self._store_receipt(records, f"create-vehicle:{submit_id}", receipt)
        return receipt

    # ====================================================== 写：司机装车上报
    def load_vehicle(self, code: str, payload: dict[str, Any]) -> dict[str, Any]:
        with store.edit(MODULE):
            records = store.rows(MODULE)
            return self._load_impl(records, code, payload)

    def _load_impl(self, records: list[dict[str, Any]], code: str, payload: dict[str, Any]) -> dict[str, Any]:
        submit_id = str(payload.get("submit_id") or payload.get("event_id") or "").strip()
        scope = f"load:{code}:{submit_id}" if submit_id else None
        if scope:
            cached = self._replay(records, scope)
            if cached is not None:
                return cached
        vehicle = self._find_vehicle(records, code)
        if vehicle is None:
            raise WithdrawalNotFound(f"撤场车单 {code} 不存在")
        if vehicle["status"] in TERMINAL_VEHICLE_STATUSES:
            return {"ok": False, "message": f"车单 {code} 已是「{vehicle['status']}」，不能再上报装车"}

        requested = self._resolve_box_nos(payload, vehicle, default_pending=True)
        if isinstance(requested, dict):
            return requested
        loaded: list[str] = []
        already: list[str] = []
        for box_no in requested:
            item = self._find_item(vehicle, box_no)
            box = self._find_box(records, box_no)
            if item is None or box is None:
                return {"ok": False, "message": f"箱号 {box_no} 不属于车单 {code}，不能在本车上装车"}
            if box.get("state") in ("departed", "returned"):
                return {"ok": False, "message": f"箱号 {box_no} 已出门/归还，不能重复装车"}
            if item["stage"] == STAGE_LOADED and box.get("state") == "loaded":
                already.append(box_no)
                continue
            item["stage"] = STAGE_LOADED
            box["state"] = "loaded"
            box["vehicle_code"] = code
            box["updated_at"] = _now()
            loaded.append(box_no)

        pending_left = [i for i in vehicle["items"] if i["stage"] == STAGE_PENDING]
        vehicle["status"] = VEHICLE_LOADED if not pending_left else VEHICLE_LOADING
        vehicle["updated_at"] = _now()
        actor = str(payload.get("actor") or vehicle.get("driver") or "司机")
        self._add_event(
            records, event_id=f"load-{code}-{submit_id or self._next_id(records)}", at=_now(),
            type_="driver_load", vehicle_code=code, actor=actor,
            detail=(f"司机装车上报：新装上 {len(loaded)} 箱" + (f"；重复确认 {len(already)} 箱" if already else "")),
            box_nos=loaded or already,
        )
        receipt = {
            "ok": True,
            "message": (f"车单 {code} 装车已登记：本次装上 {len(loaded)} 箱"
                        + (f"，{len(already)} 箱为此前已装" if already else "")
                        + f"；本车已装 {sum(1 for i in vehicle['items'] if i['stage'] == STAGE_LOADED)} 箱，"
                          f"待装 {len(pending_left)} 箱（只装车不计归还）"),
            "loaded": loaded,
            "already_loaded": already,
            "vehicle": self._vehicle_dto(vehicle, records),
        }
        if scope:
            self._store_receipt(records, scope, receipt)
        return receipt

    # ============================================ 写：搭建负责人更正清单/预留
    def correct_vehicle(self, code: str, payload: dict[str, Any]) -> dict[str, Any]:
        with store.edit(MODULE):
            records = store.rows(MODULE)
            return self._correct_impl(records, code, payload)

    def _correct_impl(self, records: list[dict[str, Any]], code: str, payload: dict[str, Any]) -> dict[str, Any]:
        submit_id = str(payload.get("submit_id") or "").strip()
        scope = f"correct:{code}:{submit_id}" if submit_id else None
        if scope:
            cached = self._replay(records, scope)
            if cached is not None:
                return cached
        vehicle = self._find_vehicle(records, code)
        if vehicle is None:
            raise WithdrawalNotFound(f"撤场车单 {code} 不存在")
        if vehicle["status"] in TERMINAL_VEHICLE_STATUSES:
            return {"ok": False, "message": f"车单 {code} 已离场/签收，清单不能再更正"}

        changes = payload.get("changes")
        if not isinstance(changes, list) or not changes:
            if payload.get("box_no"):
                changes = [{
                    "box_no": payload["box_no"],
                    "action": str(payload.get("action") or "reserve_hold"),
                    "reserve_for": payload.get("reserve_for") or payload.get("next_deco"),
                    "reason": payload.get("reason") or "下一场布置预留",
                }]
            else:
                return {"ok": False, "message": "更正清单需要 changes 或 box_no + action"}

        actor = str(payload.get("actor") or self._meta(records).get("deco_owner") or DECO_OWNER_FALLBACK)
        moved_out: list[str] = []
        restored: list[str] = []
        for change in changes:
            if not isinstance(change, dict):
                return {"ok": False, "message": "更正条目必须是对象"}
            box_no = str(change.get("box_no") or "").strip()
            action = str(change.get("action") or "reserve_hold").strip()
            item = self._find_item(vehicle, box_no)
            box = self._find_box(records, box_no)
            if item is None or box is None:
                return {"ok": False, "message": f"更正失败：箱号 {box_no} 不在车单 {code} 上"}

            if action in ("reserve_hold", "unload", "remove"):
                if item["stage"] not in (STAGE_LOADED, STAGE_PENDING):
                    return {"ok": False,
                            "message": f"箱号 {box_no} 当前阶段为 {STAGE_LABELS.get(item['stage'])}，不能卸下更正"}
                vehicle["items"] = [i for i in vehicle["items"] if i["box_no"] != box_no]
                box["state"] = "on_site"
                box["vehicle_code"] = None
                box["updated_at"] = _now()
                if action == "reserve_hold":
                    reserve_for = str(change.get("reserve_for") or change.get("reserve_for_deco") or "下一场布置")
                    reason = str(change.get("reason") or "下一场布置预留，复点时从离场批次更正卸下")
                    box["reserve"] = {"for_deco": reserve_for, "reason": reason, "at": _now(), "by": actor}
                vehicle.setdefault("corrections", []).append({
                    "box_no": box_no, "action": action,
                    "reserve_for": box["reserve"]["for_deco"] if box.get("reserve") else None,
                    "reason": box["reserve"]["reason"] if box.get("reserve")
                    else str(change.get("reason") or "更正卸下"),
                    "actor": actor, "at": _now(),
                })
                moved_out.append(box_no)
            elif action == "restore":
                if not any(i["box_no"] == box_no for i in vehicle["items"]):
                    box["reserve"] = None
                    box["state"] = "on_site"
                    box["vehicle_code"] = code
                    vehicle["items"].append({"box_no": box_no, "qty": int(change.get("qty") or 1),
                                             "stage": STAGE_PENDING, "accepted_qty": _qty(box)})
                vehicle.setdefault("corrections", []).append({
                    "box_no": box_no, "action": "restore", "actor": actor, "at": _now(),
                    "reason": str(change.get("reason") or "预留解除，重新纳入本车交接"),
                })
                restored.append(box_no)
            else:
                return {"ok": False, "message": f"未知更正动作：{action}"}

        pending_left = [i for i in vehicle["items"] if i["stage"] == STAGE_PENDING]
        loaded_left = [i for i in vehicle["items"] if i["stage"] == STAGE_LOADED]
        if not vehicle["items"] or (pending_left and not loaded_left):
            vehicle["status"] = VEHICLE_ISSUED
        elif pending_left:
            vehicle["status"] = VEHICLE_LOADING
        else:
            vehicle["status"] = VEHICLE_LOADED
        vehicle["updated_at"] = _now()
        reserved = [b["box_no"] for b in self._boxes(records) if b.get("reserve")]
        self._add_event(
            records, event_id=f"correct-{code}-{submit_id or self._next_id(records)}", at=_now(),
            type_="manifest_corrected", vehicle_code=code, actor=actor,
            detail=(f"搭建负责人更正清单：卸出 {len(moved_out)} 箱（{'、'.join(moved_out) or '无'}），"
                   f"重新纳入 {len(restored)} 箱；预留箱不随离场批次扣减"),
            box_nos=moved_out + restored,
        )
        receipt = {
            "ok": True,
            "message": (f"清单已更正：{len(moved_out)} 箱从 {code} 卸回现场"
                        + (f"，{ '、'.join(moved_out) } 标记为下一场预留" if moved_out else "")
                        + f"；本车现剩 {len(vehicle['items'])} 箱（已装 {len(loaded_left)}、待装 {len(pending_left)}）。"
                          f"全场预留留场箱：{'、'.join(reserved) or '无'}"),
            "moved_out": moved_out,
            "restored": restored,
            "reserved_box_nos": reserved,
            "vehicle": self._vehicle_dto(vehicle, records),
        }
        if scope:
            self._store_receipt(records, scope, receipt)
        return receipt

    # ============================================== 写：撤场交接请求 / 受理校验
    def create_handover(self, code: str, payload: dict[str, Any]) -> dict[str, Any]:
        with store.edit(MODULE):
            records = store.rows(MODULE)
            vehicle = self._find_vehicle(records, code)
            if vehicle is None:
                raise WithdrawalNotFound(f"撤场车单 {code} 不存在")
            handover = self._build_handover(records, vehicle, payload, status="待受理")
            records.append(handover)
            vehicle.setdefault("handovers", []).append(handover["code"])
            self._add_event(
                records, event_id=f"handover-request-{handover['code']}", at=_now(),
                type_="handover_requested", vehicle_code=code, actor=handover["requester"],
                detail=f"撤场负责人就车单 {code} 发起撤场交接请求 {handover['code']}",
                box_nos=[i["box_no"] for i in vehicle["items"]],
            )
            return {"ok": True,
                    "message": f"撤场交接请求 {handover['code']} 已提交，等待布置工程受理校验",
                    "handover": handover}

    def accept_handover(self, code: str, payload: dict[str, Any]) -> dict[str, Any]:
        with store.edit(MODULE):
            records = store.rows(MODULE)
            return self._accept_impl(records, code, payload)

    def _accept_impl(self, records: list[dict[str, Any]], code: str, payload: dict[str, Any]) -> dict[str, Any]:
        submit_id = str(payload.get("submit_id") or "").strip()
        scope = f"accept:{code}:{submit_id}" if submit_id else None
        if scope:
            cached = self._replay(records, scope)
            if cached is not None:
                return cached
        vehicle = self._find_vehicle(records, code)
        if vehicle is None:
            raise WithdrawalNotFound(f"撤场车单 {code} 不存在")

        handover = self._find_handover(records, payload.get("handover_code"))
        if handover is None or handover.get("vehicle_code") != code:
            handover = self._build_handover(records, vehicle, payload, status="待受理")
            records.append(handover)
            vehicle.setdefault("handovers", []).append(handover["code"])

        acceptor = str(payload.get("acceptor") or payload.get("actor")
                       or self._meta(records).get("deco_owner") or DECO_OWNER_FALLBACK)
        decisions: list[dict[str, Any]] = []
        releaseable: list[str] = []
        blocked: list[str] = []
        for item in vehicle["items"]:
            box = self._find_box(records, item["box_no"])
            decision = self._evaluate_box(records, vehicle, item, box)
            decisions.append(decision)
            (releaseable if decision["releaseable"] else blocked).append(item["box_no"])

        handover.update({
            "status": "已受理",
            "accepted_at": _now(),
            "acceptor": acceptor,
            "decisions": decisions,
            "releaseable_box_nos": releaseable,
            "blocked_box_nos": blocked,
        })
        vehicle["handover_code"] = handover["code"]
        if vehicle["status"] not in TERMINAL_VEHICLE_STATUSES:
            vehicle["status"] = VEHICLE_ACCEPTED
        vehicle["updated_at"] = _now()
        self._add_event(
            records, event_id=f"handover-accept-{handover['code']}-{self._next_id(records)}", at=_now(),
            type_="handover_accepted", vehicle_code=code, actor=acceptor,
            detail=(f"布置工程受理 {handover['code']}：{len(releaseable)} 箱当场可放行"
                    + (f"，{len(blocked)} 箱不可放行（{'、'.join(blocked)}）" if blocked else "")),
            box_nos=releaseable + blocked,
        )
        receipt = {
            "ok": True,
            "message": (f"交接 {handover['code']} 已受理校验：{len(releaseable)} 个实际箱号凭搭建验收合格可当场放行"
                        + (f"；{len(blocked)} 箱扣留：{'、'.join(blocked)}" if blocked else "")),
            "handover": handover,
            "releaseable_box_nos": releaseable,
            "blocked_box_nos": blocked,
            "vehicle": self._vehicle_dto(vehicle, records),
        }
        if scope:
            self._store_receipt(records, scope, receipt)
        return receipt

    # ====================================================== 写：放行出门
    def depart_vehicle(self, code: str, payload: dict[str, Any]) -> dict[str, Any]:
        with store.edit(MODULE):
            records = store.rows(MODULE)
            return self._depart_impl(records, code, payload)

    def _depart_impl(self, records: list[dict[str, Any]], code: str, payload: dict[str, Any]) -> dict[str, Any]:
        submit_id = str(payload.get("submit_id") or payload.get("event_id") or "").strip()
        scope = f"depart:{code}:{submit_id}" if submit_id else None
        if scope:
            cached = self._replay(records, scope)
            if cached is not None:
                return cached
        vehicle = self._find_vehicle(records, code)
        if vehicle is None:
            raise WithdrawalNotFound(f"撤场车单 {code} 不存在")
        handover = self._latest_accepted_handover(records, code)
        if handover is None:
            return {"ok": False, "message": f"车单 {code} 尚未经布置工程受理交接校验，不能办理出门"}

        candidates = self._resolve_box_nos(payload, vehicle, default_pending=False)
        if isinstance(candidates, dict):
            return candidates
        if not candidates:
            candidates = list(handover["releaseable_box_nos"])
        if not candidates:
            return {"ok": False,
                    "message": f"车单 {code} 的交接校验没有可放行箱件（预留/未装车/验收不符等），不能办理出门"}

        departed: list[str] = []
        skipped: list[dict[str, str]] = []
        for box_no in candidates:
            item = self._find_item(vehicle, box_no)
            box = self._find_box(records, box_no)
            if item is None or box is None:
                return {"ok": False, "message": f"箱号 {box_no} 不在车单 {code} 上，不能办理出门"}
            if box_no not in handover["releaseable_box_nos"]:
                decision = next((d for d in handover["decisions"] if d["box_no"] == box_no), None)
                reasons = (decision or {}).get("reasons") or ["未通过受理校验"]
                return {"ok": False,
                        "message": f"箱号 {box_no} 未通过当场放行校验（{ '；'.join(reasons) }），不得随本车出门"}
            if box.get("state") == "returned" or item["stage"] == STAGE_SIGNED:
                return {"ok": False, "message": f"箱号 {box_no} 租方已签收销账，不能重复办理出门"}
            other = self._vehicle_of_box(records, box_no, exclude=code)
            if box.get("state") == "departed" or item["stage"] == STAGE_DEPARTED:
                if other is not None:
                    return {"ok": False,
                            "message": f"同一箱 {box_no} 已凭车单 {other} 办理出门，不能凭车单 {code} 重复出门"}
                skipped.append({"box_no": box_no, "reason": "本车已办理出门，重复请求按幂等跳过"})
                continue
            if other is not None and box.get("state") in ("departed", "returned"):
                return {"ok": False,
                        "message": f"同一箱 {box_no} 已凭另一份车单 {other} 出门，禁止重复办理"}
            if item["stage"] != STAGE_LOADED or box.get("state") != "loaded":
                return {"ok": False,
                        "message": f"箱号 {box_no} 当前不是「已装上」状态（{STAGE_LABELS.get(item['stage'])}），不能放行出门"}

            item["stage"] = STAGE_DEPARTED
            box["state"] = "departed"
            box["departed_at"] = _now()
            box["updated_at"] = _now()
            departed.append(box_no)

        if departed:
            vehicle["departed_at"] = vehicle.get("departed_at") or _now()
            all_done = all(i["stage"] in (STAGE_DEPARTED, STAGE_SIGNED) for i in vehicle["items"])
            vehicle["status"] = VEHICLE_DEPARTED if all_done else VEHICLE_PART_DEPARTED
            vehicle["updated_at"] = _now()
            actor = str(payload.get("actor") or "门岗放行")
            self._add_event(
                records, event_id=f"exit-{code}-{submit_id or self._next_id(records)}", at=_now(),
                type_="gate_depart", vehicle_code=code, actor=actor,
                detail=(f"车单 {code} 放行出门 {len(departed)} 箱：{'、'.join(departed)}；"
                       "装车箱件在租方签收前仍不算已归还"),
                box_nos=departed,
            )
        receipt = {
            "ok": True,
            "message": (f"车单 {code} 放行完成：{len(departed)} 箱已办理出门"
                        + (f"；幂等跳过 {len(skipped)} 箱" if skipped else "")
                        + "。出门只代表离厂在途，租方签收实际交还数后仓库才销账"),
            "departed": departed,
            "skipped": skipped,
            "vehicle": self._vehicle_dto(vehicle, records),
        }
        if scope:
            self._store_receipt(records, scope, receipt)
        return receipt

    # ====================================================== 写：租方签收销账
    def sign_vehicle(self, code: str, payload: dict[str, Any]) -> dict[str, Any]:
        with store.edit(MODULE):
            records = store.rows(MODULE)
            return self._sign_impl(records, code, payload)

    def _sign_impl(self, records: list[dict[str, Any]], code: str, payload: dict[str, Any]) -> dict[str, Any]:
        submit_id = str(payload.get("submit_id") or payload.get("event_id") or "").strip()
        scope = f"sign:{code}:{submit_id}" if submit_id else None
        if scope:
            cached = self._replay(records, scope)
            if cached is not None:
                return cached
        vehicle = self._find_vehicle(records, code)
        if vehicle is None:
            raise WithdrawalNotFound(f"撤场车单 {code} 不存在")

        requested = payload.get("actual_box_nos")
        if isinstance(requested, str):
            requested = [x.strip() for x in requested.replace("，", ",").split(",") if x.strip()]
        if not isinstance(requested, list):
            requested = [i["box_no"] for i in vehicle["items"] if i["stage"] == STAGE_DEPARTED]
        requested = [str(x).strip() for x in requested if str(x).strip()]

        meta = self._meta(records)
        if not requested:
            latest = self._latest_signoff(records, code)
            if latest is not None:
                return {
                    "ok": True, "replayed": False,
                    "message": f"车单 {code} 已由 {latest.get('signer')} 签收 {latest.get('actual_count')} 箱，"
                               "本次没有新增实际交还箱号，未重复销账",
                    "signoff": latest, "actual_returned_count": latest.get("actual_count"),
                    "written_off_box_nos": [], "already_signed_box_nos": latest.get("actual_box_nos", []),
                    "vehicle": self._vehicle_dto(vehicle, records), "inventory": self._inventory(records),
                }
            return {"ok": False,
                    "message": f"车单 {code} 尚无已出门箱号，租方不能签收；只装车的箱件不得算作已归还"}

        invalid: list[str] = []
        new_boxes: list[str] = []
        already_signed: list[str] = []
        for box_no in requested:
            item = self._find_item(vehicle, box_no)
            box = self._find_box(records, box_no)
            if item is None or box is None:
                invalid.append(box_no)
                continue
            if item["stage"] == STAGE_SIGNED or box.get("state") == "returned":
                already_signed.append(box_no)
                continue
            if item["stage"] != STAGE_DEPARTED or box.get("state") != "departed":
                invalid.append(box_no)
                continue
            new_boxes.append(box_no)
        if invalid:
            return {"ok": False,
                    "message": f"签收箱号 { '、'.join(invalid) } 不在本车已出门清单内，租方只能签收实际交还的箱号"}

        signer = str(payload.get("signer") or payload.get("actor") or meta.get("rent_signer") or "租方签收人")
        sign_code = f"QS-{code.removeprefix('CC-')}-{self._next_id(records)}"
        declared_count = payload.get("actual_count") or payload.get("actual_qty")
        if declared_count is not None and int(declared_count) != len(requested):
            return {"ok": False,
                    "message": f"实际交还数量 {declared_count} 与实际箱号数 {len(requested)} 不一致，请按箱号复点后签收"}

        written_off: list[dict[str, Any]] = []
        for box_no in new_boxes:
            item = self._find_item(vehicle, box_no)
            box = self._find_box(records, box_no)
            item["stage"] = STAGE_SIGNED
            box["state"] = "returned"
            box["written_off"] = True
            box["writeoff_code"] = sign_code
            box["returned_at"] = _now()
            box["updated_at"] = _now()
            # 已归还箱件保留当时所属布置清单快照（不随预留/改单变化）。
            writeoff = {
                "writeoff_code": sign_code,
                "box_no": box_no,
                "qty": _qty(box),
                "material": box.get("material"),
                "deco_code": box.get("deco_code"),
                "deco_name": box.get("deco_name"),
                "vehicle_code": code,
                "signer": signer,
                "signed_at": _now(),
            }
            meta.setdefault("writeoffs", []).append(writeoff)
            written_off.append(writeoff)

        signoff = {
            "code": sign_code,
            "vehicle_code": code,
            "signer": signer,
            "signed_at": _now(),
            "actual_box_nos": list(requested),
            "actual_count": len(requested),
            "newly_written_off": new_boxes,
            "already_signed": already_signed,
            "writeoff_count": len(written_off),
            "submit_id": submit_id or None,
        }
        records.append({"kind": "signoff", "id": self._next_id(records), **signoff})
        vehicle["signoff_code"] = sign_code
        all_signed = all(i["stage"] == STAGE_SIGNED for i in vehicle["items"])
        vehicle["status"] = VEHICLE_SIGNED if all_signed else VEHICLE_PART_SIGNED
        vehicle["updated_at"] = _now()
        self._add_event(
            records, event_id=f"sign-{sign_code}", at=_now(), type_="rent_sign",
            vehicle_code=code, actor=signer,
            detail=(f"租方 {signer} 签收实际交还 {len(requested)} 箱；仓库按箱号销账 {len(new_boxes)} 条"
                    + (f"，重复签收 {len(already_signed)} 箱未重复扣库存" if already_signed else "")),
            box_nos=requested, receipt=signoff,
        )
        receipt = {
            "ok": True,
            "message": (f"租方已签收 {len(requested)} 箱实际交还量；仓库已对 {len(new_boxes)} 个箱号销账扣库存"
                        + (f"，{len(already_signed)} 箱为重复补传、未多扣" if already_signed else "")
                        + "；只装车未签收的箱件不计归还"),
            "signoff": signoff,
            "actual_returned_count": len(requested),
            "written_off_box_nos": new_boxes,
            "already_signed_box_nos": already_signed,
            "vehicle": self._vehicle_dto(vehicle, records),
            "inventory": self._inventory(records),
        }
        if scope:
            self._store_receipt(records, scope, receipt)
        return receipt

    # ====================================================== 断网补传批量同步
    def sync_events(self, payload: dict[str, Any]) -> dict[str, Any]:
        events = payload.get("events")
        if not isinstance(events, list) or not events:
            return {"ok": False, "message": "sync 需要 events 列表（司机断网补传的交接事件）"}
        results: list[dict[str, Any]] = []
        with store.edit(MODULE):
            records = store.rows(MODULE)
            meta = self._meta(records)
            sync_log = meta.setdefault("sync_events", [])
            for event in events:
                if not isinstance(event, dict):
                    results.append({"event_id": None, "ok": False, "message": "事件必须是对象"})
                    continue
                event_id = str(event.get("event_id") or "").strip()
                kind = str(event.get("type") or event.get("kind") or "").strip()
                code = str(event.get("vehicle_code") or event.get("code") or "").strip()
                if not event_id:
                    results.append({"event_id": None, "ok": False, "message": "补传事件缺少 event_id，无法幂等去重"})
                    continue
                prior = next((s for s in sync_log if s.get("event_id") == event_id), None)
                if prior is not None:
                    results.append({"event_id": event_id, "ok": True, "replayed": True,
                                    "result": dict(prior.get("result") or {})})
                    continue
                body = {k: v for k, v in event.items() if k not in ("event_id", "type", "kind")}
                body["submit_id"] = event_id
                try:
                    if kind in ("load", "driver_load", "装车"):
                        result = self._load_impl(records, code, body)
                    elif kind in ("depart", "gate_depart", "出门"):
                        result = self._depart_impl(records, code, body)
                    elif kind in ("sign", "rent_sign", "签收"):
                        result = self._sign_impl(records, code, body)
                    elif kind in ("correct", "manifest_corrected", "更正"):
                        result = self._correct_impl(records, code, body)
                    else:
                        result = {"ok": False, "message": f"不支持的补传事件类型：{kind}"}
                except WithdrawalNotFound as exc:
                    result = {"ok": False, "message": str(exc)}
                sync_log.append({"event_id": event_id, "at": _now(), "result": result})
                results.append({"event_id": event_id, "ok": bool(result.get("ok")),
                                "replayed": bool(result.get("replayed")), "result": result})
            return {
                "ok": all(r["ok"] for r in results),
                "message": f"断网补传同步完成：{len(results)} 个事件，重复事件按幂等返回原回执，库存不会多扣",
                "results": results,
                "inventory": self._inventory(records),
            }

    # ====================================================== 演示场景重置
    def reset_demo(self) -> dict[str, Any]:
        with store.edit(MODULE):
            records = store.rows(MODULE)
            records.clear()
            records.extend(build_demo_state())
        return self.board()

    # ================================================================ 内部
    def _board_payload(self, records: list[dict[str, Any]]) -> dict[str, Any]:
        meta = self._meta(records)
        vehicles = [self._vehicle_dto(v, records) for v in self._vehicles(records)]
        vehicles.sort(key=lambda v: (int(v.get("seq", 0)), str(v.get("code"))))
        boxes = [self._box_dto(b) for b in self._boxes(records)]
        boxes.sort(key=lambda b: b["box_no"])
        events = sorted((r for r in records if r.get("kind") == "event"),
                        key=lambda r: (str(r.get("at")), int(r.get("id", 0))), reverse=True)[:30]
        return {
            "ok": True,
            "generated_at": _now(),
            "context": {
                "return_ref": meta.get("return_ref"),
                "return_title": meta.get("return_title"),
                "deco_code": meta.get("deco_code"),
                "deco_name": meta.get("deco_name"),
                "deco_owner": meta.get("deco_owner"),
                "rent_party": meta.get("rent_party"),
                "rent_signer": meta.get("rent_signer"),
                "withdraw_owner": meta.get("withdraw_owner"),
            },
            "summary": self._inventory(records),
            "vehicles": vehicles,
            "boxes": boxes,
            "events": [self._event_dto(e) for e in events],
        }

    @staticmethod
    def _meta(records: list[dict[str, Any]]) -> dict[str, Any]:
        meta = next((r for r in records if r.get("kind") == "meta"), None)
        if meta is None:
            meta = {"kind": "meta", "id": 1}
            records.insert(0, meta)
        meta.setdefault("submissions", [])
        meta.setdefault("writeoffs", [])
        meta.setdefault("sync_events", [])
        return meta

    @staticmethod
    def _boxes(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [r for r in records if r.get("kind") == "box"]

    @staticmethod
    def _vehicles(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [r for r in records if r.get("kind") == "vehicle"]

    @staticmethod
    def _find_box(records: list[dict[str, Any]], box_no: str) -> dict[str, Any] | None:
        return next((b for b in records if b.get("kind") == "box" and b.get("box_no") == box_no), None)

    @staticmethod
    def _find_vehicle(records: list[dict[str, Any]], code: str) -> dict[str, Any] | None:
        return next((v for v in records if v.get("kind") == "vehicle" and v.get("code") == code), None)

    @staticmethod
    def _find_handover(records: list[dict[str, Any]], code: str | None) -> dict[str, Any] | None:
        if not code:
            return None
        return next((h for h in records if h.get("kind") == "handover" and h.get("code") == code), None)

    @staticmethod
    def _latest_signoff(records: list[dict[str, Any]], code: str) -> dict[str, Any] | None:
        signoffs = [s for s in records if s.get("kind") == "signoff" and s.get("vehicle_code") == code]
        return signoffs[-1] if signoffs else None

    @staticmethod
    def _latest_accepted_handover(records: list[dict[str, Any]], code: str) -> dict[str, Any] | None:
        h = next((v for v in records if v.get("kind") == "vehicle" and v.get("code") == code), None)
        if h is None:
            return None
        codes = h.get("handovers", [])
        accepted = [x for x in records if x.get("kind") == "handover"
                    and x.get("vehicle_code") == code and x.get("code") in codes
                    and x.get("status") == "已受理"]
        return accepted[-1] if accepted else None

    @staticmethod
    def _find_item(vehicle: dict[str, Any], box_no: str) -> dict[str, Any] | None:
        return next((i for i in vehicle.get("items", []) if i.get("box_no") == box_no), None)

    @classmethod
    def _item_on_any_vehicle(cls, records: list[dict[str, Any]], box_no: str) -> str | None:
        for vehicle in cls._vehicles(records):
            if cls._find_item(vehicle, box_no) is not None:
                return vehicle["code"]
        return None

    @classmethod
    def _vehicle_of_box(cls, records: list[dict[str, Any]], box_no: str, exclude: str | None = None) -> str | None:
        for vehicle in cls._vehicles(records):
            if vehicle["code"] == exclude:
                continue
            if cls._find_item(vehicle, box_no) is not None:
                return vehicle["code"]
        return None

    @staticmethod
    def _next_id(records: list[dict[str, Any]]) -> int:
        return max((int(r.get("id", 0)) for r in records), default=0) + 1

    def _add_event(self, records, *, event_id: str, at: str, type_: str,
                   vehicle_code: str | None, actor: str, detail: str,
                   box_nos: list[str], receipt: dict[str, Any] | None = None) -> dict[str, Any]:
        event = {
            "kind": "event", "id": self._next_id(records), "event_id": event_id, "at": at,
            "type": type_, "vehicle_code": vehicle_code, "actor": actor, "detail": detail,
            "box_nos": box_nos, "receipt": receipt,
        }
        records.append(event)
        return event

    def _replay(self, records: list[dict[str, Any]], scope: str) -> dict[str, Any] | None:
        for submission in self._meta(records).get("submissions", []):
            if submission.get("scope") == scope:
                receipt = dict(submission.get("receipt") or {})
                receipt["replayed"] = True
                receipt["message"] = (receipt.get("message", "") + "（同一提交重复补传，返回原回执，未重复处理）").strip()
                return receipt
        return None

    def _store_receipt(self, records: list[dict[str, Any]], scope: str, receipt: dict[str, Any]) -> None:
        self._meta(records).setdefault("submissions", []).append(
            {"scope": scope, "at": _now(), "receipt": receipt})

    @staticmethod
    def _normalize_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
        items = payload.get("items")
        if isinstance(items, list) and items:
            normalized = []
            for entry in items:
                if isinstance(entry, str):
                    normalized.append({"box_no": entry})
                elif isinstance(entry, dict) and entry.get("box_no"):
                    normalized.append(entry)
            return normalized
        box_nos = payload.get("box_nos")
        if isinstance(box_nos, list):
            return [{"box_no": str(x)} for x in box_nos if str(x).strip()]
        if isinstance(box_nos, str):
            return [{"box_no": x.strip()} for x in box_nos.replace("，", ",").split(",") if x.strip()]
        if payload.get("box_no"):
            return [{"box_no": str(payload["box_no"])}]
        return []

    @staticmethod
    def _resolve_box_nos(payload: dict[str, Any], vehicle: dict[str, Any], *, default_pending: bool):
        explicit = payload.get("box_nos") or payload.get("box_list")
        if isinstance(explicit, str):
            explicit = [x.strip() for x in explicit.replace("，", ",").split(",") if x.strip()]
        if isinstance(explicit, list) and explicit:
            return [str(x).strip() for x in explicit if str(x).strip()]
        if default_pending:
            return [i["box_no"] for i in vehicle["items"] if i["stage"] == STAGE_PENDING]
        return []

    @staticmethod
    def _build_handover(records: list[dict[str, Any]], vehicle: dict[str, Any],
                        payload: dict[str, Any], *, status: str) -> dict[str, Any]:
        existing = len(vehicle.get("handovers", []))
        return {
            "kind": "handover",
            "id": WithdrawalService._next_id(records),
            "code": f"HD-{vehicle['code'].removeprefix('CC-')}-{existing + 1:02d}",
            "vehicle_code": vehicle["code"],
            "status": status,
            "requester": str(payload.get("requester") or vehicle.get("issued_by") or WITHDRAW_OWNER),
            "note": str(payload.get("note") or "撤场负责人提交撤场交接请求，请布置工程按箱号校验当场可放行箱件"),
            "created_at": _now(),
            "accepted_at": None,
            "acceptor": None,
            "decisions": [],
            "releaseable_box_nos": [],
            "blocked_box_nos": [],
        }

    def _evaluate_box(self, records: list[dict[str, Any]], vehicle: dict[str, Any],
                      item: dict[str, Any], box: dict[str, Any] | None) -> dict[str, Any]:
        box_no = item["box_no"]
        reasons: list[str] = []
        if box is None:
            return {"box_no": box_no, "releaseable": False, "qty": int(item.get("qty") or 1),
                    "accept_qty": 0, "stage": item["stage"], "reasons": ["实际箱号不在布置箱号台账中"]}

        accept_qty = _qty(box)
        need_qty = int(item.get("qty") or 1)
        deco_confirmed: bool | None = None
        deco_row = self._find_decoration(str(box.get("deco_code") or ""))
        if deco_row is not None:
            deco_confirmed = deco_row.get("status") == "已确认"
            if not deco_confirmed:
                reasons.append(f"所属布置清单 {box.get('deco_code')} 尚未完成搭建验收确认（状态：{deco_row.get('status')}）")

        if str(box.get("accept_result") or "") != "合格":
            reasons.append(f"搭建验收结果为「{box.get('accept_result')}」，不具备放行条件")
        if accept_qty < need_qty:
            reasons.append(f"搭建验收数量 {accept_qty} 小于本单数量 {need_qty}，物料数量不符")
        if box.get("reserve"):
            reserve = box["reserve"]
            reasons.append(f"下一场布置预留（{reserve.get('for_deco')}），须留场，不得随离场批次扣减")
        if box.get("state") == "returned" or box.get("written_off"):
            reasons.append("箱号已租方签收并销账")
        elif box.get("state") == "departed":
            reasons.append("箱号已办理出门")
        elif item["stage"] != STAGE_LOADED or box.get("state") != "loaded":
            reasons.append(f"箱件尚未装车（当前：{STAGE_LABELS.get(item['stage'], item['stage'])}）")

        return {
            "box_no": box_no,
            "material": box.get("material"),
            "qty": need_qty,
            "accept_qty": accept_qty,
            "accept_pieces": box.get("accept_pieces"),
            "deco_code": box.get("deco_code"),
            "deco_name": box.get("deco_name"),
            "deco_confirmed": deco_confirmed,
            "stage": item["stage"],
            "reserve": box.get("reserve"),
            "releaseable": not reasons,
            "reasons": reasons,
        }

    @staticmethod
    def _find_decoration(deco_code: str) -> dict[str, Any] | None:
        if not deco_code:
            return None
        try:
            for row in store.rows("decoration"):
                if str(row.get("登记编号") or "") == deco_code:
                    return row
        except Exception:
            return None
        return None

    def _inventory(self, records: list[dict[str, Any]]) -> dict[str, Any]:
        boxes = self._boxes(records)

        def sum_qty(predicate) -> int:
            return sum(_qty(b) for b in boxes if predicate(b))

        by_material: dict[str, dict[str, int]] = {}
        for b in boxes:
            mat = str(b.get("material") or "未分类")
            bucket = by_material.setdefault(mat, {"boxes": 0, "accept_qty": 0, "on_site": 0,
                                                  "loaded": 0, "departed": 0, "returned": 0,
                                                  "reserved": 0, "written_off": 0})
            bucket["boxes"] += 1
            bucket["accept_qty"] += _qty(b)
            state = b.get("state")
            if state == "on_site":
                bucket["on_site"] += _qty(b)
            elif state == "loaded":
                bucket["loaded"] += _qty(b)
            elif state == "departed":
                bucket["departed"] += _qty(b)
            elif state == "returned":
                bucket["returned"] += _qty(b)
            if b.get("reserve"):
                bucket["reserved"] += _qty(b)
            if b.get("written_off"):
                bucket["written_off"] += _qty(b)
        return {
            "total_boxes": len(boxes),
            "total_accept_qty": sum_qty(lambda b: True),
            # 三档各自保留验收数量：未装 / 已装 / 实际交还（签收销账）
            "not_loaded_accept_qty": sum_qty(lambda b: b.get("state") == "on_site"),
            "loaded_accept_qty": sum_qty(lambda b: b.get("state") == "loaded"),
            "departed_accept_qty": sum_qty(lambda b: b.get("state") == "departed"),
            "returned_accept_qty": sum_qty(lambda b: b.get("state") == "returned"),
            "reserved_accept_qty": sum_qty(lambda b: bool(b.get("reserve"))),
            "written_off_accept_qty": sum_qty(lambda b: bool(b.get("written_off"))),
            "stock_on_hand_accept_qty": sum_qty(lambda b: not b.get("written_off")),
            "by_material": by_material,
        }

    def _box_dto(self, box: dict[str, Any]) -> dict[str, Any]:
        return {
            "box_no": box.get("box_no"),
            "material": box.get("material"),
            "spec": box.get("spec"),
            "deco_code": box.get("deco_code"),
            "deco_name": box.get("deco_name"),
            "rent_party": box.get("rent_party"),
            "list_qty": box.get("list_qty"),
            "accept_qty": _qty(box),
            "accept_pieces": box.get("accept_pieces"),
            "accept_result": box.get("accept_result"),
            "state": box.get("state"),
            "state_label": BOX_STATE_LABELS.get(box.get("state"), box.get("state")),
            "vehicle_code": box.get("vehicle_code"),
            "reserve": box.get("reserve"),
            "written_off": bool(box.get("written_off")),
            "writeoff_code": box.get("writeoff_code"),
            "registered_at": box.get("registered_at"),
            "departed_at": box.get("departed_at"),
            "returned_at": box.get("returned_at"),
        }

    def _vehicle_dto(self, vehicle: dict[str, Any], records: list[dict[str, Any]]) -> dict[str, Any]:
        box_map = {b["box_no"]: b for b in self._boxes(records)}
        items = []
        counts = {STAGE_PENDING: 0, STAGE_LOADED: 0, STAGE_DEPARTED: 0, STAGE_SIGNED: 0}
        for item in vehicle.get("items", []):
            stage = item.get("stage", STAGE_PENDING)
            counts[stage] = counts.get(stage, 0) + 1
            box = box_map.get(item["box_no"], {})
            items.append({
                "box_no": item["box_no"],
                "material": box.get("material"),
                "spec": box.get("spec"),
                "qty": item.get("qty", 1),
                "accept_qty": item.get("accepted_qty") or _qty(box),
                "stage": stage,
                "stage_label": STAGE_LABELS.get(stage, stage),
                "state": box.get("state"),
                "reserve": box.get("reserve"),
                "written_off": bool(box.get("written_off")),
                "deco_code": box.get("deco_code"),
            })
        handover = self._latest_accepted_handover(records, vehicle["code"])
        signoff = self._latest_signoff(records, vehicle["code"])
        return {
            "code": vehicle.get("code"),
            "seq": vehicle.get("seq"),
            "status": vehicle.get("status"),
            "driver": vehicle.get("driver"),
            "plate": vehicle.get("plate"),
            "vehicle_type": vehicle.get("vehicle_type"),
            "issued_by": vehicle.get("issued_by"),
            "issued_at": vehicle.get("issued_at"),
            "remark": vehicle.get("remark"),
            "return_ref": vehicle.get("return_ref"),
            "deco_code": vehicle.get("deco_code"),
            "corrections": vehicle.get("corrections", []),
            "handover_codes": vehicle.get("handovers", []),
            "latest_handover": handover,
            "signoff": signoff,
            "handover_code": vehicle.get("handover_code"),
            "departed_at": vehicle.get("departed_at"),
            "signoff_code": vehicle.get("signoff_code"),
            "counts": {
                "total": len(items),
                "pending": counts[STAGE_PENDING],
                "loaded": counts[STAGE_LOADED],
                "departed": counts[STAGE_DEPARTED],
                "signed": counts[STAGE_SIGNED],
                # 看板三档：待装 / 已装上（含出门在途）/ 租方已签收
                "waiting_load": counts[STAGE_PENDING],
                "on_truck": counts[STAGE_LOADED] + counts[STAGE_DEPARTED],
                "signed_count": counts[STAGE_SIGNED],
            },
            "items": items,
        }

    @staticmethod
    def _event_dto(event: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": event.get("id"),
            "event_id": event.get("event_id"),
            "at": event.get("at"),
            "type": event.get("type"),
            "vehicle_code": event.get("vehicle_code"),
            "actor": event.get("actor"),
            "detail": event.get("detail"),
            "box_nos": event.get("box_nos", []),
        }


withdrawal_service = WithdrawalService()
