"""NL-003 P3-3 · 本地 AI 音乐制作人（可选任意 OpenAI-compatible 本地 LLM，例如 llama.cpp 服务的 Qwen4-35B-A3B；兜底本地 Ollama）。仅实验性 directed_creation 按需调用。

用法：由 server.py 的 /api/write-song 调用 produce_plan()。
  - 输入：用户偏好档案摘要、当前时间/情境、最近播放、DJ 给的方向、可选用户留言
  - 输出：结构化作曲方案（JSON），经 validate_plan() 校验；≤2 次重试
  - Qwen4 不可达时退回 Ollama gpt-oss:20b；两者都不可达才返回模板 fallback（标记 source=template_fallback，不冒充 LLM 产出）
"""
import json
import re
import urllib.request
import urllib.error
from datetime import datetime

# 主选：可选本地 llama.cpp OpenAI-compatible 服务（默认 127.0.0.1:18080）
QWEN4_BASE = "http://127.0.0.1:18080"
QWEN4_MODEL = "qwen4-local"
# 兜底：本地 Ollama（默认 127.0.0.1:11434，仅当主选不可达时使用）
OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL = QWEN4_MODEL
OLLAMA_FALLBACK_MODEL = "gpt-oss:20b"

PLAN_SCHEMA_HINT = """{
  "title": "string, 简短作品名",
  "style": "string, 曲风（如 light bossa nova / warm ambient electronic / chamber ambient）",
  "mood": ["string (1-5 个情绪词)"],
  "tempo_bpm": 整数 40-180,
  "key": "string (如 G major / D minor)",
  "time_signature": "4",
  "lead_instrument": "string, 主奏乐器（不得含 cello/大提琴）",
  "supporting_instruments": ["string (0-6 个配器, 避免 cello/大提琴与高音钢琴主导)"],
  "instrument_register": "low|low-mid|mid|mid-high|high",
  "rhythmic_pattern": "string",
  "melodic_motif": "string, 主旋律动机的明确描述（短动机/对答/变奏）",
  "structure": [ {"name":"A","start_sec":0,"end_sec":20,"intent":"..."} ... 至少 2 段，连续覆盖 0..duration_sec ],
  "energy_curve": ["string 或 每段能量说明"],
  "intended_context": ["focus|read|relax|evening_work 中的 1-4 个"],
  "duration_sec": 整数（30-300，与请求一致）,
  "caption": "string, 40-1500 字符，直接可作音乐生成 prompt",
  "avoid": ["string, 需要避免的元素（如 cello, high piano lead, sharp shaker, mechanical loop）"],
  "seam_plan": "string（仅 continue_real 模式）：如何从原曲无缝接续；和声描述只能引用给出的实测数据或明确标注为推测",
  "user_supplement_applied": "string, 可选：用户的补充留言如何转化成情绪/结构/配器意图",
  "abc": "string, 可选：这段音乐的 ABC 简谱（X/M/L/Q/K 头 + 完整小节，4/4）。能给就尽量给；无法给出填空字符串 \"\"。只能用纯器乐单旋律+和弦（无需歌词）"
}"""

REQUIRED = ["title", "style", "mood", "tempo_bpm", "key", "time_signature", "lead_instrument",
            "supporting_instruments", "instrument_register", "rhythmic_pattern", "melodic_motif",
            "structure", "energy_curve", "intended_context", "duration_sec", "caption", "avoid", "abc"]

CONTEXTS = {"focus", "read", "relax", "evening_work"}



def _negated_mention(text, word):
    """word 出现在 text 里且没有被否定 -> 返回 True（违规）；被 no/without/avoid 等紧邻否定 -> False。"""
    tl = str(text).lower(); w = word.lower(); start = 0
    pat = re.compile(r'(?:\b(?:no|without|avoid|not|non)\b[\s\-]*(?:any\s+|a\s+)?|不含|不要|避免|无)\s*$')
    while True:
        i = tl.find(w, start)
        if i < 0:
            return False
        ctx = tl[max(0, i - 20):i]
        if not pat.search(ctx):
            return True
        start = i + len(w)


