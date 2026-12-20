"""P4.1 · display_title：对外展示名独立于内部 ID / 原始标题；原始标题永远保留在数据里。"""
TRACK_TITLES = {
    "p1_5_g2b": "旧日来信",
    "p1_5_g1_31222": "午后的风",
    "p2_c": "那时还早",
    "p3_bossa": "沿街散步",
    "p3_ambient_elec": "远处的灯",
    "p3_woodwind": "林间小径",
    "p3_rhodes_jazz": "傍晚六点",
    "p0_night_shift": "深夜实验室",
    "p1_read_31220": "大陆与海洋",
}
WORK_TITLE_MAP = {
    "Glass Drift": "浮光",
    "work_5884ab8fbb": "浮光",
}


def track_display_title(track_id, title=None, planned=None, source=None):
    if track_id in TRACK_TITLES:
        return TRACK_TITLES[track_id]
    if planned and isinstance(planned, dict) and planned.get("display_title"):
        return planned["display_title"]
    return title or track_id


def work_display_title(work_id, title, source_track_id=None, meta=None):
    title = title or work_id
    meta = meta or {}
    if title in WORK_TITLE_MAP:
        return WORK_TITLE_MAP[title]
    if meta.get("display_title"):
        return meta["display_title"]
    src_disp = TRACK_TITLES.get(source_track_id)
    raw_src = meta.get("source_raw_title") or ""
    if src_disp and (title.startswith(src_disp + " ·") or (raw_src and title.startswith(raw_src)) or
                     title.endswith("· 自然续写") or title.endswith("· 新章") or "· 续写" in title or "自然续写" in title):
        return f"{src_disp} · 新章"
    return title
