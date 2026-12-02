"""撤场交接接口：车单看板、装车/更正/受理/出门/签收与断网补传。

同一组处理函数同时挂在 /api/withdrawal 与 /api/post_wedding/withdrawal 两个前缀下，
前者是独立的「撤场交接」入口，后者归在善后收尾模块路径下，便于按模块路径集成。
路由在 resource 之前注册，/api/withdrawal/board 等多段路径不会被 /api/{module}/{entry_id} 截获。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException

from app.services.withdrawal import WithdrawalNotFound, withdrawal_service

api = APIRouter(tags=["撤场交接"])


def _run(fn, *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except WithdrawalNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@api.get("")
def board_root() -> dict[str, Any]:
    return withdrawal_service.board()


@api.get("/board")
def get_board() -> dict[str, Any]:
    """车单看板：按车次先后排列，含每车待装/已装上/租方已签收箱件与库存验收数量。"""
    return withdrawal_service.board()


@api.get("/inventory")
def get_inventory() -> dict[str, Any]:
    board = withdrawal_service.board()
    return {"ok": True, "summary": board["summary"], "context": board["context"]}


@api.get("/audit")
def get_audit() -> dict[str, Any]:
    return withdrawal_service.audit()


@api.post("/reset-demo")
def reset_demo() -> dict[str, Any]:
    """重置为「12 箱灯架已装车、1 箱预留」的标准试演场景。"""
    return withdrawal_service.reset_demo()


@api.post("/boxes")
def register_boxes(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """布置工程登记实际箱号台账（箱号、物料、所属布置清单、搭建验收数量）。"""
    return withdrawal_service.register_boxes(payload)


@api.get("/vehicles")
def list_vehicles() -> dict[str, Any]:
    board = withdrawal_service.board()
    return {"ok": True, "vehicles": board["vehicles"]}


@api.post("/vehicles")
def create_vehicle(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """撤场负责人发布归还装车单（撤场车单），用实际箱号关联。"""
    return withdrawal_service.create_vehicle(payload)


@api.get("/vehicles/{code}")
def get_vehicle(code: str) -> dict[str, Any]:
    return _run(withdrawal_service.get_vehicle, code)


@api.post("/vehicles/{code}/load")
def load_vehicle(code: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """司机上报装车；submit_id 相同的断网补传返回原回执，不重复改状态。"""
    return _run(withdrawal_service.load_vehicle, code, payload)


@api.post("/vehicles/{code}/correct")
def correct_vehicle(code: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """搭建负责人更正清单：把预留/错装箱件从本车卸下并标记下一场预留。"""
    return _run(withdrawal_service.correct_vehicle, code, payload)


@api.post("/vehicles/{code}/handovers")
def create_handover(code: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """撤场负责人发起撤场交接请求。"""
    return _run(withdrawal_service.create_handover, code, payload)


@api.post("/vehicles/{code}/accept")
def accept_handover(code: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """布置工程受理交接：按实际箱号 + 搭建验收 + 物料数量逐箱判定当场可放行。"""
    return _run(withdrawal_service.accept_handover, code, payload)


@api.post("/handovers/{handover_code}/accept")
def accept_named_handover(handover_code: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """按交接单号受理（需要在 payload 中带 vehicle_code 或由车单路径语义补充）。"""
    vehicle_code = str(payload.pop("vehicle_code", "") or "").strip()
    if not vehicle_code:
        raise HTTPException(status_code=400, detail="按交接单受理需要在 payload.vehicle_code 指定车单")
    payload["handover_code"] = handover_code
    return _run(withdrawal_service.accept_handover, vehicle_code, payload)


@api.post("/vehicles/{code}/depart")
def depart_vehicle(code: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """门岗凭受理结果放行出门；同一箱重复出门（含跨车单）被拒绝。"""
    return _run(withdrawal_service.depart_vehicle, code, payload)


@api.post("/vehicles/{code}/sign")
def sign_vehicle(code: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """租方签下实际交还箱号后，仓库才按箱号销账扣库存；重复补传不多扣。"""
    return _run(withdrawal_service.sign_vehicle, code, payload)


@api.post("/sync")
def sync_events(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """司机断网补传：批量上报 load/depart/sign/correct 事件，按 event_id 幂等。"""
    return withdrawal_service.sync_events(payload)


# 同一套路由挂两个前缀：独立入口 + 善后收尾模块下的子路径。
router = APIRouter()
router.include_router(api, prefix="/api/withdrawal")
router.include_router(api, prefix="/api/post_wedding/withdrawal")
