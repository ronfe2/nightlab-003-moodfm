# MoodFM P3 · 本地 API 文档（http://127.0.0.1:8790）

服务：Python 标准库 `ThreadingHTTPServer` + SQLite（`p3/data/moodfm.sqlite3`）。所有响应为 JSON；CORS 允许 `*`（仅绑定 127.0.0.1）。
启动：`bash p3/start.sh [--with-qwen4] [--with-ollama] [--reset-seed]`。`--with-qwen4` 可选启动本地已有的 **llama.cpp OpenAI-compatible 服务**（默认 127.0.0.1:18080，由环境变量 `QWEN4_SERVE_DIR` 指定启动目录）；`--with-ollama` 可选启动本地 Ollama 作为兜底。两者仅实验性 `directed_creation` 使用。
状态键：`kv.current_track` / `kv.current_context`（默认 `evening_work`）。

## 曲库与描述符

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/tracks` | 作品列表（库内 9 首）；含 id/title/duration/source/liked/planned 摘要/quality_flags/pros/cons |
| GET | `/api/tracks/{id}` | 单首完整：`planned`（plan/prompt 声明）与 `detected`（本机音频实测）分离，`unknown_fields` 标出不可靠检测项 |
| GET | `/api/current` | 当前曲目 + 当前情境 + since |
| GET | `/api/history` | 最近 50 条播放/喜欢记录 |
| GET | `/api/messages` | 最近 50 条用户留言（绑定 track_id） |
| GET | `/api/preferences` | 偏好档案（按 scope 分组：`long_term` / `context` / `recent_fatigue` / `current_explicit`；每条含 attribute/direction/statement/context/evidence/confidence/is_inferred/updated_at） |
| GET | `/api/dj/debug` | 最近 20 次 DJ 选曲的候选打分与理由（仅后台调试） |
| GET | `/api/health` | 健康检查（含 ollama 可达性） |

## 播放流程（DJ + 短期多样性）

| 方法 | 路径 | body | 说明 |
|---|---|---|---|
| POST | `/api/current/next` | `{context?}` | 按当前/指定情境选下一首：情境匹配 + 6 条多样性软约束 + 近期疲劳 + 收藏加分。**返回 `debug`（chosen/score/reasons/candidates）仅后台调试，UI 不展示** |
| POST | `/api/current/prev` | `{}` | 上一首（按播放历史） |
| POST | `/api/play` | `{track_id?, action, position_sec?, played_sec?, context?}` | 记录播放事件：`action` ∈ `play_start` `progress` `skip` `complete` |
| POST | `/api/like` | `{track_id?, liked}` | 喜欢/取消喜欢（默认当前曲；同步写入 `current_explicit` 偏好） |
| POST | `/api/context` | `{context}` | 设置当前情境：`focus` `read` `relax` `evening_work` |

DJ 评分（`p3/app/dj.py`）：base 50；context 命中 +25（部分情绪 +12，不匹配 −40「不因多样性强推」）；最近 3 首主奏乐器重复 −25；相邻同曲风 −18 / 配器重叠≥0.5 −15；最近 3 首 ±5 BPM 窄区间 −15；相邻共享高辨识度音色 −18；相邻同动机 −12 / 同结构 −10；近期疲劳命中（cello −20 / 高音钢琴 −12）；收藏过 +8。返回 `reasons` 逐条解释。

## 创作请求（绑定原曲 ID）

| 方法 | 路径 | body | 说明 |
|---|---|---|---|
| POST | `/api/notes` | `{text, track_id?}` | 提交可选留言；不传 track_id 时绑定**当前**曲目（在提交瞬间落地） |
| POST | `/api/write-song` | `{mode, track_id?, note?}` | 提交「写完这首歌」请求。`mode` ∈ `continue_real`（真实续写：保留前缀；方案 `seam_plan` 必填）/ `same_direction_new`（同方向重新创作）/ `play_existing_complete`（播放已有完整作品，如 P2 C）。**track_id 在提交时绑定（默认当前曲目），切歌不会错绑**；若带 note 同时落一条绑定同一 track 的留言。 |
| GET | `/api/jobs` | — | 创作任务列表 |
| GET | `/api/jobs/{id}` | — | 任务状态：`queued` → `planning` → `planned`（方案通过 Schema 校验）/ `failed`；`meta.real_continuation`、`meta.rendered=false` 明确标注**本轮只出方案、未渲染**，不冒充实时续写 |

`continue_real` / `same_direction_new` 会调用 P3-3 本地制作人：**主选 Qwen4-35B-A3B（可选本地 OpenAI-compatible 服务，默认 `http://127.0.0.1:18080/v1/chat/completions`，`model` 名可由 `QWEN4_MODEL` 覆盖，JSON Schema 约束输出 + 语义校验 ≤2 次尝试）**；主选不可达时兜底本地 Ollama（`format=json`）；都不可达返回 `template_fallback` 并标记来源。`/api/health` 的 `producer` 字段给出当前生效后端。生成结构化作曲方案，存入 `creation_jobs.plan_json`。`play_existing_complete` 直接返回库内 ≥120 s 已完成作品（P2 C），状态 `done`，`meta.behavior` 明示「已有完整作品播放」。

