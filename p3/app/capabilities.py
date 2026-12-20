"""P4 · capability 状态（后端为唯一真源；前端只读取，不自行决定创作模式）。"""
import json, os
from pathlib import Path

P3 = Path(__file__).resolve().parent.parent
CFG = P3 / "config" / "directed_creation.json"


def directed_enabled():
    env = os.environ.get("MOODFM_DIRECTED_CREATION")
    if env is not None:
        return env.strip().lower() in ("1", "true", "yes", "on")
    try:
        d = json.loads(CFG.read_text(encoding="utf-8"))
        return bool(d.get("enabled", False))
    except Exception:
        return False


def get_caps(con=None):
    auto_fill = False
    if con is not None:
        try:
            from db import kv_get
            auto_fill = bool(kv_get(con, "auto_radio_fill", False))
        except Exception:
            auto_fill = False
    de = directed_enabled()
    return {
        "ok": True,
        "default_creation_note_mode": "inspiration_only",
        "creation_modes": {
            "inspiration_only": {
                "enabled": True, "experimental": False, "label": "灵感记录",
                "description": "自然续写：沿用原曲条件续写；留言仅作为灵感记录保留，不改变音乐。",
            },
            "directed_creation": {
                "enabled": de, "experimental": True, "label": "引导续写（实验）",
                "description": "实验性：把留言压缩为音乐条件并重建 LM prefix，尝试影响后续 token 生成（默认关闭）。",
                "enabled_by": "config/directed_creation.json or MOODFM_DIRECTED_CREATION=1",
            },
        },
        "auto_radio_fill": auto_fill,
        "crossfade_seconds": 10.24,
        "contexts": ["evening_work", "focus", "relax", "read", "sleep"],
    }