PLAN_JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": REQUIRED + ["seam_plan"],
    "properties": {
        "title": {"type": "string"},
        "style": {"type": "string"},
        "mood": {"type": "array", "items": {"type": "string"}},
        "tempo_bpm": {"type": "number"},
        "key": {"type": "string"},
        "time_signature": {"type": "string"},
        "lead_instrument": {"type": "string"},
        "supporting_instruments": {"type": "array", "items": {"type": "string"}},
        "instrument_register": {"type": "string"},
        "rhythmic_pattern": {"type": "string"},
        "melodic_motif": {"type": "string"},
        "structure": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["name", "start_sec", "end_sec", "intent"],
            "properties": {"name": {"type": "string"}, "start_sec": {"type": "number"},
                           "end_sec": {"type": "number"}, "intent": {"type": "string"}}}},
        "energy_curve": {"type": "array", "items": {"type": "string"}},
        "intended_context": {"type": "array", "items": {"type": "string"}},
        "duration_sec": {"type": "number"},
        "caption": {"type": "string"},
        "avoid": {"type": "array", "items": {"type": "string"}},
        "seam_plan": {"type": "string"},
        "user_supplement_applied": {"type": "string"},
        "abc": {"type": "string"},
    },
}


def _sanitize_cello(obj):
    """模型在新作里误写 cello（近期疲劳）时：删掉配器里的 cello、清理 caption 的 cello 提法；返回清理项。"""
    fixes = []
    sup = obj.get("supporting_instruments")
    if isinstance(sup, list) and any("cello" in str(x).lower() or "大提琴" in str(x) for x in sup):
        obj["supporting_instruments"] = [x for x in sup if not ("cello" in str(x).lower() or "大提琴" in str(x))]
        fixes.append("removed cello from supporting_instruments")
    cap = obj.get("caption")
    if isinstance(cap, str) and _negated_mention(cap, "cello") or (isinstance(cap, str) and "大提琴" in cap):
        c2 = re.sub(r"(?i),?\s*(?:a\s+|the\s+)?(?:warm|soft|gentle|sustained|mellow|warm sustained)?\s*cello\b", "", cap)
        c2 = c2.replace("大提琴", "")
        c2 = re.sub(r"\s{2,}", " ", c2).strip()
        if _negated_mention(c2, "cello"):
            c2 = c2 + " No cello."
        obj["caption"] = c2
        fixes.append("removed cello mention from caption")
    return fixes




def explicit_cello_ban(note):
    """区分明确禁止 vs 普通/近期偏好：只有用户留言明确禁止 cello 才算硬约束。"""
    if not note:
        return False
    t = str(note).lower()
    zh = ["不要", "别用", "别加", "禁止", "不能", "不许", "去掉", "不带", "不含", "无大提琴", "拒绝"]
    for w in zh:
        if w in note:
            idx = note.find(w)
            tail = note[idx: idx + 14]
            if "大提琴" in tail or "cello" in tail.lower():
                return True
    import re as _re
    if _re.search(r"\b(no|without|avoid|ban|exclude|drop)\b[^.,;\n]{0,12}\bcello\b", t):
        return True
    if _re.search(r"\bcello\b[^.,;\n]{0,8}\b(ban|forbidden|prohibited)\b", t):
        return True
    return False


