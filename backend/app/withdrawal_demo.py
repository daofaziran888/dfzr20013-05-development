"""撤场交接演示场景的初始台账。

场景固定为任务要求的试演起点：
- 云栖礼堂「星河誓约」婚礼布置清单（DECO-YQ-20261202）下共有 16 箱租赁物料；
- 第 1 车（CC-20261202-01）已由司机把 12 箱灯架（DJ-01~DJ-12）装车待离场；
- 复点更正时 DJ-07 属于下一场「湖畔花园」布置预留，须卸车留场；
- 第 2 车（CC-20261202-02）装载剩余 4 箱（HJ-01~HJ-03、DD-01），尚在待装。

该工厂同时被 seed.py 与服务的 reset-demo 动作复用，保证演示可反复重置。
"""
from __future__ import annotations

from typing import Any

DEMO_AT = "2026-12-02 09:10:00"
ISSUE_AT = "2026-12-02 09:20:00"
LOAD_AT = "2026-12-02 09:42:00"

RETURN_REF = "POST-20261202-01"
RETURN_TITLE = "云栖礼堂「星河誓约」婚礼撤场租赁物料按批次归还"
DECO_CODE = "DECO-YQ-20261202"
DECO_NAME = "云栖礼堂「星河誓约」婚礼布置清单"
DECO_OWNER = "周磊"
RENT_PARTY = "光屿舞台设备租赁"
RENT_SIGNER = "林签收"
WITHDRAW_OWNER = "陈撤"
DRIVER = "王师傅"
PLATE = "浙A·D8266"
VEHICLE_TYPE = "4.2m 厢式货车"

NEXT_DECO_CODE = "DECO-YQ-20261203-B"
NEXT_DECO_NAME = "湖畔花园「晨雾」婚礼布置"
RESERVED_BOX = "DJ-07"

TRUCK1_CODE = "CC-20261202-01"
TRUCK2_CODE = "CC-20261202-02"

LIGHT_BOX_NOS = [f"DJ-{i:02d}" for i in range(1, 13)]
REMAIN_BOX_NOS = ["HJ-01", "HJ-02", "HJ-03", "DD-01"]


def _box(
    *,
    box_no: str,
    material: str,
    spec: str,
    box_id: int,
    state: str,
    vehicle_code: str | None,
    accept_pieces: int = 4,
    reserve: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "kind": "box",
        "id": box_id,
        "box_no": box_no,
        "material": material,
        "spec": spec,
        "deco_code": DECO_CODE,
        "deco_name": DECO_NAME,
        "rent_party": RENT_PARTY,
        # 清单数量（箱）与搭建验收数量各自保留，验收只认箱号台账。
        "list_qty": 1,
        "accept_qty": 1,
        "accept_pieces": accept_pieces,
        "accept_result": "合格",
        "state": state,  # on_site 现场待装 / loaded 已装上 / departed 已出门 / returned 已签收销账
        "vehicle_code": vehicle_code,
        "reserve": reserve,
        "registered_at": DEMO_AT,
        "updated_at": LOAD_AT if state == "loaded" else DEMO_AT,
        "departed_at": None,
        "returned_at": None,
        "written_off": False,
        "writeoff_code": None,
    }


def _item(box_no: str, stage: str, qty: int = 1) -> dict[str, Any]:
    return {
        "box_no": box_no,
        "qty": qty,
        "stage": stage,  # pending 待装 / loaded 已装上 / departed 已出门 / signed 租方已签收
        "accepted_qty": 1,
    }


