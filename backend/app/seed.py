from __future__ import annotations
from app.db import db, init_schema
from app.services.common import now, CHG_SEED, DEFAULT_DOCTRINE
from app.services.thermal import refresh_verify


def seed_if_empty() -> None:
    with db() as conn:
        init_schema(conn)
        n = conn.execute("SELECT COUNT(*) AS c FROM boards").fetchone()["c"]
        if n:
            return
        conn.execute("INSERT INTO boards(id, name, active) VALUES (1, '主芯', '是')")
        conn.execute("INSERT INTO boards(id, name, active) VALUES (2, '副芯', '否')")
        ts = now()
        # 主芯加压前：壳温/结温都在升档阈(70)以下，档位页必须仍是全速。
        conn.execute(
            "INSERT INTO probes(board_id, name, celsius, alive, at) VALUES (1, '壳温', 61.0, '是', ?)",
            (ts,),
        )
        conn.execute(
            "INSERT INTO probes(board_id, name, celsius, alive, at) VALUES (1, '结温', 63.5, '是', ?)",
            (ts,),
        )
        # 副芯壳温 41.0：主芯跨阈加压不得带走副芯档名，副芯壳温差记〇。
        conn.execute(
            "INSERT INTO probes(board_id, name, celsius, alive, at) VALUES (2, '壳温', 41.0, '是', ?)",
            (ts,),
        )
        conn.execute("INSERT INTO tier_state(board_id, tier, at) VALUES (1, '全速', ?)", (ts,))
        conn.execute("INSERT INTO tier_state(board_id, tier, at) VALUES (2, '全速', ?)", (ts,))
        conn.execute(
            "INSERT INTO tier_history(board_id, tier, from_tier, change_type, reason, at) "
            "VALUES (1, '全速', '全速', ?, '初始快照：加压前全速', ?)",
            (CHG_SEED, ts),
        )
        conn.execute(
            "INSERT INTO tier_history(board_id, tier, from_tier, change_type, reason, at) "
            "VALUES (2, '全速', '全速', ?, '初始快照：副芯待命全速', ?)",
            (CHG_SEED, ts),
        )
        conn.execute("INSERT INTO budget(board_id, points_left, points_cap) VALUES (1, 40, 100)")
        conn.execute("INSERT INTO budget(board_id, points_left, points_cap) VALUES (2, 100, 100)")
        conn.execute(
            "INSERT INTO cool_state(board_id, remain_sec, forced, fan) VALUES (1, 0, '否', '怠速')"
        )
        conn.execute(
            "INSERT INTO cool_state(board_id, remain_sec, forced, fan) VALUES (2, 0, '否', '怠速')"
        )
        # 升档阈70(降频入口)、降档恢复阈45、冷却20s、写扣点5；
        # 显式只读阈75(=up+5)、停写阈85(=up+15)，与历史派生口径一致。
        conn.execute(
            "INSERT INTO rules(id, up_celsius, down_celsius, cool_seconds, write_cost, frozen, "
            "read_only_celsius, stop_write_celsius) VALUES (1, 70.0, 45.0, 20, 5, '否', 75.0, 85.0)"
        )
        conn.execute(
            "INSERT INTO events(board_id, kind, detail, at) VALUES (1, '种子', '主芯全速待命|跨两阈账机就绪', ?)",
            (ts,),
        )
        conn.execute(
            "INSERT INTO store_kv(board_id, key, value) VALUES (1, '样本', '甲')"
        )
        # 默认听法：一步到最严（与快照引擎“按温区直落”的既有行为一致）；
        # 强制阶梯听法由 /跨档/听法 显式切换并持久化，进程重开不丢。
        conn.execute(
            "INSERT INTO store_kv(board_id, key, value) VALUES (1, '跨档听法', ?)",
            (DEFAULT_DOCTRINE,),
        )
        refresh_verify(conn, 1)
        refresh_verify(conn, 2)
