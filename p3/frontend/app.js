/* MoodFM P4 formal frontend controller — same-origin real API only (no mock data, no fake timers). */
(function () {
  "use strict";

  /* ---------------- utils ---------------- */
  const $ = (id) => document.getElementById(id);
  function formatTime(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
    return `${m}:${s < 10 ? "0" : ""}${s}`;
  }
  function escapeHtml(str) {
    return String(str == null ? "" : str).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function pad(n) { return String(n).padStart(2, "0"); }
  function formatDateYMD(ts) { const d = new Date(ts); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; }
  function formatDateTimeHM(ts) { const d = new Date(ts); return `${formatDateYMD(ts)} ${pad(d.getHours())}:${pad(d.getMinutes())}`; }
  function formatShortTime(ts) {
    const d = new Date(ts), now = new Date();
    const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (ts >= startToday || startToday - ts < 86400000) return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    return `${d.getMonth() + 1}月${d.getDate()}日`;
  }
  function getRelativeDateGroup(ts) {
    const now = new Date();
    const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (ts >= startToday) return "今天";
    if (ts >= startToday - 86400000) return "昨天";
    if (ts >= startToday - 7 * 86400000) return "近7天";
    if (ts >= startToday - 30 * 86400000) return "近30天";
    return "更早";
  }
  function hashStr(s) { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return Math.abs(h); }
  const PALETTES = [["#E0A36B", "#29221D"], ["#C89B7B", "#25201D"], ["#D9A97E", "#28221D"], ["#9E8F82", "#221F1D"], ["#B98A62", "#2A211C"]];
  let _coverUid = 0;
  function generateCoverSVG(seed = 1, palette) {
    _coverUid += 1; const uid = "cg" + _coverUid;
    const pal = palette || PALETTES[Math.abs(seed) % PALETTES.length];
    const accent = pal[0], mid = pal[1];
    const cx1 = 22 + ((seed * 37) % 56), cy1 = 20 + ((seed * 23) % 56);
    const cx2 = 18 + ((seed * 53) % 64), cy2 = 24 + ((seed * 41) % 52);
    return `<svg viewBox="0 0 100 100" style="width:100%;height:100%;display:block;" xmlns="http://www.w3.org/2000/svg">
      <defs><radialGradient id="${uid}" cx="${cx1}%" cy="${cy1}%" r="74%">
        <stop offset="0%" stop-color="${accent}" stop-opacity="0.46"/><stop offset="58%" stop-color="${mid}" stop-opacity="0.90"/><stop offset="100%" stop-color="#161311" stop-opacity="1"/>
      </radialGradient></defs>
      <rect width="100" height="100" fill="url(#${uid})"/>
      <circle cx="${cx2}" cy="${cy2}" r="25" fill="none" stroke="#F3ECE1" stroke-opacity="0.08" stroke-width="0.9"/>
      <line x1="16" y1="78" x2="84" y2="78" stroke="#F3ECE1" stroke-opacity="0.09" stroke-width="0.8"/></svg>`;
  }
  function heartSVG(filled) {
    return filled
      ? `<svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>`
      : `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>`;
  }
  function dtitle(x) { return (x && (x.display_title || x.title)) || (x && x.id) || ""; }
  function toast(msg) {
    const el = $("toast"); if (!el) return;
    el.textContent = msg; el.classList.add("show");
    clearTimeout(toast._t); toast._t = setTimeout(() => el.classList.remove("show"), 3200);
  }

  /* ---------------- API ---------------- */
  async function api(path, opts) {
    opts = opts || {};
    const o = Object.assign({ method: opts.method || "GET" }, opts);
    if (o.body && typeof o.body !== "string") o.body = JSON.stringify(o.body);
    o.headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    const r = await fetch(path, o);
    const text = await r.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { raw: text }; }
    if (!r.ok) { const err = new Error(data.error || ("HTTP " + r.status)); err.status = r.status; err.data = data; throw err; }
    return data;
  }

  /* ---------------- creation mode config (server capabilities is source of truth) ---------------- */
  const MODE_FALLBACK = {
    inspiration_only: {
      key: "inspiration_only", placeholder: "给这首歌留一句话（选填）", helper: "作为这首作品的灵感记录",
      confirmText: () => "写完这首歌", detailLabel: "当时的灵感", emptyDetailText: "未填写灵感（直接写完）"
    },
    directed_creation: {
      key: "directed_creation", placeholder: "希望接下来的音乐有什么变化？", helper: "尝试将你的想法融入后续创作（实验能力）",
      confirmText: (v) => (v && v.trim() ? "按这句话写完" : "直接写完"), detailLabel: "当时的创作意图", emptyDetailText: "本次提交未填写创作意图（直接写完）"
    }
  };
  function creationNoteMode() {
    return (S.draft && S.draft.creation_note_mode) || (S.caps && S.caps.default_creation_note_mode) || "inspiration_only";
  }
  function modeCfg(mode) {
    mode = mode || creationNoteMode();
    const cap = S.caps && S.caps.creation_modes && S.caps.creation_modes[mode];
    if (cap && !cap.enabled) mode = "inspiration_only";
    return MODE_FALLBACK[mode] || MODE_FALLBACK.inspiration_only;
  }

  /* ---------------- state ---------------- */
  const S = {
    caps: null, tracks: [], trackMap: {}, works: [], worksMap: {}, pseudo: {}, jobs: [], playEvents: [], feedbacks: [], likes: [],
    current: null, currentPe: null, context: "evening_work",
    historyStack: [], historyCursor: -1,
    miniState: "idle", draft: null, submitting: false, acceptedTimer: null,
    nav: "history", spaceAOpen: true, spaceBOpen: false,
    detail: null, readyWorkId: null, failSkip: 0,
    filters: { query: "", dateRange: "全部日期", context: "全部情境" },
    postcardTarget: null, isComposingMem: false, isComposingDraft: false,
    pendingSeek: null, knownCompleted: {},
    showFirstBadge: false, gapTimer: null, gapPaused: false, gapCancelled: false, gapNext: null, gapRemain: 0, advancing: false,
    spaceAWasOpenBeforeB: true, bothOpenByUser: false, showArchived: false, radioStatus: null,
    historyTab: "history", unreadWorks: [],
  };
  const CTX = {
    evening_work: { label: "晚间工作", mood: "温暖 · 专注" }, focus: { label: "专注", mood: "专注" },
    relax: { label: "放松", mood: "松弛" }, read: { label: "阅读", mood: "安静阅读" }, sleep: { label: "睡前", mood: "睡前" },
  };
  const ctxOf = (pe) => CTX[(pe && pe.context) || "evening_work"] || CTX.evening_work;
  function normTrack(t) {
    const planned = t.planned || {};
    return {
      id: t.id, title: t.title || t.id, subtitle: planned.lead_instrument || t.genre || t.source || "音乐",
      mood_tags: (planned.mood || []).slice(0, 3) || [], duration_sec: Number(t.duration_sec || 60),
      source: t.source, file: t.file || t.file_path, liked: !!t.liked, planned,
      bpm: t.bpm != null ? t.bpm : planned.bpm, key: t.key || planned.key,
      summary: t.summary || "", pros: t.pros || "", cons: t.cons || "",
      audio_url: t.audio_url || ("/api/audio/track/" + t.id), is_work: false, seed: hashStr(t.id) % 977,
      cover_palette: PALETTES[hashStr(t.id) % PALETTES.length],
      display_title: t.display_title || t.title || t.id, original_title: t.original_title || t.title,
      never_played: t.never_played, leading_silence_sec: t.leading_silence_sec, trailing_silence_sec: t.trailing_silence_sec,
      is_new_radio: !!t.is_new_radio, source_type: t.source_type || "library",
      can_continue: !!t.can_continue, created_at: t.created_at || null,
    };
  }
  function workTrack(w) {
    return {
      id: "work:" + w.id, work_id: w.id, title: w.title || ("作品 " + w.id), subtitle: "完整作品 · 续写",
      mood_tags: ["作品"], duration_sec: Number(w.duration_sec || 60), audio_url: w.audio_url || ("/api/audio/work/" + w.id),
      is_work: true, source_track_id: w.source_track_id, liked: false, planned: {},
      display_title: w.display_title || w.title || ("作品 " + w.id), title: w.display_title || w.title || w.id,
      never_played: false, trailing_silence_sec: w.trailing_silence_sec, leading_silence_sec: w.leading_silence_sec,
      seed: hashStr(w.id) % 977, cover_palette: PALETTES[hashStr(w.id) % PALETTES.length],
    };
  }
  function normWork(w) {
    let meta = w.meta || {};
    if (!w.meta && w.meta_json) { try { meta = JSON.parse(w.meta_json); } catch (e) { meta = {}; } }
    return { id: w.id, title: w.title || w.id, display_title: w.display_title || w.title || w.id, original_title: w.original_title || w.title,
      source_track_id: w.source_track_id, job_id: w.creation_job_id || w.job_id,
      duration_sec: Number(w.duration_sec || 60), audio_url: w.audio_url || ("/api/audio/work/" + w.id),
      trigger_time_sec: Number((meta.cut_selection && meta.cut_selection.cut_sec) || (meta.render && 0) || 0),
      creation_note_mode: w.creation_note_mode || meta.creation_note_mode || "inspiration_only", meta,
      created_at: Date.parse(w.created_at) || Date.now(), file_path: w.file_path, status: w.status || "final",
      source_type: w.source_type || "unknown", archived: !!w.archived, is_liked: !!w.is_liked,
      visible_in_works: w.visible_in_works != null ? !!w.visible_in_works : (w.source_type === "user_creation"),
      user_note: w.user_note || "", original_inspiration: w.user_note || "", leading_silence_sec: w.leading_silence_sec, trailing_silence_sec: w.trailing_silence_sec,
      unread: !!w.unread, completed_at: w.completed_at || w.created_at, seen_at: w.seen_at, dismissed_at: w.dismissed_at,
      first_played_at: w.first_played_at, duplicate_of: w.duplicate_of, dedupe: w.dedupe };
  }
  function normJob(j) {
    const meta = j.meta || j.meta_json || {}; let m = meta; if (typeof meta === "string") { try { m = JSON.parse(meta); } catch (e) { m = {}; } }
    const statusMap = { queued: "排队中", running: "生成中", completed: "已完成", failed: "生成失败", cancelled: "已取消", interrupted: "已中断（待恢复）" };
    return {
      id: j.id, source_track_id: j.track_id || j.source_track_id, status: j.status,
      stage_label: statusMap[j.status] || j.status, mode: j.mode, creation_note_mode: m.creation_note_mode || "inspiration_only",
      creation_intent: j.user_note || "", trigger_time_sec: Number(m.trigger_position_sec != null ? m.trigger_position_sec : ((m.user_click_position_sec) || 0)),
      cut_sec: m.cut_sec != null ? m.cut_sec : null, fade_window_sec: m.fade_window_sec || null,
      work_id: j.result_work_id || null, output_track_id: j.result_work_id ? ("work:" + j.result_work_id) : null,
      error_raw: j.error || null, error_message: j.error_user || null, source_type: j.source_type || "unknown",
      archived: !!j.archived, display_title: j.display_title || null,
      created_at: Date.parse(j.created_at) || Date.now(), updated_at: Date.parse(j.updated_at) || Date.now(), meta: m,
    };
  }
  function normPe(r) {
    return { id: Number(r.id), track_id: r.work_id ? ("work:" + r.work_id) : r.track_id, work_id: r.work_id || null,
      position_sec: Number(r.position_sec || 0), played_at: Date.parse(r.started_at) || Date.now(),
      user_memory: r.note || "", memory_updated_at: r.note ? (Date.parse(r.ended_at || r.started_at) || Date.now()) : null,
      listened_sec: Number(r.played_sec || 0), context: r.context || "evening_work" };
  }
  function normFb(f) {
    return { id: Number(f.id), track_id: f.track_id, play_event_id: f.play_event_id != null ? Number(f.play_event_id) : null,
      kind: f.kind || f.type, position_sec: f.position_sec != null ? Number(f.position_sec) : null,
      created_at: Date.parse(f.created_at) || Date.now() };
  }
  function resolveTrack(id) {
    if (!id) return null;
    return S.trackMap[id] || S.pseudo[id] || null;
  }
  function upsertTrack(t) { const n = normTrack(t); S.trackMap[n.id] = n; S.tracks = S.tracks.filter(x => x.id !== n.id).concat([n]); return n; }
  function upsertWork(w) {
    const n = normWork(w);
    S.works = S.works.filter(x => x.id !== n.id).concat([n]);
    S.worksMap[n.id] = n;
    S.pseudo["work:" + n.id] = workTrack(n); return n;
  }
  function upsertJob(j) {
    const n = normJob(j); const i = S.jobs.findIndex(x => x.id === n.id);
    if (i >= 0) S.jobs[i] = n; else S.jobs.unshift(n); return n;
  }

  /* ---------------- audio engine (real <audio> only) ---------------- */
  const audioEl = new Audio();
  let audioTrack = null, isPlaying = false, lastProgressPost = 0, progressTimer = null;

  function hasRealAudio(track) { return !!(track && track.audio_url); }
  function loadAudio(track, startSec, autoPlay) {
    audioTrack = track;
    if (!track || !track.audio_url) { audioEl.removeAttribute("src"); audioEl.load(); isPlaying = false; return; }
    S.pendingSeek = Math.max(0, Number(startSec) || 0);
    audioEl.src = track.audio_url;
    audioEl.load();
    if (autoPlay) {
      const p = audioEl.play();
      if (p && p.catch) p.catch(() => { isPlaying = false; updatePlaybackDOM(); });
    }
  }
  audioEl.addEventListener("loadedmetadata", () => {
    if (S.pendingSeek != null && Number.isFinite(audioEl.duration)) {
      try { audioEl.currentTime = Math.min(S.pendingSeek, Math.max(0, audioEl.duration - 0.1)); } catch (e) {}
    }
    S.pendingSeek = null; updatePlaybackDOM();
  });
  audioEl.addEventListener("timeupdate", () => updatePlaybackDOM());
  audioEl.addEventListener("play", () => {
    isPlaying = true; S.failSkip = 0; S.gapPaused = false; updatePlaybackDOM();
    api("/api/playback/resume", { method: "POST", body: {} }).catch(() => {});
  });
  audioEl.addEventListener("pause", () => {
    isPlaying = false; updatePlaybackDOM();
    if (!audioEl.ended && !S.gapTimer && !S.gapPaused) api("/api/playback/pause", { method: "POST", body: {} }).catch(() => {});
  });
  audioEl.addEventListener("ended", () => { scheduleEndedGap(); });

  function cancelGap() {
    if (S.gapTimer) { clearTimeout(S.gapTimer); S.gapTimer = null; }
    S.gapCancelled = true; S.gapPaused = false; S.gapNext = null; S.gapRemain = 0;
  }
  async function scheduleEndedGap() {
    if (S.advancing || S.gapTimer || S.gapPaused) return;   // 不重复触发 ended
    isPlaying = false; updatePlaybackDOM();
    const cur = S.current;
    try { await api("/api/play", { method: "POST", body: { action: "ended", position_sec: audioEl.duration || 0, played_sec: audioEl.duration || 0 } }); } catch (e) {}
    S.gapCancelled = false;
    let peek = null;
    try { peek = await api("/api/current/peek-next"); } catch (e) { peek = null; }
    if (S.gapCancelled) return;   // 等待期间用户手动切歌/选播 → 取消原定自动切换
    S.gapNext = peek;
    const target = (S.caps && S.caps.track_gap_sec != null) ? Number(S.caps.track_gap_sec) : 2.5;
    const pt = cur && cur.trailing_silence_sec != null ? Number(cur.trailing_silence_sec) : 0.3;
    const nl = peek && peek.leading_silence_sec != null ? Number(peek.leading_silence_sec) : 0.1;
    const wait = Math.max(0, target - pt - nl);
    S.gapRemain = wait;
    if (wait <= 0.05) { advanceAfterGap(); return; }
    S.gapTimer = setTimeout(() => { S.gapTimer = null; if (!S.gapCancelled && !S.gapPaused) advanceAfterGap(); }, Math.round(wait * 1000));
    updatePlaybackDOM();
  }
  async function advanceAfterGap() {
    if (S.advancing) return;
    S.advancing = true;
    try { await nextTrack({ manual: false, postAction: false, fromGap: true }); }
    finally { S.advancing = false; S.gapNext = null; S.gapRemain = 0; }
  }
  audioEl.addEventListener("error", async () => {
    if (!audioTrack) return;
    const t = audioTrack.title;
    if (S.failSkip < 2) {
      S.failSkip += 1;
      toast(`《${t}》音频暂不可用，跳过（${S.failSkip}/2）`);
      await nextTrack({ manual: false, skipError: true });
    } else {
      S.failSkip = 0; isPlaying = false; updatePlaybackDOM();
      toast("音频服务暂不可用，请检查本地服务后重试");
    }
  });
  async function postProgress(force) {
    if (!S.currentPe) return;
    const now = Date.now();
    if (!force && now - lastProgressPost < 8000) return;
    lastProgressPost = now;
    try {
      await api("/api/play", { method: "POST", body: { action: "progress", position_sec: Math.floor(audioEl.currentTime || 0), played_sec: Math.floor(audioEl.currentTime || 0) } });
    } catch (e) {}
  }
  function exactSec() { const t = audioEl.currentTime; return Number.isFinite(t) ? Math.max(0, Math.floor(t)) : 0; }
  function getDuration() { if (audioTrack && Number.isFinite(audioEl.duration) && audioEl.duration > 0) return audioEl.duration; return S.current ? S.current.duration_sec : 0; }
  function togglePlay() {
    if (S.gapTimer) {   // 留白等待期间：暂停 → 取消原定自动切换，不会自动播放
      clearTimeout(S.gapTimer); S.gapTimer = null; S.gapPaused = true;
      if (audioEl.paused) api("/api/playback/pause", { method: "POST", body: {} }).catch(() => {});
      toast("已暂停自动切换，按播放继续下一首");
      updatePlaybackDOM(); return;
    }
    if (S.gapPaused) { S.gapPaused = false; S.gapCancelled = false; advanceAfterGap(); return; }
    if (!audioTrack) { if (S.current) playTrack(S.current.id, 0, true); return; }
    if (audioEl.paused) {
      // 首次从页面初始化的曲目点播放：也要建独立 PlayEvent；从未听过的曲目显示「初听」
      if (S.current && S.current.never_played) { S.showFirstBadge = true; updateMiniMeta(); }
      if (S.currentPe == null && S.current) {
        const startAt = Number.isFinite(audioEl.currentTime) ? audioEl.currentTime : 0;
        playTrack(S.current.id, startAt, true);
        return;
      }
      audioEl.play().catch(() => toast("请再次点击播放"));
    } else { audioEl.pause(); }
  }
  function seekAudio(sec) { if (!audioTrack) return; try { audioEl.currentTime = Math.max(0, Math.min(sec, getDuration())); } catch (e) {} updatePlaybackDOM(); }

  /* ---------------- playback flow ---------------- */
  async function playTrack(trackId, startSec, autoPlay, opts) {
    opts = opts || {};
    const track = resolveTrack(trackId);
    if (!track) { toast("曲目不存在"); return; }
    cancelGap();
    startSec = Math.max(0, Number(startSec) || 0);
    S.showFirstBadge = !opts.reusePe && !!track.never_played;   // 初听：本轮第一次播放一首此前从未听过的曲目
    // independent PlayEvent created by backend for each new playback start
    let peId = null;
    if (!opts.reusePe) {
      try {
        const r = await api("/api/play", { method: "POST", body: { action: "play_start", track_id: track.is_work ? track.source_track_id : track.id, position_sec: startSec } });
        peId = r.play_event_id;
        const pe = { id: Number(peId), track_id: track.id, work_id: track.work_id || null, position_sec: startSec, played_at: Date.now(),
          user_memory: "", memory_updated_at: null, listened_sec: 0, context: r.context || S.context };
        S.playEvents.unshift(pe); S.currentPe = Number(peId);
      } catch (e) { console.warn("play_start failed", e); }
    } else { S.currentPe = opts.reusePe; }
    // truncate forward stack & push current
    if (S.historyCursor < S.historyStack.length - 1) S.historyStack = S.historyStack.slice(0, S.historyCursor + 1);
    S.historyStack.push({ pe_id: S.currentPe, track_id: track.id });
    if (S.historyStack.length > 60) S.historyStack.shift();
    S.historyCursor = S.historyStack.length - 1;
    S.current = track;
    if (track.never_played) { track.never_played = false; if (S.trackMap[track.id]) S.trackMap[track.id].never_played = false; }
    if (track.is_work && track.work_id) { markWorkUnread(track.work_id, "played"); }
    S.failSkip = 0;
    loadAudio(track, startSec, autoPlay !== false);
    updateMiniMeta(); updatePlaybackDOM(); updateQueueHintText();
    refreshQueueHint();
    if (S.detail && S.detail.type === "play_event") renderDetail();
  }
  async function nextTrack(opts) {
    opts = opts || {};
    cancelGap();
    if (!opts.skipError && opts.postAction !== false && S.currentPe) {
      try { await api("/api/play", { method: "POST", body: { action: opts.manual ? "skip" : "complete", position_sec: exactSec(), played_sec: exactSec() } }); } catch (e) {}
    }
    try {
      const r = await api("/api/current/next", { method: "POST", body: {} });
      let track = null;
      if (r.inserted_kind === "work" && r.work) { const w = upsertWork(r.work); track = S.pseudo["work:" + w.id]; }
      else if (r.track) track = upsertTrack(r.track);
      if (!track) { toast("没有可播放的下一首"); return; }
      await playTrack(track.id, 0, true);
      await refreshQueueHint();
    } catch (e) { toast("切歌失败：" + e.message); }
  }
  async function prevTrack() {
    cancelGap();
    if (S.currentPe) { try { await api("/api/play", { method: "POST", body: { action: "skip", position_sec: exactSec(), played_sec: exactSec() } }); } catch (e) {} }
    try {
      const r = await api("/api/current/prev", { method: "POST", body: {} });
      const t = upsertTrack(r.track); await playTrack(t.id, 0, true); await refreshQueueHint();
    } catch (e) { toast(e.status === 404 ? "没有上一首" : "上一首失败：" + e.message); }
  }
  async function enqueueNextWork(workId) {
    try {
      await api("/api/play-queue/next", { method: "POST", body: { work_id: workId } });
      const w = S.worksMap[workId]; toast(`已将《${w ? dtitle(w) : workId}》加入下一首播放`); await refreshQueueHint();
    } catch (e) { toast("加入下一首失败：" + e.message); }
  }
  async function enqueueNextTrack(trackId) {
    try { await api("/api/play-queue/next", { method: "POST", body: { track_id: trackId } }); await refreshQueueHint(); toast("已加入下一首播放"); }
    catch (e) { toast("加入下一首失败：" + e.message); }
  }
  async function refreshQueueHint() {
    try {
      const r = await api("/api/play-queue"); const p = r.pending; const el = $("space-b-queue-hint"); if (!el) return;
      if (!p) { el.textContent = ""; return; }
      let title = "";
      if (p.work_id && S.pseudo["work:" + p.work_id]) title = dtitle(S.pseudo["work:" + p.work_id]);
      else if (p.track_id && S.trackMap[p.track_id]) title = dtitle(S.trackMap[p.track_id]);
      el.textContent = title ? `下一首插播：${title}` : "";
    } catch (e) {}
  }

  /* ---------------- likes / favorites / works ---------------- */
  async function toggleLike() {
    const t = S.current; if (!t) return;
    const tid = t.is_work ? t.source_track_id : t.id;
    const cur = S.trackMap[tid] ? !!S.trackMap[tid].liked : false;
    const liked = !cur;
    try {
      await api("/api/like", { method: "POST", body: { track_id: tid, liked, play_event_id: S.currentPe, position_sec: exactSec() } });
      if (S.trackMap[tid]) S.trackMap[tid].liked = liked;
      await refreshFavorites();
      updateMiniMeta(); updatePlaybackDOM(); updateSidebarCounts();
      if (S.spaceBOpen && S.nav === "favorites") renderMain();
      toast(liked ? "已收藏这一刻" : "已取消喜欢");
    } catch (e) { toast("收藏失败：" + e.message); }
  }
  async function refreshFavorites() {
    try {
      const [fav, fb] = await Promise.all([api("/api/favorites"), api("/api/feedback")]);
      (fav.favorites || []).forEach(f => { if (S.trackMap[f.id]) S.trackMap[f.id].liked = true; });
      S.likes = (fb.feedback || []).map(normFb).filter(x => x.kind === "like");
      S.feedbacks = (fb.feedback || []).map(normFb);
    } catch (e) {}
  }
  function latestLikeFor(trackId) { return S.likes.find(l => l.track_id === trackId) || null; }
  async function playSimilar(trk, pe) {
    try {
      const body = { track_id: trk.is_work ? trk.source_track_id : trk.id, apply: false };
      if (pe && pe.id) body.play_event_id = pe.id;
      const r = await api("/api/similar-session", { method: "POST", body });
      const t = upsertTrack(r.track);
      toast(`已为你选播相似曲目：${t.title}`);
      await playTrack(t.id, 0, true);
    } catch (e) { toast("再听这样的音乐失败：" + e.message); }
  }
  async function refreshWorks() {
    try {
      const r = await api("/api/works");
      const ids = new Set();
      (r.works || []).forEach(w => { const n = upsertWork(w); ids.add(n.id); });
      S.works = S.works.filter(w => ids.has(w.id));
      S.unreadWorks = S.works.filter(w => w.unread && !w.archived && w.source_type === "user_creation").sort((a, b) => b.created_at - a.created_at);
      if (S.readyWorkId && !S.unreadWorks.some(w => w.id === S.readyWorkId)) S.readyWorkId = null;
      updateReadyStrip();
    } catch (e) {}
  }
  async function refreshJobs(opts) {
    opts = opts || {};
    try {
      const r = await api("/api/jobs");
      const prevCompleted = new Set(S.jobs.filter(j => j.status === "completed" && j.work_id).map(j => j.id));
      const jobs = (r.jobs || []).map(normJob);
      S.jobs = jobs;
      let newlyDone = null;
      jobs.forEach(j => {
        if (j.status === "completed") {
          if (!opts.initial && !prevCompleted.has(j.id) && j.work_id && !S.knownCompleted[j.id]) newlyDone = j;
          S.knownCompleted[j.id] = true;
        }
      });
      const hadWork = S.works.length;
      await refreshWorks();
      if (newlyDone) {
        const w = S.worksMap[newlyDone.work_id];
        if (w) { toast(`《${dtitle(w)}》已完成，可在下方选择现在听或稍后`); }
        if (w && w.unread) { S.readyWorkId = w.id; }
        refreshWorks();
      }
      if (!opts.quiet) {
        updateSidebarCounts();
        if (S.spaceBOpen && S.nav === "works" && document.activeElement?.id !== "detail-mem-input") renderMain();
        if (S.detail && S.detail.type === "work") renderDetail();
      }
      // one-shot refresh works list when new works appear
      if (S.works.length !== hadWork && S.spaceBOpen && S.nav === "works" && !document.hidden) renderMain();
      refreshJobs._n = (refreshJobs._n || 0) + 1;
      if (opts.radio || refreshJobs._n % 4 === 0) {
        try { S.radioStatus = await api("/api/radio/status");
          if (S.spaceBOpen && S.nav === "works" && !document.hidden && document.activeElement?.id !== "detail-mem-input") renderMain();
        } catch (e) {}
      }
    } catch (e) {}
  }
  async function cancelJob(jobId) {
    try { await api("/api/jobs/" + jobId + "/cancel", { method: "POST", body: {} }); toast("已取消创作任务"); await refreshJobs(); }
    catch (e) { toast("取消失败：" + e.message); }
  }
  async function resumeJob(jobId) {
    try {
      const r = await api("/api/jobs/" + jobId + "/resume", { method: "POST", body: {} });
      toast(r.message_user || (r.resume_mode === "already_completed" ? "已有对应的成功作品，未重复生成" : "已按当前版本重新排队"));
      await refreshJobs();
      if (r.resume_mode === "already_completed" && r.duplicate_work_id) {
        const w = S.worksMap[r.duplicate_work_id];
        if (w) { S.detail = { type: "work", work_id: w.id }; if (S.spaceBOpen) renderDetail(); }
      }
    } catch (e) { toast("重试暂时没有成功，请稍后再试"); }
  }
  async function updateWorkMemory(peId, val) {
    try {
      await api("/api/play-events/" + peId + "/note", { method: "POST", body: { note: val } });
      const pe = S.playEvents.find(p => p.id === Number(peId));
      if (pe) { pe.user_memory = val; pe.memory_updated_at = Date.now(); }
      const st = $("detail-mem-status"); if (st) st.textContent = "已保存";
    } catch (e) { const st = $("detail-mem-status"); if (st) st.textContent = "保存失败"; }
  }

  /* ---------------- creation draft (fixed-height in-place; no job before confirm) ---------------- */
  function persistDraft() {
    try { if (S.draft) localStorage.setItem("moodfm_p4_draft", JSON.stringify(S.draft)); else localStorage.removeItem("moodfm_p4_draft"); } catch (e) {}
  }
  function loadDraft() {
    try { const raw = localStorage.getItem("moodfm_p4_draft"); if (raw) S.draft = JSON.parse(raw); } catch (e) { S.draft = null; }
    if (S.draft && S.draft.idempotency_key) S.miniState = "draft";
  }
  function openCreationDraft() {
    if (!S.current) { toast("请先播放一首音乐"); return; }
    if (S.miniState !== "idle") return;
    const pe = S.currentPe;
    S.draft = {
      source_track_id: S.current.is_work ? S.current.source_track_id : S.current.id,
      source_track_title: S.current.title,
      play_event_id: pe || null, trigger_time_sec: exactSec(),
      play_position_sec: exactSec(), creation_intent: "",
      creation_note_mode: (S.caps && S.caps.default_creation_note_mode) || "inspiration_only",
      idempotency_key: "idem_" + Date.now() + "_" + Math.random().toString(36).slice(2, 9),
      cut_sec: null,
    };
    S.miniState = "draft"; persistDraft();
    const input = $("draft-intent-input"); input.value = "";
    syncDraftDOM(); input.focus();
  }
  function cancelDraft() {
    if (S.submitting) return;
    S.draft = null; persistDraft(); S.miniState = "idle"; syncDraftDOM();
  }
  function syncDraftDOM() {
    const idle = $("mini-idle-row"), draftRow = $("mini-draft-row"), acc = $("mini-accepted-row");
    const compose = $("mini-compose-btn"), actions = $("mini-draft-actions"), confirmBtn = $("mini-draft-confirm-btn"), cancelBtn = $("mini-draft-cancel-btn");
    const input = $("draft-intent-input");
    idle.classList.toggle("hidden", S.miniState !== "idle");
    draftRow.classList.toggle("hidden", S.miniState !== "draft" && S.miniState !== "submitting");
    acc.classList.toggle("hidden", S.miniState !== "accepted_toast");
    compose.classList.toggle("hidden", S.miniState !== "idle");
    actions.classList.toggle("hidden", S.miniState !== "draft" && S.miniState !== "submitting");
    if (S.draft && (S.miniState === "draft" || S.miniState === "submitting")) {
      const cfg = modeCfg(S.draft.creation_note_mode);
      $("mini-draft-title").textContent = `写完《${S.draft.source_track_title}》`;
      $("mini-draft-time").textContent = `记下于 ${formatTime(S.draft.trigger_time_sec)}`;
      $("mini-draft-helper").textContent = cfg.helper;
      input.placeholder = cfg.placeholder;
      if (document.activeElement !== input && input.value !== (S.draft.creation_intent || "")) input.value = S.draft.creation_intent || "";
      confirmBtn.disabled = S.miniState === "submitting"; cancelBtn.disabled = S.miniState === "submitting";
      confirmBtn.textContent = S.miniState === "submitting" ? "提交中..." : cfg.confirmText(S.draft.creation_intent);
    }
  }
  async function confirmDraft() {
    if (S.miniState !== "draft" || !S.draft || S.submitting) return;
    const input = $("draft-intent-input");
    S.draft.creation_intent = input.value.trim();
    persistDraft();
    S.submitting = true; S.miniState = "submitting"; syncDraftDOM();
    const payload = {
      mode: "continue_real", track_id: S.draft.source_track_id, position_sec: S.draft.trigger_time_sec,
      note: S.draft.creation_intent, creation_note_mode: S.draft.creation_note_mode,
      idempotency_key: S.draft.idempotency_key,
    };
    if (S.draft.play_event_id) payload.play_event_id = S.draft.play_event_id;
    try {
      const r = await api("/api/write-song", { method: "POST", body: payload });
      upsertJob(r.job);
      S.draft = null; persistDraft(); S.submitting = false;
      S.miniState = "accepted_toast"; syncDraftDOM();
      clearTimeout(S.acceptedTimer);
      S.acceptedTimer = setTimeout(() => { if (S.miniState === "accepted_toast") { S.miniState = "idle"; syncDraftDOM(); } }, 2200);
      updateSidebarCounts(); refreshJobs({ quiet: false });
    } catch (e) {
      // 服务异常：保留草稿与留言、复用同一 idempotency_key，可重试
      S.submitting = false; S.miniState = "draft"; syncDraftDOM();
      toast("提交失败：" + e.message + "（草稿已保留，可重试）");
    }
  }

  /* ---------------- DOM updaters ---------------- */
  function updateMiniMeta() {
    const t = S.current; if (!t) return;
    const like = S.trackMap[t.id] ? !!S.trackMap[t.id].liked : false;
    const ctx = CTX[S.context] || CTX.evening_work;
    const mood = $("menubar-mood"); if (mood) mood.textContent = `电台 · ${ctx.label}`;
    $("mini-cover").innerHTML = generateCoverSVG(t.seed, t.cover_palette);
    $("mini-subtitle").textContent = `${(t.mood_tags || []).join(" · ") || ctx.mood}${t.subtitle ? " · " + t.subtitle : ""}`;
    const titleEl = $("mini-title"); titleEl.textContent = dtitle(t);
    let badge = document.getElementById("mini-first-badge");
    if (!badge) {
      badge = document.createElement("span"); badge.id = "mini-first-badge";
      badge.style.cssText = "margin-left:6px;padding:1px 5px;border-radius:5px;font-size:10px;color:#ffd9a8;background:rgba(224,163,107,0.16);border:1px solid rgba(224,163,107,0.35);vertical-align:middle;";
      badge.textContent = "初听";
      titleEl.insertAdjacentElement("afterend", badge);
    }
    badge.style.display = S.showFirstBadge ? "inline-block" : "none";
    $("restore-pill-text").textContent = `${dtitle(t)} · MoodFM`;
    const likeBtn = $("mini-like-btn"); likeBtn.classList.toggle("liked", like); likeBtn.innerHTML = heartSVG(like);
    $("mini-prev-btn").disabled = false;
    $("space-cover").innerHTML = generateCoverSVG(t.seed, t.cover_palette);
    $("space-title").textContent = dtitle(t);
  }
  function updatePlaybackDOM() {
    const t = S.current, has = hasRealAudio(t), cur = has ? (Number.isFinite(audioEl.currentTime) ? audioEl.currentTime : 0) : 0, dur = getDuration();
    const pct = dur > 0 ? Math.min(100, cur / dur * 100) : 0;
    const wave = $("menubar-wave-btn"); if (wave) wave.classList.toggle("is-playing", isPlaying);
    const playSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>`;
    const pauseSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M6 19h4V5H6v14zm8-14v14h4V5h-4z"/></svg>`;
    const mp = $("mini-play-btn"), sp = $("space-play-btn");
    if (mp) mp.innerHTML = isPlaying ? pauseSvg : playSvg;
    if (sp) sp.innerHTML = isPlaying ? pauseSvg : playSvg;
    $("mini-seek").classList.toggle("disabled", !has);
    $("mini-seek-fill").style.width = pct + "%";
    $("mini-now").textContent = formatTime(cur); $("mini-dur").textContent = formatTime(dur);
    $("space-seek-fill").style.width = pct + "%";
    $("space-now").textContent = formatTime(cur); $("space-dur").textContent = formatTime(dur);
    const st = $("mini-audio-status");
    if (st) st.textContent = !t ? "" : (S.gapTimer ? `留白中 · ${S.gapRemain.toFixed(1)}s 后下一首` : (S.gapPaused ? "已暂停自动切换 · 按播放继续" : (has ? (isPlaying ? "正在播放" : "已暂停") : "音频不可用")));
    const trackId = t ? (t.is_work ? t.source_track_id : t.id) : null;
    const like = trackId ? latestLikeFor(trackId) : null;
    const tick = $("mini-like-tick");
    if (like && dur > 0 && like.position_sec != null) { tick.style.left = Math.min(98, (like.position_sec / dur) * 100) + "%"; tick.classList.remove("hidden"); }
    else tick.classList.add("hidden");
    postProgress(false);
  }
  function updateSidebarCounts() {
    const hc = $("nav-history-count"), fc = $("nav-fav-count"), dot = $("nav-works-dot");
    if (hc) hc.textContent = S.playEvents.length || "";
    if (fc) fc.textContent = S.likes.length || "";
    const activeJobs = S.jobs.some(j => ["queued", "running", "interrupted"].includes(j.status));
    if (dot) dot.classList.toggle("hidden", !(activeJobs || ((S.unreadWorks || []).length > 0)));
  }
  function currentReadyWork() {
    if (S.readyWorkId && S.worksMap[S.readyWorkId]) return S.worksMap[S.readyWorkId];
    return S.unreadWorks && S.unreadWorks.length ? S.unreadWorks[0] : null;
  }
  function updateReadyStrip() {
    const strip = $("mini-ready-strip"); if (!strip) return;
    const w = currentReadyWork();
    const qb = $("mini-ready-queue-btn"), vb = $("mini-ready-view-btn"), db = $("mini-ready-dismiss-btn");
    if (qb) qb.textContent = "下一首播"; if (vb) vb.textContent = "现在听"; if (db) db.textContent = "稍后";
    if (w) { $("mini-ready-text").textContent = `《${dtitle(w)}》已完成`; strip.classList.remove("hidden"); }
    else strip.classList.add("hidden");
    // 菜单栏与我的作品：未读完成作品的低存在感标记（持久、不抢焦点）
    const n = (S.unreadWorks || []).length;
    let dot = document.getElementById("menubar-unread-dot");
    if (!dot) {
      dot = document.createElement("span"); dot.id = "menubar-unread-dot";
      dot.style.cssText = "margin-left:8px;font-size:11px;color:#ffd9a8;cursor:pointer;";
      const sb = document.getElementById("menubar-spaceb-btn");
      if (sb && sb.parentElement) sb.parentElement.insertBefore(dot, sb.nextSibling);
    }
    dot.textContent = n ? `● 新作品 ${n}` : "";
    dot.style.display = n ? "inline" : "none";
    const navDot = $("nav-works-dot"); if (navDot) navDot.classList.toggle("hidden", !(n || S.jobs.some(j => ["queued","running","interrupted"].includes(j.status))));
  }
  async function markWorkUnread(workId, action) {
    try { await api("/api/works/" + workId + "/mark", { method: "POST", body: { action } }); } catch (e) {}
    if (S.readyWorkId === workId) S.readyWorkId = null;
    await refreshWorks(); updateReadyStrip(); updateSidebarCounts();
    if (S.spaceBOpen && S.nav === "works") renderMain();
  }
  function openSpaceB() {
    if (!S.spaceBOpen) {
      S.spaceAWasOpenBeforeB = S.spaceAOpen;
      S.bothOpenByUser = false;
      S.spaceAOpen = false;   // 打开私人音乐空间时自动收起 Mini Player，记住此前状态
    }
    S.spaceBOpen = true;
    syncVisibility(); renderMain();
  }
  function closeSpaceB() {
    S.spaceBOpen = false;
    if (S.spaceAWasOpenBeforeB && !S.bothOpenByUser) S.spaceAOpen = true;  // 恢复打开前状态；用户主动要求并存时保持
    syncVisibility();
  }
  function syncVisibility() {
    $("space-a").classList.toggle("hidden", !S.spaceAOpen);
    $("restore-mini-pill").classList.toggle("hidden", S.spaceAOpen);
    $("space-b").classList.toggle("hidden", !S.spaceBOpen);
  }
  function syncNav() { document.querySelectorAll(".nav-item").forEach(b => b.classList.toggle("active", b.dataset.nav === S.nav)); }

  /* ---------------- views ---------------- */
  function renderMain() {
    const vp = $("main-viewport"); if (!vp) return; if (document.hidden) return; const top = vp.scrollTop;
    if (S.nav === "history") renderHistory(vp);
    else if (S.nav === "favorites") renderFavorites(vp);
    else renderWorks(vp);
    vp.scrollTop = top;
  }
  function bindHistTabs(vp) {
    vp.querySelectorAll("[data-hist-tab]").forEach(b => b.addEventListener("click", () => { S.historyTab = b.dataset.histTab; renderHistory(vp); }));
  }
  async function toggleLikeForTrack(trackId) {
    const t = S.trackMap[trackId]; if (!t) return;
    try {
      await api("/api/like", { method: "POST", body: { track_id: trackId, liked: !t.liked } });
      t.liked = !t.liked; await refreshFavorites(); if (S.current && S.current.id === trackId) updateMiniMeta();
      toast(t.liked ? "已喜欢" : "已取消喜欢");
      if (S.spaceBOpen) renderMain();
    } catch (e) { toast("操作失败，请稍后再试"); }
  }
  function startDraftForTrack(track) {
    if (!track) return;
    S.draft = { source_track_id: track.id, source_track_title: dtitle(track), play_event_id: null,
      trigger_time_sec: 0, play_position_sec: 0, creation_intent: "",
      creation_note_mode: (S.caps && S.caps.default_creation_note_mode) || "inspiration_only",
      idempotency_key: "idem_" + Date.now() + "_" + Math.random().toString(36).slice(2, 9), cut_sec: null };
    S.miniState = "draft"; S.spaceAOpen = true; persistDraft(); syncVisibility(); syncDraftDOM();
    const inp = $("draft-intent-input"); if (inp) { inp.value = ""; inp.focus(); }
  }
  function renderNewMusic(vp, tabs) {
    const list = S.tracks.filter(t => t.is_new_radio).sort((a, b) => (String(b.created_at || "")).localeCompare(String(a.created_at || "")));
    vp.innerHTML = tabs + `<div class="view-header"><h2 class="view-title">为你新写</h2><p class="view-desc">电台自动补充的新曲，先听为快。</p></div>
      <div style="display:flex;flex-direction:column;gap:12px;">
        ${list.map(t => {
          const liked = !!(S.trackMap[t.id] && S.trackMap[t.id].liked);
          return `<div class="card" data-new-track="${t.id}">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
              <div style="display:flex;align-items:center;gap:12px;min-width:0;">
                <div style="width:44px;height:44px;border-radius:9px;overflow:hidden;flex-shrink:0;">${generateCoverSVG(t.seed, t.cover_palette)}</div>
                <div style="min-width:0;"><div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                  <span class="serif" style="font-size:15px;">${escapeHtml(dtitle(t))}</span>
                  ${t.never_played ? '<span class="tag-amber">初听</span>' : ''}</div>
                  <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px;">${escapeHtml((t.mood_tags || []).join(" · "))}${t.subtitle ? " · " + escapeHtml(t.subtitle) : ""} · ${formatTime(t.duration_sec)}</div></div>
              </div>
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <button class="btn-amber" data-new-play="${t.id}">立即播放</button>
                <button class="btn-soft" data-new-queue="${t.id}">下一首播放</button>
                <button class="btn-soft" data-new-like="${t.id}">${liked ? "已喜欢" : "喜欢"}</button>
                ${t.can_continue ? `<button class="btn-soft" data-new-continue="${t.id}">写完这首歌</button>` : ""}
              </div>
            </div></div>`;
        }).join("") || `<div style="padding:24px 0;text-align:center;color:var(--text-muted);">暂时没有新的电台曲目</div>`}
      </div>`;
    bindHistTabs(vp);
    vp.querySelectorAll("[data-new-play]").forEach(b => b.addEventListener("click", () => playTrack(b.dataset.newPlay, 0, true)));
    vp.querySelectorAll("[data-new-queue]").forEach(b => b.addEventListener("click", async () => { await api("/api/play-queue/next", { method: "POST", body: { track_id: b.dataset.newQueue } }).catch(() => {}); await refreshQueueHint(); toast("已加入下一首播放"); }));
    vp.querySelectorAll("[data-new-like]").forEach(b => b.addEventListener("click", () => toggleLikeForTrack(b.dataset.newLike)));
    vp.querySelectorAll("[data-new-continue]").forEach(b => b.addEventListener("click", () => startDraftForTrack(S.trackMap[b.dataset.newContinue])));
  }

  function renderHistory(vp) {
    const tabs = `<div style="display:flex;gap:8px;margin-bottom:10px;">
        <button class="btn-${S.historyTab === "history" ? "amber" : "soft"}" data-hist-tab="history">最近听过</button>
        <button class="btn-${S.historyTab === "new" ? "amber" : "soft"}" data-hist-tab="new">为你新写${S.tracks.filter(t => t.is_new_radio).length ? " · " + S.tracks.filter(t => t.is_new_radio).length : ""}</button>
      </div>`;
    if (S.historyTab === "new") { renderNewMusic(vp, tabs); return; }
    const q = S.filters.query.trim().toLowerCase();
    const now = Date.now(), startToday = new Date(new Date().getFullYear(), new Date().getMonth(), new Date().getDate()).getTime();
    const filtered = S.playEvents.filter(pe => {
      const trk = resolveTrack(pe.track_id); if (!trk) return false;
      if (S.filters.dateRange === "今天" && pe.played_at < startToday) return false;
      if (S.filters.dateRange === "近7天" && pe.played_at < now - 7 * 86400000) return false;
      if (S.filters.dateRange === "近30天" && pe.played_at < now - 30 * 86400000) return false;
      const ctx = ctxOf(pe);
      if (S.filters.context !== "全部情境" && ctx.label !== S.filters.context) return false;
      if (q) { const hay = `${dtitle(trk)} ${trk.title || ""} ${pe.user_memory || ""} ${ctx.label}`.toLowerCase(); if (!hay.includes(q)) return false; }
      return true;
    });
    const groups = ["今天", "昨天", "近7天", "近30天", "更早"];
    let list = "";
    groups.forEach(g => {
      const items = filtered.filter(pe => getRelativeDateGroup(pe.played_at) === g); if (!items.length) return;
      list += `<div class="date-group"><div class="date-sticky">${g} · ${items.length}</div>` + items.map(pe => {
        const trk = resolveTrack(pe.track_id); const ctx = ctxOf(pe);
        const sel = S.detail && S.detail.type === "play_event" && S.detail.play_event_id === pe.id;
        const isCur = S.current && S.current.id === trk.id;
        return `<div class="timeline-row ${sel ? "selected" : ""}" data-open-pe="${pe.id}" data-track-id="${escapeHtml(trk.id)}">
          <div class="row-main"><span class="row-time tabular">${formatShortTime(pe.played_at)}</span>
            <div class="row-title-wrap"><div class="row-title-line">
              <span class="row-title truncate ${isCur ? "playing" : ""}">${escapeHtml(dtitle(trk))}</span>
              <span class="tag-muted">${escapeHtml(ctx.label)}</span>
              ${trk.is_work ? '<span class="tag-amber">完整作品</span>' : ""}
            </div>
            ${pe.user_memory ? `<div class="row-memory-preview truncate">“${escapeHtml(pe.user_memory)}”</div>` : ""}</div>
          </div>
          <div class="row-actions"><button class="btn-soft" style="padding:4px 9px;font-size:11.5px;" data-row-play="${escapeHtml(trk.id)}">播放</button></div>
        </div>`;
      }).join("") + `</div>`;
    });
    vp.innerHTML = tabs + `<div class="view-header"><h2 class="view-title">最近听过</h2><p class="view-desc">每一次聆听拥有独立的时间、情境与个人记忆。</p></div>
      <div class="filter-bar"><div class="filter-row">
        <input id="hist-search-input" class="search-input" type="text" value="${escapeHtml(S.filters.query)}" placeholder="搜索曲名、个人记忆或情境..." />
        <select id="hist-date-select" class="select-input">${["全部日期", "今天", "近7天", "近30天"].map(d => `<option value="${d}" ${S.filters.dateRange === d ? "selected" : ""}>${d}</option>`).join("")}</select>
        <select id="hist-ctx-select" class="select-input">${["全部情境", ...Object.values(CTX).map(c => c.label)].map(c => `<option value="${c}" ${S.filters.context === c ? "selected" : ""}>${c}</option>`).join("")}</select>
      </div></div>
      ${list || `<div style="padding:40px 0;text-align:center;color:var(--text-muted);">还没有聆听记录</div>`}`;
    bindHistTabs(vp);
    const si = $("hist-search-input");
    si.addEventListener("input", e => { S.filters.query = e.target.value; const pos = e.target.selectionStart; renderHistory(vp); const el = $("hist-search-input"); el.focus(); el.setSelectionRange(pos, pos); });
    $("hist-date-select").addEventListener("change", e => { S.filters.dateRange = e.target.value; renderHistory(vp); });
    $("hist-ctx-select").addEventListener("change", e => { S.filters.context = e.target.value; renderHistory(vp); });
    vp.querySelectorAll("[data-open-pe]").forEach(row => row.addEventListener("click", e => { if (e.target.closest("button")) return; S.detail = { type: "play_event", play_event_id: Number(row.dataset.openPe), track_id: row.dataset.trackId }; renderDetail(); }));
    vp.querySelectorAll("[data-row-play]").forEach(b => b.addEventListener("click", () => playTrack(b.dataset.rowPlay, 0, true)));
  }
  function renderFavorites(vp) {
    const items = S.likes.slice().sort((a, b) => b.created_at - a.created_at);
    vp.innerHTML = `<div class="view-header"><h2 class="view-title">我的喜欢</h2><p class="view-desc">精准记录心动的时刻（支持 0:00），随时回到那一秒。</p></div>
      <div style="display:flex;flex-direction:column;gap:12px;">${items.map(fb => {
        const trk = resolveTrack(fb.track_id); if (!trk) return "";
        return `<div class="card" style="cursor:pointer;" data-fav-detail="${escapeHtml(trk.id)}" data-fav-pe="${fb.play_event_id || ""}">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <div style="display:flex;align-items:center;gap:12px;min-width:0;">
              <div style="width:44px;height:44px;border-radius:9px;overflow:hidden;flex-shrink:0;">${generateCoverSVG(trk.seed, trk.cover_palette)}</div>
              <div style="min-width:0;"><div style="display:flex;align-items:center;gap:8px;">
                <span class="serif" style="font-size:15px;">${escapeHtml(dtitle(trk))}</span>
                <span class="tabular" style="font-size:11px;color:var(--accent-heart);background:var(--accent-heart-soft);padding:1px 7px;border-radius:99px;">心动于 ${formatTime(fb.position_sec || 0)}</span></div>
                <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px;">${escapeHtml((trk.mood_tags || []).join(" · "))} · ${escapeHtml(trk.subtitle || "")}</div></div>
            </div>
            <div style="display:flex;align-items:center;gap:8px;">
              <button class="btn-amber tabular" data-jump-track="${escapeHtml(trk.id)}" data-jump-sec="${fb.position_sec || 0}">回到当时</button>
              <button class="btn-soft" data-similar-track="${escapeHtml(trk.id)}" data-similar-pe="${fb.play_event_id || ""}">再听这样的音乐</button>
            </div>
          </div></div>`;
      }).join("") || `<div style="padding:40px 0;text-align:center;color:var(--text-muted);">还没有收藏的曲目</div>`}</div>`;
    vp.querySelectorAll("[data-fav-detail]").forEach(card => card.addEventListener("click", e => { if (e.target.closest("button")) return; S.detail = { type: "play_event", track_id: card.dataset.favDetail, play_event_id: Number(card.dataset.favPe) || null }; renderDetail(); }));
    vp.querySelectorAll("[data-jump-track]").forEach(b => b.addEventListener("click", () => playTrack(b.dataset.jumpTrack, Number(b.dataset.jumpSec), true)));
    vp.querySelectorAll("[data-similar-track]").forEach(b => b.addEventListener("click", () => { const t = resolveTrack(b.dataset.similarTrack); const pe = S.playEvents.find(p => p.id === Number(b.dataset.similarPe)); playSimilar(t, pe); }));
  }
  function renderWorks(vp) {
    const visibleJobs = S.jobs.filter(j => !j.archived && (j.source_type === "user_creation" || j.source_type === "unknown") && ["queued", "running", "failed", "interrupted"].includes(j.status));
    const archivedJobs = S.jobs.filter(j => j.archived || ["experiment", "system_test", "radio_fill"].includes(j.source_type));
    const works = S.works.filter(w => w.visible_in_works && !w.archived && w.source_type !== "radio_fill").sort((a, b) => b.created_at - a.created_at);
    const execWorks = S.works.filter(w => w.archived || w.source_type === "experiment").sort((a, b) => b.created_at - a.created_at);
    const rs = S.radioStatus || {};
    const gen = rs.generation || {}; const ni = rs.new_inventory || {}; const fi = rs.fresh_radio_inventory || {};
    const hist = (gen.history || []).slice(0, 5);
    vp.innerHTML = `<div class="view-header"><h2 class="view-title">我的作品</h2><p class="view-desc">你主动完成的作品与任务。</p></div>
      <div style="display:flex;flex-direction:column;gap:14px;">
        ${visibleJobs.map(j => {
          const src = resolveTrack(j.source_track_id); const canCancel = ["queued", "running"].includes(j.status);
          const canResume = ["interrupted", "failed"].includes(j.status);
          return `<div class="card"><div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
            <div style="min-width:0;flex:1;"><div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <span class="serif" style="font-size:15px;">写完《${escapeHtml(src ? dtitle(src) : j.source_track_id)}》</span>
              <span class="${canCancel ? "tag-amber" : "tag-muted"}" data-job-stage="${j.id}">${escapeHtml(j.stage_label)}</span></div>
              <div style="font-size:11.5px;color:var(--text-muted);margin-top:4px;">记下于 ${formatTime(j.trigger_time_sec)} · ${formatDateTimeHM(j.created_at)}${j.creation_intent ? ` · 灵感：“${escapeHtml(j.creation_intent)}”` : ""}</div>
              ${j.error_message ? `<div style="font-size:11.5px;color:var(--danger-soft);margin-top:3px;">${escapeHtml(j.error_message)}</div>` : ""}</div>
            <div style="display:flex;gap:8px;">${canResume ? `<button class="btn-amber" data-resume-job="${j.id}">${j.status === "failed" ? "重试" : "恢复任务"}</button>` : ""}${canCancel ? `<button class="btn-soft" data-cancel-job="${j.id}">取消任务</button>` : ""}</div>
          </div></div>`;
        }).join("")}
        ${works.map(w => {
          const src = resolveTrack(w.source_track_id); const sel = S.detail && S.detail.type === "work" && S.detail.work_id === w.id;
          const likedTag = w.unread ? '<span class="tag-amber">新完成</span>' : (w.source_type !== "user_creation" ? '<span class="tag-amber">喜欢</span>' : '');
          return `<div class="card ${sel ? "selected" : ""}" style="cursor:pointer;" data-open-work="${w.id}">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
              <div style="min-width:0;flex:1;"><div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <span class="serif" style="font-size:16px;">${escapeHtml(dtitle(w))}</span>${likedTag}</div>
                <div style="font-size:11.5px;color:var(--text-muted);margin-top:3px;">源自《${escapeHtml(src ? dtitle(src) : w.source_track_id)}》 ${formatTime(w.trigger_time_sec)} · ${formatDateYMD(w.created_at)} · ${formatTime(w.duration_sec)}</div>
              </div>
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <button class="btn-amber" data-play-work="${w.id}">播放</button>
                <button class="btn-amber" data-queue-work="${w.id}">下一首播放</button>
                <button class="btn-soft" data-open-work-btn="${w.id}">查看详情</button>
                <button class="btn-soft" data-postcard-work="${w.id}">音乐明信片</button>
              </div>
            </div></div>`;
        }).join("") || `<div style="padding:16px 0;text-align:center;color:var(--text-muted);">还没有主动创作的作品</div>`}
      </div>
      <div class="card" style="margin-top:16px;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <div><span class="serif" style="font-size:14px;">电台自动补充</span>
            <span class="tag-${rs.auto_radio_fill ? "amber" : "muted"}" style="margin-left:6px;">${rs.auto_radio_fill ? "已开启" : "已关闭"}</span></div>
          <div><button class="btn-soft" id="radio-open-new-btn">去听新写的歌</button>
          <button class="btn-soft" id="radio-toggle-btn">${rs.auto_radio_fill ? "关闭自动补充" : "开启自动补充"}</button></div>
        </div>
        <div style="font-size:11.5px;color:var(--text-muted);margin-top:8px;">最近生成：</div>
        <div style="display:flex;flex-direction:column;gap:6px;margin-top:6px;">
          ${hist.filter(h => h.radio_track_id || h.work_id).map(h => {
            const tid = h.radio_track_id || h.work_id; const tr = S.trackMap[tid];
            const statusTxt = h.status === "completed" ? "已完成" : (h.status === "failed" ? "未完成" : "生成中");
            return `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
              <span style="font-size:12.5px;color:var(--text-secondary);">${escapeHtml(h.display_title || (tr ? dtitle(tr) : h.plan_id || "新曲"))}</span>
              <span>${h.status === "completed" && tr ? `<button class="btn-soft" data-radio-play="${tid}">播放</button><button class="btn-soft" data-radio-queue="${tid}">下一首</button>` : `<span class="tag-muted">${statusTxt}</span>`}</span></div>`;
          }).join("") || `<span style="font-size:12px;color:var(--text-muted);">暂无</span>`}
        </div>
        <details style="margin-top:8px;"><summary style="cursor:pointer;font-size:11.5px;color:var(--text-muted);">开发详情</summary>
          <div style="font-size:11px;color:var(--text-muted);margin-top:6px;line-height:1.7;">总曲库 ${rs.library ? rs.library.count : "—"} 首 · 全新待听 ${fi.count != null ? fi.count : "—"} · 本轮已生成 ${gen.round_generated != null ? gen.round_generated : "—"}/${gen.round_max != null ? gen.round_max : 3} · 从未听过 ${ni.count != null ? ni.count : "—"}</div>
        </details>
      </div>
      <details style="margin-top:10px;" ${S.showArchived ? "open" : ""}>
        <summary style="cursor:pointer;font-size:12px;color:var(--text-muted);">开发详情（历史任务与归档，可恢复）</summary>
        <div style="display:flex;flex-direction:column;gap:8px;margin-top:10px;">
          ${archivedJobs.slice(0, 12).map(j => `<div class="card" style="padding:10px 12px;"><div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
            <div style="font-size:12px;color:var(--text-secondary);">${escapeHtml(j.display_title || j.source_track_id)} · ${escapeHtml(j.stage_label)} · ${formatDateTimeHM(j.created_at)} · ${escapeHtml(j.source_type)}</div>
            <button class="btn-soft" data-restore-job="${j.id}">恢复显示</button></div></div>`).join("") || `<div style="font-size:12px;color:var(--text-muted);">暂无归档记录</div>`}
          ${execWorks.slice(0, 8).map(w => `<div class="card" style="padding:10px 12px;"><div style="font-size:12px;color:var(--text-secondary);">归档作品：${escapeHtml(dtitle(w))} · ${formatDateYMD(w.created_at)} · ${escapeHtml(w.source_type)}</div></div>`).join("")}
        </div>
      </details>`;
    vp.querySelectorAll("[data-cancel-job]").forEach(b => b.addEventListener("click", () => cancelJob(b.dataset.cancelJob)));
    vp.querySelectorAll("[data-resume-job]").forEach(b => b.addEventListener("click", () => resumeJob(b.dataset.resumeJob)));
    vp.querySelectorAll("[data-restore-job]").forEach(b => b.addEventListener("click", async () => { try { await api("/api/jobs/" + b.dataset.restoreJob + "/restore", { method: "POST", body: {} }); toast("已恢复显示"); await refreshJobs(); } catch (e) { toast("恢复失败"); } }));
    const rt = $("radio-toggle-btn"); if (rt) rt.addEventListener("click", async () => { try { const r = await api("/api/auto-radio", { method: "POST", body: { enabled: !(S.radioStatus && S.radioStatus.auto_radio_fill) } }); S.radioStatus = r.status; toast(r.auto_radio_fill ? "已开启自动补充" : "已关闭自动补充"); renderMain(); } catch (e) { toast("切换失败"); } });
    const rn = $("radio-open-new-btn"); if (rn) rn.addEventListener("click", () => { S.nav = "history"; S.historyTab = "new"; syncNav(); renderMain(); });
    vp.querySelectorAll("[data-radio-play]").forEach(b => b.addEventListener("click", () => playTrack(b.dataset.radioPlay, 0, true)));
    vp.querySelectorAll("[data-radio-queue]").forEach(b => b.addEventListener("click", async () => { try { await api("/api/play-queue/next", { method: "POST", body: { track_id: b.dataset.radioQueue } }); await refreshQueueHint(); toast("已加入下一首播放"); } catch (e) {} }));
    vp.querySelectorAll("[data-queue-work]").forEach(b => b.addEventListener("click", () => enqueueNextWork(b.dataset.queueWork)));
    vp.querySelectorAll("[data-play-work]").forEach(b => b.addEventListener("click", () => playTrack("work:" + b.dataset.playWork, 0, true)));
    vp.querySelectorAll("[data-postcard-work]").forEach(b => b.addEventListener("click", () => { const w = S.worksMap[b.dataset.postcardWork]; if (w) openPostcard("work:" + w.id, dtitle(w), w.user_note || "", formatDateYMD(w.created_at)); }));
    vp.querySelectorAll("[data-open-work]").forEach(card => card.addEventListener("click", e => { if (e.target.closest("button")) return; S.detail = { type: "work", work_id: card.dataset.openWork }; renderDetail(); }));
    vp.querySelectorAll("[data-open-work-btn]").forEach(b => b.addEventListener("click", () => { S.detail = { type: "work", work_id: b.dataset.openWorkBtn }; renderDetail(); }));
  }

  /* ---------------- detail panel ---------------- */
  function renderDetail() {
    const panel = $("detail-panel"); if (!panel) return;
    if (!S.detail) { panel.classList.add("hidden"); panel.innerHTML = ""; return; }
    panel.classList.remove("hidden");
    if (S.detail.type === "work") renderWorkDetail(panel, S.detail.work_id); else renderPeDetail(panel, S.detail.track_id, S.detail.play_event_id);
  }
  function renderPeDetail(panel, trackId, peId) {
    const trk = resolveTrack(trackId); if (!trk) { panel.classList.add("hidden"); return; }
    const pe = S.playEvents.find(p => p.id === Number(peId)) || null;
    const ctx = pe ? ctxOf(pe) : ctxOf(null);
    const trackIdReal = trk.is_work ? trk.source_track_id : trk.id;
    const like = latestLikeFor(trackIdReal);
    const others = S.playEvents.filter(p => p.track_id === trk.id);
    panel.innerHTML = `<div style="display:flex;align-items:center;justify-content:space-between;">
        <span style="font-size:11.5px;color:var(--text-muted);">音乐与记忆</span>
        <button id="detail-close-btn" style="font-size:12px;color:var(--text-muted);">收起</button></div>
      <div style="display:flex;align-items:center;gap:14px;"><div class="cover-56">${generateCoverSVG(trk.seed, trk.cover_palette)}</div>
        <div style="min-width:0;flex:1;"><div class="serif truncate" style="font-size:18px;margin-bottom:3px;">${escapeHtml(dtitle(trk))}</div>
          <div style="font-size:12px;color:var(--text-muted);">${escapeHtml((trk.mood_tags || []).join(" · "))} · ${escapeHtml(trk.subtitle || "")}</div></div></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button id="detail-play-btn" class="btn-primary">播放</button>
        <button id="detail-like-btn" class="btn-soft">${S.trackMap[trackIdReal] && S.trackMap[trackIdReal].liked ? "取消喜欢" : "喜欢"}</button>
        <button id="detail-radio-btn" class="btn-soft">再听这样的音乐</button>
        <button id="detail-postcard-btn" class="btn-amber">音乐明信片</button>
        <a class="btn-soft" href="${escapeHtml(trk.audio_url)}" download>下载 WAV</a>
      </div>
      ${like ? `<div class="detail-block" style="display:flex;align-items:center;justify-content:space-between;">
        <span style="font-size:12px;color:var(--accent-heart);">心动瞬间 · ${formatTime(like.position_sec || 0)}</span>
        <button id="detail-jump-fb" class="btn-soft tabular" style="font-size:11.5px;">回到当时</button></div>` : ""}
      ${pe ? `<div class="detail-block"><div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;">
        <span style="font-size:12px;font-weight:500;">我的记忆 <span class="tabular" style="color:var(--text-muted);font-weight:400;">(${formatDateTimeHM(pe.played_at)})</span></span>
        <span id="detail-mem-status" style="font-size:11px;color:var(--text-muted);">自动保存</span></div>
        <textarea id="detail-mem-input" class="memory-textarea" placeholder="这次听到它时，你在做什么？留一句话给以后的自己...">${escapeHtml(pe.user_memory || "")}</textarea></div>` : ""}
      <div class="detail-block-inferred"><div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
        <span style="font-size:11.5px;color:var(--text-secondary);">系统推断情境</span><span style="font-size:10.5px;color:var(--text-muted);">仅供参考</span></div>
        <div style="font-size:12px;color:var(--text-muted);line-height:1.6;">情境：${escapeHtml(ctx.label)} · 氛围：${escapeHtml(ctx.mood)}</div></div>
      <div><div style="font-size:11.5px;color:var(--text-muted);margin-bottom:8px;">这首歌的其他聆听时刻 (${others.length})</div>
        <div style="display:flex;flex-direction:column;gap:6px;">${others.map(item => `
          <button class="timeline-row ${pe && item.id === pe.id ? "selected" : ""}" style="width:100%;text-align:left;padding:8px 10px;" data-switch-pe="${item.id}">
            <div style="min-width:0;flex:1;"><div class="tabular" style="font-size:11.5px;color:var(--text-secondary);">${formatDateTimeHM(item.played_at)}</div>
            <div class="truncate" style="font-size:11.5px;color:var(--text-muted);margin-top:2px;">${item.user_memory ? escapeHtml(item.user_memory) : "未写下记忆"}</div></div></button>`).join("")}</div></div>`;
    $("detail-close-btn").addEventListener("click", () => { S.detail = null; renderDetail(); });
    $("detail-play-btn").addEventListener("click", () => playTrack(trk.id, 0, true));
    $("detail-like-btn").addEventListener("click", async () => { await toggleLike(); if (S.detail) renderDetail(); });
    $("detail-radio-btn").addEventListener("click", () => playSimilar(trk, pe));
    $("detail-postcard-btn").addEventListener("click", () => openPostcard(trk.id, dtitle(trk), pe ? pe.user_memory : "", formatDateYMD(pe ? pe.played_at : Date.now())));
    const jf = $("detail-jump-fb"); if (jf && like) jf.addEventListener("click", () => playTrack(trk.id, like.position_sec || 0, true));
    if (pe) bindMemoryEditor(pe.id);
    panel.querySelectorAll("[data-switch-pe]").forEach(b => b.addEventListener("click", () => { S.detail = { type: "play_event", track_id: trk.id, play_event_id: Number(b.dataset.switchPe) }; renderDetail(); }));
  }
  function renderWorkDetail(panel, workId) {
    const work = S.worksMap[workId]; if (!work) { panel.classList.add("hidden"); return; }
    const src = resolveTrack(work.source_track_id); const out = S.pseudo["work:" + work.id];
    const job = S.jobs.find(j => (j.work_id === work.id) || (j.output_track_id === "work:" + work.id)) || null;
    const pe = job && job.meta && job.meta.play_event_id ? S.playEvents.find(p => p.id === Number(job.meta.play_event_id)) : null;
    const cfg = modeCfg(work.creation_note_mode);
    const noteText = (job && job.creation_intent) || work.user_note || work.original_inspiration || "";
    const mode = work.creation_note_mode || "inspiration_only";
    const jobId = (job && job.id) || work.job_id;
    const cutInfo = job ? { click: job.meta.user_click_position_sec != null ? job.meta.user_click_position_sec : work.trigger_time_sec, cut: job.cut_sec, fade: job.fade_window_sec } : null;
    panel.innerHTML = `<div style="display:flex;align-items:center;justify-content:space-between;">
        <span style="font-size:11.5px;color:var(--text-muted);">作品详情</span>
        <button id="detail-close-btn" style="font-size:12px;color:var(--text-muted);">收起</button></div>
      <div style="display:flex;align-items:center;gap:14px;"><div class="cover-56">${generateCoverSVG(out.seed, out.cover_palette)}</div>
        <div style="min-width:0;flex:1;"><div class="serif truncate" style="font-size:18px;margin-bottom:3px;">${escapeHtml(dtitle(work))}</div>
          <div style="font-size:11.5px;color:var(--text-muted);">源自《${escapeHtml(src ? dtitle(src) : work.source_track_id)}》 · 完整作品 · ${formatTime(work.duration_sec)}</div></div></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button id="wd-play-full" class="btn-primary">播放完整作品</button>
        <button id="wd-play-src" class="btn-soft">回听原始片段</button>
        <button id="wd-jump-trigger" class="btn-soft tabular">回到当时</button>
        <button id="wd-postcard" class="btn-amber">音乐明信片</button>
        <a id="wd-download" class="btn-soft" href="${escapeHtml(work.audio_url)}" download>下载 WAV</a>
      </div>
      <div class="detail-block-inferred"><div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:6px;">
        <span style="font-size:11.5px;color:var(--text-secondary);">${escapeHtml(cfg.detailLabel)}</span>
        <span style="font-size:10.5px;color:var(--text-muted);">只读</span></div>
        <div class="serif" style="font-size:13px;color:var(--text-primary);line-height:1.65;">${noteText ? `“${escapeHtml(noteText)}”` : `<span style='color:var(--text-muted);font-family:var(--font-sans);font-size:12px;'>${escapeHtml(cfg.emptyDetailText)}</span>`}</div></div>
      <details style="font-size:11px;color:var(--text-muted);"><summary style="cursor:pointer;">开发详情</summary>
        <div style="margin-top:6px;line-height:1.6;">job: ${escapeHtml(String(jobId || "—"))} · 模式: ${escapeHtml(mode)} · 记下位置: ${formatTime(work.trigger_time_sec)}${cutInfo && cutInfo.cut != null ? ` · 续写切点: ${formatTime(cutInfo.cut)}` : ""}${cutInfo && cutInfo.fade ? ` · 交叉淡化区间: ${formatTime(cutInfo.fade[0])}–${formatTime(cutInfo.fade[1])}` : ""}</div>
      </details>
      ${pe ? `<div class="detail-block"><div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:4px;">
        <span style="font-size:12px;font-weight:500;">我的记忆</span><span id="detail-mem-status" style="font-size:11px;color:var(--text-muted);">自动保存</span></div>
        <div style="font-size:11px;color:var(--text-muted);margin-bottom:8px;">仅保存个人回忆，不会改变已完成的作品或原始创作灵感。</div>
        <textarea id="detail-mem-input" class="memory-textarea" placeholder="补记关于这段音乐的个人回忆...">${escapeHtml(pe.user_memory || "")}</textarea></div>` : ""}`;
    $("detail-close-btn").addEventListener("click", () => { S.detail = null; renderDetail(); });
    $("wd-play-full").addEventListener("click", () => playTrack("work:" + work.id, 0, true));
    $("wd-play-src").addEventListener("click", () => { if (src) playTrack(src.id, 0, true); });
    $("wd-jump-trigger").addEventListener("click", () => { if (src) playTrack(src.id, job && job.meta.user_click_position_sec != null ? job.meta.user_click_position_sec : work.trigger_time_sec, true); });
    $("wd-postcard").addEventListener("click", () => openPostcard("work:" + work.id, dtitle(work), pe ? pe.user_memory : noteText, formatDateYMD(work.created_at)));
    if (pe) bindMemoryEditor(pe.id);
  }
  function bindMemoryEditor(peId) {
    const input = $("detail-mem-input"); if (!input) return;
    let timer = null;
    const commit = () => { clearTimeout(timer); const st = $("detail-mem-status"); if (st) st.textContent = "保存中..."; updateWorkMemory(peId, input.value); };
    input.addEventListener("compositionstart", () => { S.isComposingMem = true; });
    input.addEventListener("compositionend", () => { S.isComposingMem = false; clearTimeout(timer); timer = setTimeout(commit, 200); });
    input.addEventListener("input", () => { if (S.isComposingMem) return; const st = $("detail-mem-status"); if (st) st.textContent = "保存中..."; clearTimeout(timer); timer = setTimeout(commit, 700); });
    input.addEventListener("blur", () => { if (!S.isComposingMem) commit(); });
  }

  /* ---------------- music postcard (offline PNG export) ---------------- */
  function openPostcard(trackId, title, note, dateStr) {
    const trk = resolveTrack(trackId) || S.current; if (!trk) return;
    S.postcardTarget = { track: trk, title, dateStr: dateStr || formatDateYMD(Date.now()) };
    $("pc-cover").innerHTML = generateCoverSVG(trk.seed, trk.cover_palette);
    $("pc-note-input").value = note || "在某个安静的夜晚，把一段经过我的旋律留了下来。";
    $("postcard-modal").classList.remove("hidden"); updatePostcardPreview();
  }
  function updatePostcardPreview() {
    if (!S.postcardTarget) return;
    const showTitle = $("pc-toggle-title").checked, showNote = $("pc-toggle-note").checked, showDate = $("pc-toggle-date").checked, showAuthor = $("pc-toggle-author").checked;
    $("pc-author-input").classList.toggle("hidden", !showAuthor);
    $("pc-title").textContent = showTitle ? `《${S.postcardTarget.title}》` : "";
    $("pc-note").textContent = showNote ? $("pc-note-input").value : "";
    $("pc-date").textContent = showDate ? S.postcardTarget.dateStr : "";
    $("pc-author").textContent = showAuthor ? `— ${$("pc-author-input").value || "夜航听众"}` : "";
  }
  function exportPostcardPNG() {
    if (!S.postcardTarget) return;
    const canvas = document.createElement("canvas"); canvas.width = 960; canvas.height = 600;
    const ctx = canvas.getContext("2d");
    const grad = ctx.createLinearGradient(0, 0, 960, 600); grad.addColorStop(0, "#241F1B"); grad.addColorStop(1, "#161311");
    ctx.fillStyle = grad; ctx.fillRect(0, 0, 960, 600);
    const glow = ctx.createRadialGradient(180, 140, 10, 180, 140, 320); glow.addColorStop(0, "rgba(224,163,107,0.16)"); glow.addColorStop(1, "rgba(224,163,107,0)");
    ctx.fillStyle = glow; ctx.fillRect(0, 0, 960, 600);
    ctx.strokeStyle = "rgba(243,236,225,0.12)"; ctx.lineWidth = 2; ctx.strokeRect(24, 24, 912, 552);
    const showTitle = $("pc-toggle-title").checked, showNote = $("pc-toggle-note").checked, showDate = $("pc-toggle-date").checked, showAuthor = $("pc-toggle-author").checked;
    if (showDate) { ctx.fillStyle = "#877B70"; ctx.font = "20px -apple-system, sans-serif"; ctx.textAlign = "right"; ctx.fillText(S.postcardTarget.dateStr, 888, 92); }
    ctx.textAlign = "left"; let y = 160;
    if (showTitle) { ctx.fillStyle = "#F3ECE1"; ctx.font = '38px "Songti SC", Georgia, serif'; ctx.fillText(`《${S.postcardTarget.title}》`, 72, y); y += 66; }
    if (showNote) {
      ctx.fillStyle = "rgba(243,236,225,0.88)"; ctx.font = '25px "Songti SC", Georgia, serif';
      const text = $("pc-note-input").value || ""; let line = "";
      for (const ch of text) { if (ch === "\n" || ctx.measureText(line + ch).width > 800) { ctx.fillText(line, 72, y); y += 42; line = ch === "\n" ? "" : ch; } else line += ch; }
      if (line) ctx.fillText(line, 72, y);
    }
    ctx.strokeStyle = "rgba(243,236,225,0.08)"; ctx.beginPath(); ctx.moveTo(72, 488); ctx.lineTo(888, 488); ctx.stroke();
    if (showAuthor) { ctx.fillStyle = "#B9ADA0"; ctx.font = "20px -apple-system, sans-serif"; ctx.textAlign = "left"; ctx.fillText(`— ${$("pc-author-input").value || "夜航听众"}`, 72, 534); }
    ctx.fillStyle = "#E0A36B"; ctx.font = "20px -apple-system, sans-serif"; ctx.textAlign = "right"; ctx.fillText("MoodFM", 888, 534);
    const a = document.createElement("a"); a.download = `MoodFM-明信片-${S.postcardTarget.title}.png`; a.href = canvas.toDataURL("image/png"); a.click();
    toast("已导出明信片图片 (PNG)");
  }

  /* ---------------- event bindings ---------------- */
  function bindEvents() {
    $("menubar-wave-btn").addEventListener("click", () => {
      const willOpen = !S.spaceAOpen;
      S.spaceAOpen = willOpen; syncVisibility();
      if (S.spaceBOpen) S.bothOpenByUser = willOpen;   // 用户主动让两者并存
    });
    $("restore-mini-pill").addEventListener("click", () => { S.spaceAOpen = true; syncVisibility(); });
    $("menubar-spaceb-btn").addEventListener("click", () => { if (S.spaceBOpen) closeSpaceB(); else openSpaceB(); });
    document.addEventListener("click", (e) => { if (e.target && e.target.id === "menubar-unread-dot") { const w = (S.unreadWorks || [])[0]; S.nav = "works"; openSpaceB(); syncNav(); renderMain(); if (w) { S.detail = { type: "work", work_id: w.id }; renderDetail(); } } });
    $("mini-open-spaceb-btn").addEventListener("click", () => { openSpaceB(); });
    $("mini-play-btn").addEventListener("click", togglePlay);
    $("mini-prev-btn").addEventListener("click", prevTrack);
    $("mini-next-btn").addEventListener("click", () => nextTrack({ manual: true }));
    $("mini-like-btn").addEventListener("click", toggleLike);
    bindSeek("mini-seek");
    $("mini-compose-btn").addEventListener("click", openCreationDraft);
    $("mini-draft-cancel-btn").addEventListener("click", cancelDraft);
    $("mini-draft-confirm-btn").addEventListener("click", confirmDraft);
    const inp = $("draft-intent-input");
    inp.addEventListener("compositionstart", () => { S.isComposingDraft = true; });
    inp.addEventListener("compositionend", () => { S.isComposingDraft = false; if (S.draft) { S.draft.creation_intent = inp.value; persistDraft(); syncDraftDOM(); } });
    inp.addEventListener("input", () => { if (S.isComposingDraft || !S.draft) return; S.draft.creation_intent = inp.value; persistDraft(); const cfg = modeCfg(S.draft.creation_note_mode); $("mini-draft-confirm-btn").textContent = cfg.confirmText(inp.value); });
    inp.addEventListener("keydown", (e) => {
      if (e.isComposing || e.keyCode === 229 || S.isComposingDraft) return;   // IME composition 期间 Enter/Esc 均不触发
      if (e.key === "Escape") { e.preventDefault(); cancelDraft(); }
      else if (e.key === "Enter") { e.preventDefault(); confirmDraft(); }
    });
    $("mini-ready-queue-btn").addEventListener("click", async () => { const w = currentReadyWork(); if (!w) return; await markWorkUnread(w.id, "seen"); await enqueueNextWork(w.id); toast(`《${dtitle(w)}》将在下一首播放`); });
    $("mini-ready-view-btn").addEventListener("click", async () => { const w = currentReadyWork(); if (!w) return; await playTrack("work:" + w.id, 0, true); });
    $("mini-ready-dismiss-btn").addEventListener("click", async () => { const w = currentReadyWork(); if (!w) return; await markWorkUnread(w.id, "dismiss"); });
    $("space-b-close").addEventListener("click", closeSpaceB);
    $("space-b-min").addEventListener("click", closeSpaceB);
    document.querySelectorAll(".nav-item").forEach(btn => btn.addEventListener("click", () => { S.nav = btn.dataset.nav; syncNav(); renderMain(); }));
    $("space-play-btn").addEventListener("click", togglePlay);
    bindSeek("space-seek");
    $("pc-close-btn").addEventListener("click", () => $("postcard-modal").classList.add("hidden"));
    ["pc-toggle-title", "pc-toggle-note", "pc-toggle-date", "pc-toggle-author"].forEach(id => $(id).addEventListener("change", updatePostcardPreview));
    $("pc-note-input").addEventListener("input", updatePostcardPreview);
    $("pc-author-input").addEventListener("input", updatePostcardPreview);
    $("pc-export-png-btn").addEventListener("click", exportPostcardPNG);
  }
  function bindSeek(elId) {
    const el = $(elId); if (!el) return;
    el.addEventListener("click", (e) => {
      if (!audioTrack || !hasRealAudio(audioTrack)) return;
      const rect = el.getBoundingClientRect(); const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      seekAudio(ratio * getDuration());
    });
  }

  /* ---------------- init ---------------- */
  async function init() {
    bindEvents();
    loadDraft();
    setInterval(() => { const d = new Date(); $("menubar-clock").textContent = `${pad(d.getHours())}:${pad(d.getMinutes())}`; }, 15000);
    try { S.caps = await api("/api/capabilities"); } catch (e) { S.caps = null; }
    try {
      const [tr, cur, hist, works] = await Promise.all([api("/api/tracks"), api("/api/current"), api("/api/history?limit=200"), api("/api/works")]);
      (tr.tracks || []).forEach(t => { const n = upsertTrack(t); });
      (works.works || []).forEach(w => upsertWork(w));
      S.playEvents = (hist.history || []).map(normPe).sort((a, b) => b.played_at - a.played_at);
      S.context = cur.context || "evening_work";
      if (cur.current) { S.current = S.trackMap[cur.current.id] || upsertTrack(cur.current); }
    } catch (e) { toast("连接本地服务失败：" + e.message); }
    await refreshFavorites();
    await refreshJobs({ quiet: true, initial: true });
    await refreshQueueHint();
    try { S.radioStatus = await api("/api/radio/status"); } catch (e) {}
    // initial playback selection: restore current track (paused) without creating a new PlayEvent
    if (S.current) {
      const pe = S.playEvents.find(p => p.track_id === S.current.id && p.user_memory);
      S.currentPe = null;
      loadAudio(S.current, 0, false);
    } else if (S.tracks.length) {
      S.current = S.tracks[0]; loadAudio(S.current, 0, false);
    }
    if (S.draft) { S.miniState = "draft"; $("draft-intent-input").value = S.draft.creation_intent || ""; }
    syncNav(); syncVisibility(); updateMiniMeta(); syncDraftDOM(); updatePlaybackDOM(); updateSidebarCounts(); updateReadyStrip(); updateQueueHintText();
    setInterval(() => refreshJobs({ quiet: true }), 3000);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) { refreshJobs({ quiet: false }); if (S.spaceBOpen) renderMain(); updatePlaybackDOM(); }
    });
    setInterval(() => { if (S.currentPe) postProgress(true); }, 15000);
    setInterval(() => refreshQueueHint(), 30000);
  }
  function updateQueueHintText() { if (typeof refreshQueueHint === 'function') refreshQueueHint(); }
  window.addEventListener("DOMContentLoaded", init);
})();