def build_demo_state() -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []

    records.append(
        {
            "kind": "meta",
            "id": 1,
            "code": "WITHDRAWAL-LEDGER",
            "return_ref": RETURN_REF,
            "return_title": RETURN_TITLE,
            "deco_code": DECO_CODE,
            "deco_name": DECO_NAME,
            "deco_owner": DECO_OWNER,
            "rent_party": RENT_PARTY,
            "rent_signer": RENT_SIGNER,
            "withdraw_owner": WITHDRAW_OWNER,
            "seq_counter": 2,
            "submissions": [],
            "writeoffs": [],
            "created_at": DEMO_AT,
        }
    )

    box_id = 2
    for box_no in LIGHT_BOX_NOS:
        records.append(
            _box(
                box_no=box_no,
                material="灯架",
                spec="2.4m 铝合金灯架（每箱 4 支）",
                box_id=box_id,
                state="loaded",
                vehicle_code=TRUCK1_CODE,
                accept_pieces=4,
            )
        )
        box_id += 1

    for box_no, material, spec, pieces in [
        ("HJ-01", "背景桁架", "3m 桁架段（每箱 6 段）", 6),
        ("HJ-02", "背景桁架", "3m 桁架段（每箱 6 段）", 6),
        ("HJ-03", "背景桁架", "1.5m 桁架段（每箱 8 段）", 8),
        ("DD-01", "仪式道具", "花艺组件与交接道具箱", 1),
    ]:
        records.append(
            _box(
                box_no=box_no,
                material=material,
                spec=spec,
                box_id=box_id,
                state="on_site",
                vehicle_code=TRUCK2_CODE,
                accept_pieces=pieces,
            )
        )
        box_id += 1

    records.append(
        {
            "kind": "vehicle",
            "id": 100,
            "code": TRUCK1_CODE,
            "seq": 1,
            "return_ref": RETURN_REF,
            "deco_code": DECO_CODE,
            "driver": DRIVER,
            "plate": PLATE,
            "vehicle_type": VEHICLE_TYPE,
            "issued_by": WITHDRAW_OWNER,
            "issued_at": ISSUE_AT,
            "status": "装车完成",
            "remark": "第 1 车：归还 12 箱灯架，司机已装车待离场",
            "items": [_item(box_no, "loaded") for box_no in LIGHT_BOX_NOS],
            "corrections": [],
            "handovers": [],
            "handover_code": None,
            "departed_at": None,
            "signoff_code": None,
            "created_at": ISSUE_AT,
            "updated_at": LOAD_AT,
        }
    )

    records.append(
        {
            "kind": "vehicle",
            "id": 101,
            "code": TRUCK2_CODE,
            "seq": 2,
            "return_ref": RETURN_REF,
            "deco_code": DECO_CODE,
            "driver": "赵师傅",
            "plate": "浙A·K7721",
            "vehicle_type": "4.2m 厢式货车",
            "issued_by": WITHDRAW_OWNER,
            "issued_at": "2026-12-02 09:25:00",
            "status": "已发出",
            "remark": "第 2 车：剩余桁架与道具 4 箱，待装",
            "items": [_item(box_no, "pending") for box_no in REMAIN_BOX_NOS],
            "corrections": [],
            "handovers": [],
            "handover_code": None,
            "departed_at": None,
            "signoff_code": None,
            "created_at": "2026-12-02 09:25:00",
            "updated_at": "2026-12-02 09:25:00",
        }
    )

    records.append(
        {
            "kind": "event",
            "id": 200,
            "event_id": "seed-issue-cc01",
            "at": ISSUE_AT,
            "type": "vehicle_issued",
            "vehicle_code": TRUCK1_CODE,
            "actor": WITHDRAW_OWNER,
            "detail": f"撤场负责人发出归还装车单 {TRUCK1_CODE}（第 1 车，12 箱灯架）",
            "box_nos": list(LIGHT_BOX_NOS),
            "receipt": None,
        }
    )
    records.append(
        {
            "kind": "event",
            "id": 201,
            "event_id": "seed-load-cc01-driver",
            "at": LOAD_AT,
            "type": "driver_load",
            "vehicle_code": TRUCK1_CODE,
            "actor": DRIVER,
            "detail": "司机上报 12 箱灯架已全部装车，准备离场",
            "box_nos": list(LIGHT_BOX_NOS),
            "receipt": None,
        }
    )
    records.append(
        {
            "kind": "event",
            "id": 202,
            "event_id": "seed-issue-cc02",
            "at": "2026-12-02 09:25:00",
            "type": "vehicle_issued",
            "vehicle_code": TRUCK2_CODE,
            "actor": WITHDRAW_OWNER,
            "detail": f"撤场负责人发出归还装车单 {TRUCK2_CODE}（第 2 车，剩余 4 箱）",
            "box_nos": list(REMAIN_BOX_NOS),
            "receipt": None,
        }
    )

    return records