## 示例

```bash
curl -s http://127.0.0.1:8790/api/health
curl -s -X POST http://127.0.0.1:8790/api/context -H 'Content-Type: application/json' -d '{"context":"relax"}'
curl -s -X POST http://127.0.0.1:8790/api/current/next -H 'Content-Type: application/json' -d '{"context":"relax"}'
curl -s -X POST http://127.0.0.1:8790/api/play -H 'Content-Type: application/json' -d '{"action":"play_start"}'
curl -s -X POST http://127.0.0.1:8790/api/play -H 'Content-Type: application/json' -d '{"action":"complete","played_sec":58.2}'
curl -s -X POST http://127.0.0.1:8790/api/like -H 'Content-Type: application/json' -d '{"liked":true}'
curl -s -X POST http://127.0.0.1:8790/api/notes -H 'Content-Type: application/json' -d '{"text":"想要更温暖一点的小号"}'   # 绑定当前曲
curl -s -X POST http://127.0.0.1:8790/api/write-song -H 'Content-Type: application/json' -d '{"mode":"same_direction_new","note":"像旧日来信那样，但更温暖"}'
curl -s http://127.0.0.1:8790/api/jobs/<job_id>
curl -s http://127.0.0.1:8790/api/preferences
```

## 说明 / 限制

- 本轮 `write-song` 只做**方案生成与校验**（`planned`），不实际渲染 180 s 音频；`continue_real` 的真实续写管线已由 `p2.5/scripts/p25_run.py` 验证（`Session.fork` + duration 修改），下一阶段可接到任务执行器上。
- 描述符里 `planned` 来自 plan/prompt 声明；`detected` 只有 bpm 估计、调性估计、能量/重复度、尾部异常等客观可测项；`melodic_motif` / `structure` / `style` / 主奏配器无法从音频可靠检测 → 保持 planned 值并在 `unknown_fields` 注明。
- 前端（GPT 设计）只应读 UI 字段，不要显示 `/api/current/next` 的 `debug`。

---

# 增补版（v0.2）：历史记忆、作品回溯、播放与创作队列调度

数据对象（SQLite）：`tracks`（音乐/生成元数据）、`play_events`（每次独立聆听）、`feedback`（like/unlike/skip/complete/rating/note，含 position_sec 与 play_event_id）、`context_snapshots`（当时情境/偏好摘要/最近曲目）、`creation_jobs`（创作任务）、`works`（最终完整作品，关联 source_track_id / source_play_event_id / creation_job_id）、`job_messages`（绑定 job_id 的留言）、`play_queue`（一次性「下一首播放」）、`cache_entries`（缓存与 pin）。每条 feedback/message 带 `origin`（user/system/inferred）。