def validate_plan(obj, mode="same_direction_new", duration=60, context="evening_work", note=""):
    """轻量 JSON Schema 等价校验。返回 (ok, errors)。"""
    errs = []
    if not isinstance(obj, dict):
        return False, ["top-level 不是 JSON object"]
    for k in REQUIRED:
        if k not in obj:
            errs.append(f"缺少字段 {k}")
    if errs:
        return False, errs
    if not isinstance(obj["title"], str) or not 1 <= len(obj["title"]) <= 80:
        errs.append("title 必须是 1-80 字符 string")
    if not isinstance(obj["style"], str) or len(obj["style"]) < 2:
        errs.append("style 必须是 string")
    if not isinstance(obj["mood"], list) or not (1 <= len(obj["mood"]) <= 5) or not all(isinstance(x, str) for x in obj["mood"]):
        errs.append("mood 必须是 1-5 个 string 的数组")
    if not isinstance(obj["tempo_bpm"], (int, float)) or not 40 <= float(obj["tempo_bpm"]) <= 180:
        errs.append("tempo_bpm 必须是 40-180 的数字")
    if not isinstance(obj["key"], str) or len(obj["key"]) < 2:
        errs.append("key 必须是 string")
    if str(obj["time_signature"]) != "4":
        errs.append("time_signature 目前只支持 '4'")
    if not isinstance(obj["lead_instrument"], str) or not obj["lead_instrument"]:
        errs.append("lead_instrument 必须是非空 string")
    low_lead = str(obj["lead_instrument"]).lower()
    ban_cello = explicit_cello_ban(note)
    if mode != "continue_real" and ban_cello and (_negated_mention(low_lead, "cello") or "大提琴" in low_lead):
        errs.append("lead_instrument 不得含 cello/大提琴（你在留言里明确要求不用大提琴）")
    if not isinstance(obj["supporting_instruments"], list) or len(obj["supporting_instruments"]) > 6:
        errs.append("supporting_instruments 必须是 ≤6 项的数组")
    if mode != "continue_real" and ban_cello and any((_negated_mention(str(x), "cello") or "大提琴" in str(x)) for x in obj.get("supporting_instruments", [])):
        errs.append("supporting_instruments 含 cello/大提琴（你在留言里明确要求不用大提琴）")
    if not isinstance(obj["melodic_motif"], str) or len(obj["melodic_motif"]) < 4:
        errs.append("melodic_motif 必须是描述性 string")
    st = obj["structure"]
    if not isinstance(st, list) or not (2 <= len(st) <= 12):
        errs.append("structure 必须是 2-12 段的数组")
    else:
        prev_end = 0.0
        for i, sec in enumerate(st):
            if not isinstance(sec, dict):
                errs.append(f"structure[{i}] 不是 object"); break
            for k in ("name", "start_sec", "end_sec", "intent"):
                if k not in sec:
                    errs.append(f"structure[{i}] 缺 {k}")
            if isinstance(sec.get("start_sec"), (int, float)) and isinstance(sec.get("end_sec"), (int, float)):
                if abs(float(sec["start_sec"]) - prev_end) > 0.51:
                    errs.append(f"structure[{i}] start_sec={sec['start_sec']} 应与上一段 end={prev_end} 连续")
                if float(sec["end_sec"]) <= float(sec["start_sec"]):
                    errs.append(f"structure[{i}] end_sec 必须大于 start_sec")
                prev_end = float(sec["end_sec"])
        if not errs and isinstance(obj.get("duration_sec"), (int, float)) and abs(prev_end - float(obj["duration_sec"])) > 0.6:
            errs.append(f"structure 末尾 end_sec={prev_end} 应等于 duration_sec={obj['duration_sec']}")
    if not isinstance(obj["energy_curve"], (list, str)) or not obj["energy_curve"]:
        errs.append("energy_curve 必须是非空数组或 string")
    ints = obj["intended_context"]
    if not isinstance(ints, list) or not ints or not all(x in CONTEXTS for x in ints):
        errs.append("intended_context 必须是 focus/read/relax/evening_work 的非空数组")
    if not isinstance(obj["duration_sec"], (int, float)) or not 30 <= float(obj["duration_sec"]) <= 300:
        errs.append("duration_sec 必须是 30-300 的数字")
    elif abs(float(obj["duration_sec"]) - float(duration)) > 0.6:
        errs.append(f"duration_sec 应等于请求的 {duration}")
    cap = obj["caption"]
    if not isinstance(cap, str) or not 40 <= len(cap) <= 1500:
        errs.append("caption 必须是 40-1500 字符的 string")
    else:
        cl = cap.lower()
        # P4.1：大提琴只是近期疲劳软约束，只有留言明确禁止时才作为硬校验；不因软偏好让任务失败，也不自动删除 cello 文本。
        if mode != "continue_real" and ban_cello and (_negated_mention(cap, "cello") or "大提琴" in cap):
            errs.append("caption 含 cello/大提琴（你在留言里明确要求不用大提琴）")
        has_no_vocal = any(x in cl for x in ("no vocal", "without vocal", "instrumental", "no lyrics", "无歌词", "纯音乐"))
        if "vocal" in cl and not has_no_vocal:
            errs.append("caption 需明确 no vocals（纯音乐）")
    if not isinstance(obj["avoid"], list):
        errs.append("avoid 必须是数组")
    if "abc" in obj and not isinstance(obj["abc"], str):
        errs.append("abc 必须是 string（可为空）")
    if mode == "continue_real" and not (isinstance(obj.get("seam_plan"), str) and len(obj["seam_plan"]) >= 6):
        errs.append("continue_real 模式必须给出 seam_plan（如何无缝接续）")
    if context not in ("focus", "read", "relax", "evening_work"):
        errs.append("内部 context 参数非法")
    return (len(errs) == 0), errs


def qwen4_health(timeout=2):
    try:
        with urllib.request.urlopen(QWEN4_BASE + "/health", timeout=timeout) as r:
            return '"ok"' in r.read().decode("utf-8", "ignore")
    except Exception:
        return False


