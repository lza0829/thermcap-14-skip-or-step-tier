from __future__ import annotations
import json
from datetime import datetime, timezone

# 四档，从松到严
TIERS = ("全速", "降频", "只读", "停写")
TIER_RANK = {"全速": 0, "降频": 1, "只读": 2, "停写": 3}

# ---- 升温跨档路径的两种听法（题面：一次只听一种）----
DOCTRINE_SKIP = "skip"    # 听一步到最严：允许一次加压直接落到与最高温匹配的档
DOCTRINE_STEP = "step"    # 听强制阶梯：必须逐档推进，降频停留可在烫迹/档位史核到
DOCTRINE_NAMES = {
    DOCTRINE_SKIP: "一步到最严",
    DOCTRINE_STEP: "强制阶梯",
}
DOCTRINE_ALIASES = {
    "skip": DOCTRINE_SKIP,
    "skip-tier": DOCTRINE_SKIP,
    "skip_or_step": DOCTRINE_SKIP,
    "一步到最严": DOCTRINE_SKIP,
    "一步": DOCTRINE_SKIP,
    "直接最严": DOCTRINE_SKIP,
    "跳档": DOCTRINE_SKIP,
    "direct": DOCTRINE_SKIP,
    "step": DOCTRINE_STEP,
    "step-tier": DOCTRINE_STEP,
    "stair": DOCTRINE_STEP,
    "staircase": DOCTRINE_STEP,
    "强制阶梯": DOCTRINE_STEP,
    "阶梯": DOCTRINE_STEP,
    "楼梯": DOCTRINE_STEP,
    "逐级": DOCTRINE_STEP,
}
DEFAULT_DOCTRINE = DOCTRINE_SKIP

# 阶梯定时器的逻辑停留秒：中间档（尤其降频）必须停留这么久才允许再进更严。
# 由 /跨档/阶梯滴答 推进逻辑钟，不依赖真实墙钟，便于夹具确定性核验。
STAIR_DWELL_SEC = 8.0

# ---- 题面代号夹具 / 袋 ----
BAG_MAIN = "主袋"                # 一次加压跨两阈主袋
BAG_SINGLE_14A = "单阈14甲"      # 只过升档阈、不过只读/停写阈的对照夹具（另袋）
BAG_RELEASE_14A = "松回14甲"     # 从停写人为松回的夹具（灰签，不得进跳档袋）
BAG_HALF_14 = "半14"             # 半截水位跨档、掐在升档未完成
GRAY_TAG = "灰签"                # 人为松回记录的灰签标记

# 主袋“跨档卯”载荷（6 汉字+“14”=20 UTF-8 字节）；
# 单阈14甲旁证串取更短字面量（5 汉字+“14”=17 字节），题面要求两者长度不同。
MAO_PAYLOAD = "卯跨两阈主袋14"
SINGLE_14A_CORROBORATION = "单阈14甲旁证"

# 账类
KIND_JUMP = "升温跳档"
KIND_RELEASE = "人为松回"
KIND_HALF = "半截中止"

# 档位变更类型（tier_history.change_type / 账机依据）
CHG_JUMP = "升温跳档"
CHG_STAIR = "阶梯升档"
CHG_RECOVER = "冷却恢复"
CHG_MANUAL = "手动改档"
CHG_RELEASE = "人为松回"
CHG_HALF_ROLLBACK = "半截回退"
CHG_SEED = "种子"


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def row_dict(row) -> dict:
    return dict(row) if row is not None else {}


def normalize_doctrine(value) -> str:
    """把各种写法（skip/step/一步到最严/强制阶梯…）归一到两听法之一；非法值抛 ValueError。"""
    if value is None:
        return DEFAULT_DOCTRINE
    key = str(value).strip().lower()
    if key in DOCTRINE_ALIASES:
        return DOCTRINE_ALIASES[key]
    if str(value).strip() in DOCTRINE_ALIASES:
        return DOCTRINE_ALIASES[str(value).strip()]
    raise ValueError(f"未知听法: {value!r}（只允许 skip/一步到最严 或 step/强制阶梯）")


def tier_rank(tier: str) -> int:
    return TIER_RANK.get(tier, 0)


def json_dumps(obj, **kw) -> str:
    kw.setdefault("ensure_ascii", False)
    return json.dumps(obj, **kw)


def json_loads(text, default):
    try:
        return json.loads(text) if text else default
    except Exception:
        return default