## 新增查询 / 动作

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/play-events` · `/api/play-events/{id}` | 播放事件（同一首多次播放=多条独立记录） |
| POST | `/api/play-events/{id}/note` | 更新某一次播放记录的个人备注 `{note}`（同时写 feedback kind=note） |
| GET | `/api/feedback` | 反馈列表（含 position_sec） |
| GET | `/api/favorites` | 收藏列表（liked 曲目 + like feedback） |
| GET | `/api/context-snapshots/{id}` | 某次聆听/收藏/创作时的情境快照 |
| GET | `/api/works` · `/api/works/{id}` · `/api/tracks/{id}/works` | 作品库 & 原曲↔作品关联 |
| GET | `/api/play-queue` | 播放队列（pending 一次性插播） |
| POST | `/api/play-queue/next` | 指定「下一首播放」`{track_id? , work_id?}`；只入队一次；用户手动切歌/上一首/改频道/`/api/current/select` 会取消未播意图（`cancelled_by_user`） |
| POST | `/api/current/select` | 手动选曲（同时取消 armed next） |
| POST | `/api/play` | `action`: `play_start`（建新 PlayEvent + ContextSnapshot，返回 `play_event_id`/`context_snapshot_id`） / `progress` / `skip` / `complete`（或 `ended`）；带 `position_sec`/`played_sec` |
| POST | `/api/like` | 喜欢/取消喜欢（写 feedback 带 play_event_id + position_sec，并写 current_explicit 偏好） |
| POST | `/api/notes` | `{text, job_id?}`：带 `job_id` 绑定任务；否则绑定当前 track 与当前 play_event（不靠全局当前曲目回查） |
| POST | `/api/jobs/{id}/message` | 给任务补留言：`phase=pre_lock`（计划锁定前，并入 user_note 参与本次计划）/ `post_lock`（计划锁定后：仅存作品备注/下一版输入，`applied_to_plan=0`，不假装影响正在进行的推理） |
| POST | `/api/write-song` | `{mode, track_id?, play_event_id?, note?, idempotency_key?, simulated?, simulate_interrupted?, priority?}`。**持久化后返回**（queued）；相同 `idempotency_key`（缺省=`track|mode|play_event`）的未结束/已完成任务直接返回原任务（`deduplicated:true`）；不同来源各自排队。`mode`: `continue_real` / `same_direction_new` / `play_existing_complete` / `radio_fill`（电台补充, 优先级1）/ `pregenerate`（预生成, 优先级2）。任务绑定提交时刻的 `track_id` + `play_event_id`，不吃全局当前曲目。 |
| POST | `/api/jobs/{id}/resume` | 恢复 `interrupted`/未完成任务：有有效 `checkpoint_path` → `resume_mode=checkpoint`；否则 `rerun_from_inputs`；已完成返回 `already_completed`（不重复产出） |
| POST | `/api/jobs/{id}/cancel` | queued/interrupted → cancelled；running → 置 `cancel_requested` |
| GET | `/api/jobs?filter=active|recoverable|completed` | 创作中 / 待恢复 / 已完成 |
| GET | `/api/replay-point?feedback_id=|job_id=|play_event_id=&lead=10` | 从收藏/创作/播放时间点前约 10 s 回放：返回 `{track_id,file,position_sec,start_sec}`（只给起点，不裁剪音频） |
| POST | `/api/similar-session` | 「再听这样的音乐」`{track_id?|play_event_id?, context?, apply?}`：以该历史曲目 & 其情境快照作一次临时选曲参考，**继续应用当前最近 3 首短期多样性约束**；返回 `track` + `debug` |
| GET | `/api/cache/status` | 可播放缓存秒数 / 目标 300 / 低水位 120 / 紧急 60 / level / pinned 列表 |
| POST | `/api/cache/refill` | 入队一个 `radio_fill` 任务（低优先级），默认 simulated（测试用） |
| POST | `/api/cache/evict-dry` | 只报告可淘汰条目 vs pinned（收藏曲目、未完成任务来源、作品来源一律 pinned 不淘汰） |
| POST | `/api/playback/pause` · `/api/playback/resume` | 只暂停/恢复播放；创作任务继续 |
| POST | `/api/app/lifecycle` | `{action: minimize|pause_music|quit}`：minimize=收起但播放创作继续；pause_music=暂停播放创作继续；quit=停止新任务（此后 write-song 409）、保存状态、释放资源；重启服务恢复 `accepting_jobs=true` |
| GET | `/api/app/state` | 当前状态标志（accepting_jobs / worker_hold / playback_paused / context / current_track） |

## 任务状态与执行

- 状态：`queued → running → completed | failed`；`interrupted`（失去执行者，可恢复）；`cancelled`。启动时把残留 `running` 自动置 `interrupted`。
- 调度：单线程 worker，**并发 1**；按 `priority`（user=0 < radio_fill=1 < pregenerate=2）再按提交顺序取任务；已开始的运行任务允许正常完成。
- 模拟任务（`simulated:true`）：毫秒级生成 2 秒短音频、走「临时文件 → 校验 WAV → 原子 os.replace → works 表（`creation_job_id` UNIQUE）」；明确标 `simulated`，不冒充真实续写。
- 非模拟任务：调用本地 LLM 制作人出 Schema 方案（`plan_locked=1`，`meta.rendered=false`，本轮不渲染 180 s 真实音频）。
- 播放队列 vs 创作队列分离：`/api/current/next` 只读本地已完成文件；创作队列 worker 是否在跑不影响播放。
- 最低测试集脚本：`p3/scripts/test_min_set.py`（11 项断言，全部 PASS，用模拟任务 + 2 s 短音频）。结果见 `p3/REPORT-P3.md` §增补。

---

# P3.5 增补：真实创作 Worker（已打通）

正式 `POST /api/write-song`（`simulated` 缺省 false）真实链路：
`write-song` → 持久化 queued（绑定 track_id + play_event_id）→ 单线程 scheduler（并发 1）→ **Qwen4 制作人**（含 continue_real 的音频 chroma 实测证据；JSON-Schema 约束 + 语义校验）→ plan 锁定 → **`real_worker.render_job`** → 子进程 `p3/scripts/real_render.py`（ACE Music MLX 4-bit）→ 临时 WAV → 质检 → 原子 `os.replace` → **`works`（`creation_job_id` UNIQUE）** → job `completed`。
- **不变量**：只有真实 WAV 存在、质检通过、Work 入库后 job 才 `completed`；`meta.rendered=true && meta.real_render=true && result_work_id 非空`。模拟任务保留（`simulated:true`，`meta.simulated=true`），不得视为正式作品。
- `write-song` 可传 `cut_sec`（continue_real 切点）、`duration`（目标秒）、`seed`；缺省：continue_real cut=56.0/duration=180/源曲 seed，新作 duration=60/派生 seed。
- `continue_real`：`Session.fork` 保留 cut 前缀 PCM/tokens/latent（质检记录 `prefix_check.bit_identical`）；修改 duration（硬，重算 music_limit）、切点（硬）、Qwen4 caption/seam_plan（→ `condition.caption` 软覆盖，仅切点后 DiT）；**不改变**原曲 bpm/key/plan，不支持续写换 ABC（能力边界）；`condition.duration_seconds`/plan duration 同步。
- `same_direction_new`：Qwen4 的 bpm/key/time_signature/duration 硬进 `options`；`abc` 若通过 `completed_abc_prefix`+`score_metas` 校验 → `options.score`（硬控制）；其余字段拼 `plan_caption`（软）。
- 质检：削波>0 → 失败；尾静音/tail 回升/高频占比写入 `work.meta.quality.flags`（线索，不自动判废）。
- 续写和声依据：`work.meta.seam_evidence`（`source=audio_chroma_analysis`，切点前后 2 s 主导音级 + RMS，**不是乐谱/精确和弦**）；`seam_claims.status` 标注模型说的是否有音频实测支持（`partially_supported_by_audio_chroma` / `model_guess_not_verified_by_audio`）。
- **音频播放**：`GET /api/audio/track/{track_id}` · `GET /api/audio/work/{work_id}`（`audio/wav`，支持 Range/206；读本地文件，不依赖生成服务运行）。`track`/`work` 响应带 `audio_url`。
- `radio_fill`：`POST /api/cache/refill {simulated:false}` 或 scheduler 在 `auto_radio_fill=true` 且缓存低水位且无用户任务时自动入队（priority 1，上限 2 首，并发 1）；默认关。
- 前端契约：`p3/frontend-contract.json` + 脱敏样例 `p3/data/frontend-samples/`（14 个 JSON）。
