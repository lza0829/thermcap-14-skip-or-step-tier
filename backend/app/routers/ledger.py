from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.db import db
from app.services.common import DOCTRINE_NAMES
from app.services import thermal as th

router = APIRouter()


class DoctrineIn(BaseModel):
    听法: str | None = None
    mode: str | None = None
    board_id: int | None = None


class StairTickIn(BaseModel):
    seconds: float = 8.0
    board_id: int | None = None


class AbortIn(BaseModel):
    reason: str | None = "半截升档失败"
    board_id: int | None = None


def _bid(conn, board_id: int | None) -> int:
    if board_id is not None:
        if not conn.execute("SELECT id FROM boards WHERE id=?", (board_id,)).fetchone():
            raise HTTPException(404, "板芯不存在")
        return int(board_id)
    return th.active_board_id(conn)


@router.get("/跨档/听法")
def get_doctrine_ep(board_id: int | None = None):
    with db() as conn:
        bid = _bid(conn, board_id)
        mode = th.get_doctrine(conn, bid)
        return {
            "板芯": bid,
            "听法": mode,
            "听法名": DOCTRINE_NAMES[mode],
            "两听法": [{"值": k, "名": v} for k, v in DOCTRINE_NAMES.items()],
        }


@router.post("/跨档/听法")
def set_doctrine_ep(body: DoctrineIn):
    raw = body.听法 if body.听法 is not None else body.mode
    if raw is None:
        raise HTTPException(400, "缺听法：传 听法=skip|step|一步到最严|强制阶梯")
    with db() as conn:
        bid = _bid(conn, body.board_id)
        try:
            mode = th.set_doctrine(conn, bid, raw)
        except ValueError as e:
            raise HTTPException(400, str(e))
        th.refresh_verify(conn, bid)
        return {"板芯": bid, "听法": mode, "听法名": DOCTRINE_NAMES[mode]}


@router.get("/跨档/账册")
def ledger_ep(board_id: int | None = None, bag: str | None = None):
    with db() as conn:
        bid = _bid(conn, board_id)
        mode = th.get_doctrine(conn, bid)
        return {
            "板芯": bid,
            "听法": mode,
            "听法名": DOCTRINE_NAMES[mode],
            "账册": th.list_rounds(conn, bid, bag=bag),
            "在阶": th.stair_dict(th.get_active_stair(conn, bid)),
        }


@router.get("/跨档/五格")
def five_ep(board_id: int | None = None, bag: str | None = None, round_id: int | None = None):
    with db() as conn:
        bid = _bid(conn, board_id)
        return th.five_cells(conn, bid, round_id=round_id, bag=bag)


@router.get("/跨档/夹具")
def fixtures_ep():
    return {"夹具": th.fixture_catalog()}


@router.post("/跨档/阶梯滴答")
def stair_tick_ep(body: StairTickIn):
    with db() as conn:
        bid = _bid(conn, body.board_id)
        out = th.stair_tick(conn, bid, body.seconds)
        th.refresh_verify(conn, bid)
        return out


@router.post("/跨档/中止")
def abort_ep(body: AbortIn):
    with db() as conn:
        bid = _bid(conn, body.board_id)
        out = th.abort_stair(conn, bid, reason=body.reason or "半截升档失败")
        th.refresh_verify(conn, bid)
        if out is None:
            return {"中止": False, "说明": "无在途阶梯"}
        return {"中止": True, **out}


@router.get("/跨档/验账")
def audit_ep(board_id: int | None = None):
    with db() as conn:
        bid = _bid(conn, board_id)
        return th.audit_ledger(conn, bid)