def _qwen4_chat(messages, timeout=300):
    """调用 llama.cpp 的 OpenAI 兼容接口（Qwen4-35B-A3B）。启用 JSON Schema 约束输出。"""
    payload = {
        "model": QWEN4_MODEL,
        "messages": messages,
        "stream": False,
        "temperature": 0.6,
        "max_tokens": 1800,
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "composer_plan", "schema": PLAN_JSON_SCHEMA, "strict": True}},
        # Qwen4 chat template 要求 enable_thinking 与 reasoning_effort 成对一致
        "chat_template_kwargs": {"enable_thinking": False, "reasoning_effort": "off"},
    }
    req = urllib.request.Request(QWEN4_BASE + "/v1/chat/completions", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    content = data.get("choices", [{}])[0].get("message", {}).get("content", "") or ""
    return content, data


def active_model():
    """健康检查用：当前首选的 producer 后端与模型。"""
    if qwen4_health(1):
        return {"backend": "qwen4-llama.cpp", "model": QWEN4_MODEL, "endpoint": QWEN4_BASE}
    return {"backend": "ollama-fallback", "model": OLLAMA_FALLBACK_MODEL, "endpoint": "http://127.0.0.1:11434"}


def _chat(messages, model=MODEL, timeout=240):
    payload = {"model": model, "messages": messages, "stream": False, "format": "json",
               "think": False, "options": {"temperature": 0.6, "num_ctx": 8192}}
    req = urllib.request.Request(OLLAMA_URL, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data.get("message", {}).get("content", ""), data


def _trim(text, limit=1200):
    text = str(text or "")
    return text if len(text) <= limit else text[:limit] + "…"


def build_messages(profile_text, context, recent_brief, direction_hint, user_note, mode, duration, now_text, retry_errs=None, audio_evidence=""):
    sys = (
        "你是一位本地音乐制作人（AI Producer）。你只能输出一个 JSON object，不要输出任何解释、Markdown 或代码块。"
        "必须严格遵守下面的 JSON 结构（字段名与类型一致）：\n" + PLAN_SCHEMA_HINT + "\n"
        "作曲原则：\n"
        "- 音乐片段（60s 左右）：早期建立主旋律；30-45 秒出现适度发展；最后 15 秒保持可续写（开放式、不要隆重终止、不要尾音突然重击）；每首有独立音乐设计。\n"
        "- 完整作品（180-200s）：允许独立第二主题；避免整首只反复一个主题；有段落对比与自然回归。\n"
        "- 所有音乐纯音乐、无歌词（caption 里明确 no vocals）；避免机械重复、尖锐响板、突出鼓点、突兀乐器进入、故作悬疑、异常音色。\n"
        "- 近期疲劳（软约束，非禁止）：尽量降低大提琴（cello）/高音钢琴在短期内的扎堆，只是偏好、不是用户讨厌，也**不要因为出现 cello 就拒绝或校验失败**；续写（continue_real）优先保留原曲原配器；只有留言里明确说「不要/禁止大提琴」时才当硬约束。\n"
        "- 若用户留言提供了补充信息，把它转化为音乐情绪/结构/配器上的具体创作意图，并写入 user_supplement_applied。\n"
        "- 续写（continue_real）时：原曲和声信息**只能**引用下面给出的『音频实测数据』（chroma 音级/RMS），不得杜撰具体和弦名（如某和弦）；如想写得比实测更具体，必须注明『推测』。\n"
        "- abc 字段：请尽量给出一段可演奏的 ABC 乐谱（X:1, M:4/4, L:1/8, Q:1/4=<bpm>, K:<key>, 每小节 8 个八分音符单位，覆盖全曲时长）；若给不出就填空字符串。\n"
        "- 用户偏好档案里的长期偏好与近期疲劳要分开对待。\n"
        "- duration_sec 必须等于请求时长；structure 的段必须从 0 连续覆盖到 duration_sec。"
    )
    usr = f"""当前时间：{now_text}
当前情境（用户主动选择）：{context}
请求模式：{mode}
请求时长：{duration} 秒
DJ 给的下一首方向：{direction_hint}
最近播放（从新到旧）：{json.dumps(recent_brief, ensure_ascii=False)}
用户偏好档案摘要：
{profile_text}

用户补充留言（可为空）：{user_note or '（无）'}
音频实测数据（来自本机音频分析，非乐谱）：{audio_evidence or '（无；这是新作，不需要引用原曲和声）'}
"""
    if retry_errs:
        usr += "\n上一次输出未通过校验，错误如下，请修正后只输出完整 JSON：\n- " + "\n- ".join(retry_errs[:12])
    return [{"role": "system", "content": sys}, {"role": "user", "content": usr}]


def fallback_plan(context, mode, duration, note=""):
    dur = int(duration)
    third = dur // 3
    return {
        "title": "Evening Sketch（模板方案）",
        "style": "warm light instrumental",
        "mood": ["温暖", "舒缓", "晚间"],
        "tempo_bpm": 84, "key": "G major", "time_signature": "4",
        "lead_instrument": "nylon guitar", "supporting_instruments": ["upright bass", "soft pad"],
        "instrument_register": "mid", "rhythmic_pattern": "gentle unhurried pulse, 4/4",
        "melodic_motif": "short memorable 4-bar guitar motif with gentle answer phrase",
        "structure": [
            {"name": "A", "start_sec": 0, "end_sec": third, "intent": "establish the theme early"},
            {"name": "A'", "start_sec": third, "end_sec": 2 * third, "intent": "gentle development"},
            {"name": "open", "start_sec": 2 * third, "end_sec": dur, "intent": "quiet open continuation-ready ending"},
        ],
        "energy_curve": ["low", "low-mid", "low"],
        "intended_context": [context], "duration_sec": dur,
        "caption": "Warm light instrumental for evening work, gentle nylon guitar melody with soft upright bass and airy pad, unhurried, low distraction, no vocals, no cello, no drums, open gentle ending.",
        "avoid": ["cello", "high piano lead", "sharp shaker", "mechanical loop"],
        "abc": "",
        "seam_plan": "回声原曲结尾动机，按实测音级接续（模型推测，非精确和弦）" if mode == "continue_real" else "",
        "user_supplement_applied": f"模板占位（Ollama 不可用）；留言：{note}" if note else "",
        "_source": "template_fallback",
    }


def produce_plan(profile_text, context, recent_brief, direction_hint, user_note, mode, duration, model=MODEL, audio_evidence=""):
    """调用 Ollama 生成作曲方案；校验失败重试第 2 次；不可用则 fallback。返回 dict。"""
    now_text = datetime.now().strftime("%Y-%m-%d %H:%M")
    result = {"model": model, "source": "ollama", "attempts": 0, "schema_valid": False,
              "plan": None, "errors": None}
    errs = None
    use_qwen4 = qwen4_health(2)
    if use_qwen4:
        result.update(model=QWEN4_MODEL, source="qwen4-llama.cpp")
    else:
        result.update(model=OLLAMA_FALLBACK_MODEL, source="ollama-gpt-oss")
    for attempt in (1, 2):
        result["attempts"] = attempt
        msgs = build_messages(profile_text, context, recent_brief, direction_hint, user_note, mode, duration, now_text, errs, audio_evidence=audio_evidence)
        try:
            if use_qwen4:
                content, raw = _qwen4_chat(msgs)
            else:
                content, raw = _chat(msgs, model=OLLAMA_FALLBACK_MODEL)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            result.update(source="template_fallback", model="template", errors=[f"LLM unavailable: {e}"])
            plan = fallback_plan(context, mode, duration, user_note or "")
            result["plan"] = plan
            result["schema_valid"] = validate_plan(plan, mode, duration, context, user_note or "")[0]
            return result
        try:
            obj = json.loads(content)
        except Exception as e:
            # 有些模型会在 JSON 外包裹文本：尝试截取第一个 { .. 最后一个 }
            try:
                s = content[content.index("{"): content.rindex("}") + 1]
                obj = json.loads(s)
            except Exception:
                errs = [f"JSON 解析失败: {e}"]
                result["errors"] = errs
                continue
        ok, errs = validate_plan(obj, mode, duration, context, user_note or "")
        # P4.1: 软疲劳不再触发删除/校验失败；仅在用户明确禁止 cello 时才做清理
        if not ok and explicit_cello_ban(user_note or "") and mode != "continue_real" and errs and all("cello" in e or "大提琴" in e for e in errs):
            fixes = _sanitize_cello(obj)
            ok, errs = validate_plan(obj, mode, duration, context, user_note or "")
            if fixes:
                result["sanitized"] = fixes
        if ok and not result.get("soft_preferences"):
            result["soft_preferences"] = ["recent_fatigue: cello/high-piano 仅作软降权（DJ/计划偏好），不阻止创作"]
        if ok:
            obj["_source"] = (("qwen4-llama.cpp:" + QWEN4_MODEL) if use_qwen4 else ("ollama:" + OLLAMA_FALLBACK_MODEL))
            result.update(plan=obj, schema_valid=True, errors=None)
            return result
        result["errors"] = errs
    # 两次都没过校验：保留 raw，返回失败
    result.update(source=("qwen4_validation_failed" if use_qwen4 else "ollama_validation_failed"), plan=None, schema_valid=False)
    return result
