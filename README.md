![MoodFM](assets/MoodFM-GitHub.png)

# NL-003 · MoodFM

**听见喜欢的旋律，就写完这首歌。**
*A local-first personal AI radio — it writes a little background music while you work.*

> **NL-003 · MoodFM**
>
> 2026年12月19日—20日
>
> 最初，只是想让电脑在我工作的时候，替我写一点背景音乐。
>
> 后来，它写出了《旧日来信》，写出了《那时还早》，写出了《窗边微光》。
>
> 我在一个普通的周日夜晚，想起了很多年前教室里的一个人。
>
> 有那么一分钟，我从轻松，到感动，再到感谢曾经的遇见。
>
> 那些音乐此前从未存在过。
>
> 但它们唤起的回忆，一直都在。

Status: **v0.1.0** — a two-day NightLab build (2026-12-19/20), frozen for publication. Not a commercial product and not a general-purpose music model. Everything runs locally on an Apple Silicon Mac; no cloud/paid APIs are used.

---

## 真实产品截图

| | |
|---|---|
| ![Mini Player](assets/screenshot-player.png) | ![为你新写](assets/screenshot-for-you.png) |
| Mini Player + 作品完成提醒（现在听 / 下一首播 / 稍后） | 「为你新写」：自动补充的新曲（初听、立即播放、下一首播放、喜欢、写完这首歌） |
| ![我的作品](assets/screenshot-works.png) | ![灵感草稿](assets/screenshot-draft.png) |
| 我的作品与作品详情（当时的灵感 / 我的记忆 / 回到当时 / 下载 WAV / 音乐明信片） | 固定高度的「写完这首歌」草稿交互（留言作为灵感记录） |

## 示例音频（Sample Tracks）

以下示例来自本项目的真实本地生成结果，转码为 **MP3 192 kbps**（48 kHz 立体声，体积约为原始 WAV 的 1/5）便于试听。仓库共包含 8 个示例 MP3（合计约 25 MB），模型权重、完整曲库与个人数据不随仓库分发。

> **关于在 README 里直接嵌入播放器**：GitHub README 的 HTML 清洗会剥离 `<audio>` / `<video>` 标签（实测渲染为空），也不支持用仓库内相对路径直接内嵌播放器。因此这里提供两件事：① 轻量静态试听页（GitHub Pages，`player.html`，原生 HTML5 `<audio>` 播放器、支持单曲循环/下载）；② 每个示例的 MP3 文件链接。点击「▶ 试听」打开播放器页对应曲目。

| 示例 | 试听 | 时长 | 生成方式 | 文件大小 |
|---|---|---|---|---|
| 《旧日来信》 | [▶ 试听](https://ronfe2.github.io/nightlab-003-moodfm/player.html#old-letter) · [文件](samples/old-letter.mp3) | 1:00 | P1.5 原曲（ACE Music 本地生成，后续"自然续写"与"定向续写"实验的源曲） | 1.4 MB |
| 《那时还早》 | [▶ 试听](https://ronfe2.github.io/nightlab-003-moodfm/player.html#back-then) · [文件](samples/back-then.mp3) | 3:15 | P2 结构化 ABC 大纲新作（人工 65 小节 outline → 本地生成） | 4.7 MB |
| 《窗边微光》 | [▶ 试听](https://ronfe2.github.io/nightlab-003-moodfm/player.html#window-light) · [文件](samples/window-light.mp3) | 1:00 | 自动补曲（预置多样化计划 + 真实本地渲染，无 LLM） | 1.4 MB |
| 《午后书页》 | [▶ 试听](https://ronfe2.github.io/nightlab-003-moodfm/player.html#afternoon-pages) · [文件](samples/afternoon-pages.mp3) | 1:00 | 自动补曲（预置多样化计划 + 真实本地渲染，无 LLM） | 1.4 MB |
| 《林间小径 · 新章》 | [▶ 试听](https://ronfe2.github.io/nightlab-003-moodfm/player.html#forest-path-new-chapter) · [文件](samples/forest-path-new-chapter.mp3) | 3:00 | 默认自然续写（原曲条件 + 切点前 PCM 保留 + 10.24 s 交叉淡化；不调用 LLM） | 4.3 MB |

> 说明：示例音频均为项目产出，仅作能力演示；并非商业音乐发行。原始 WAV 保留在本地私有版本。

## 定向续写对照案例（W1 / W2 / S46）

这是一次**实验性**的定向续写对照（`directed_creation`，默认关闭，不在正式界面启用）：让「续写意图」真正进入 **LM prefix**（而不是只改 DiT caption）。三首均来自同一首原曲《旧日来信》（G2b）、同一 seed 31220、同一切点 46.16 s、同一 180 s 时长、除 LM prefix 文本外其他采样/窗口参数完全相同；切点前 46.16 s 的 music tokens 与 PCM 逐采样一致，46.16–56.4 s 共享 10.24 s 的待处理音频交叉淡化——**建议从 0:56 之后开始对比**（试听页每首都有「跳到 0:56」按钮）。

| 版本 | LM prefix 条件（手工编写） | 试听 | 时长 | 文件大小 |
|---|---|---|---|---|
| **S46 · 原条件对照** | 原曲 caption 原样（自然续写基线） | [▶ 试听](https://ronfe2.github.io/nightlab-003-moodfm/player.html#s46-original) · [文件](samples/s46-original.mp3) | 2:59 | 4.3 MB |
| **W1 · 明快木管** | 轻盈、跳跃、明亮；木管主奏新主题、节奏更活泼、弱化持续大提琴低音、回到温暖安静收尾（保持 78 BPM · D major） | [▶ 试听](https://ronfe2.github.io/nightlab-003-moodfm/player.html#w1-woodwind) · [文件](samples/w1-woodwind.mp3) | 3:00 | 4.3 MB |
| **W2 · 沉静弦乐** | 温暖、沉静、内省；中低音区为主、柔和连贯弦乐 + 克制钢琴、长乐句更稀疏、避免跳跃木管与明亮打击（保持 78 BPM · D major） | [▶ 试听](https://ronfe2.github.io/nightlab-003-moodfm/player.html#w2-calm) · [文件](samples/w2-calm.mp3) | 3:00 | 4.3 MB |

**客观证据（切点后）**：token 一致率 W1 vs S46 = 0.18%、W2 vs S46 = 0.06%、W1 vs W2 = 0.12%（首差均在切点首帧）；latent 差 mean|Δ| ≈ 0.225（仅改 DiT caption 时的 18 倍）；方向代理（S46 / W1 / W2）：中段 onset 密度 3.23 / 3.90 / 3.56 每秒，谱质心 239 / 310 / 261 Hz，后段低频占比 0.714 / 0.501 / 0.721；能量/调性保持原曲方向。

**单用户盲测**：W1/W2/S46 匿名方向判断 **3/3 正确**；评分（1–7，W2/S46/W1）：活泼 2/3/6、明亮 5/5/7、流畅 5/6/6、沉静 6/6/3、接缝 6/6/6、原主题保留 6/6/6、喜好 5/6/6；W1 备注「很可爱的木管，再加上后面的同旋律提琴，很不错」。

> 局限（务必注意）：这是单源曲、单 seed、单用户、每条件单样本的对照；W1/W2 的条件是**手工编写**的 LM prefix，不是 Qwen4 自动生成；`directed_creation` 默认关闭、不在正式界面启用；**不声称用户留言已经能够稳定控制音乐**，Qwen4 自动编制 LM prefix 的效果仍待验证。完整脱敏数据见 [`docs/EXPERIMENTS.md`](docs/EXPERIMENTS.md)。

## 快速开始（Quick Start）

> 模型权重、实验音频与个人数据**不随仓库分发**。仓库包含服务代码、正式前端、配置、实验脚本与公开文档。

### 1. 环境准备

- macOS + Apple Silicon（开发机：M3 Max 40 核 / 64 GB；初始开发于 macOS 15.7.4，系统升级后大部分实验与代码在 **macOS 27.3（Build 26C62，Darwin 27.3.0）** 下完成，并已在新系统下做过本地服务启动与前端加载冒烟验证）
- Python 3.11+（开发用 3.13；建议独立 venv）
- 可选：Node.js（仅重新构建前端时需要）

```bash
git clone https://github.com/ronfe2/nightlab-003-moodfm.git
cd nightlab-003-moodfm
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

### 2. 安装本地音乐模型（ACE Music V1 Flash, MLX 4-bit）

本项目调用 [ACE Music V1 Flash v0.3.2](https://github.com/ace-step/ACE-Step)（commit `9ceb015`）的官方源码与 MLX 4-bit 权重（lm / drafter / DiT / decoder，合计约 10 GB）。请按官方仓库的 MLX 安装说明把源码放到 `ace-music/`、把权重放到 `models/`（`p3/scripts/real_render.py` 与 `p3/app/server.py` 使用 `models/lm-mlx-4bit`、`models/dit`、`models/decoder` 等目录名；可按官方目录结构调整）。模型文件不随本仓库提供。

### 3. 启动

```bash
bash p3/start.sh            # 启动本地服务 http://127.0.0.1:8790
# 浏览器打开 http://127.0.0.1:8790/
bash p3/stop.sh             # 停止
```

- 首次启动会自动初始化 SQLite（`p3/data/moodfm.sqlite3`）并同源托管 `p3/frontend/index.html`。
- 仓库**只包含** `samples/` 下 8 首示例 MP3（5 首常规示例 + W1/W2/S46 定向续写对照）；实验阶段的基线曲目 WAV、曲库种子数据与个人偏好档案（含真实试听评分/留言，保持私有）不包含在内。空库也能启动服务并浏览界面；要获得完整曲库，请用 `p2/p2_run.py` / `p2.5/p25_run.py` / `p3.7/scripts/` 等实验脚本自行生成，或通过 API / SQLite 导入你自己的曲目与元数据（接口见 `p3/API.md`）。
- 可选：`bash p3/start.sh --with-qwen4` 会启动本地 llama.cpp OpenAI-compatible 服务（仅实验性 `directed_creation` 使用，需设置 `QWEN4_SERVE_DIR`）；不启用时普通续写与自动补曲完全不调用 LLM。
- 真实渲染在独立子进程中运行（`p3/scripts/real_render.py`），完成后释放内存。

### 设备与资源要求

| 项 | 说明 |
|---|---|
| 硬件 | Apple Silicon Mac，建议 ≥32 GB 统一内存（开发机 64 GB；加载模型瞬态约 9 GB，渲染中两进程合计约 4.5 GB） |
| 磁盘 | 模型约 10.2 GB + Python 环境约 1 GB + 每首 60 s WAV 约 17 MB；生成中间状态按会话保存 |
| 耗时 | 60 s 曲目冷启动渲染约 52–78 s；180 s 自然续写（warm）约 92–94 s（7 个 DiT 窗口 + decoder） |
| 进程 | 服务为单进程 Python（空闲约 50 MB）；ACE 仅渲染时由子进程加载；可选本地 LLM 仅实验模式按需启动 |
| 平台 | 仅 macOS / Apple Silicon（MLX）；开发机 macOS 15.7.4 → **macOS 27.3**（多数实验与代码在升级后的新系统下完成）；不依赖云端付费 API |

## 已验证能力与实验性能力

### 已验证（本地实跑）

- **离线本地生成**：ACE Music V1 Flash（MLX 4-bit）生成 60 s 器乐；无云端付费 API。
- **默认自然续写（`inspiration_only`）**：用户点「写完这首歌」，可选留一句灵感记录；记录仅作为灵感保存，**不改变音乐条件**。续写沿用原曲原始条件：切点前 PCM 逐采样保留，切点后 10.24 s 原曲线性交叉淡化；180 s 续写与 60 s 曲目共用同一套 `Session/Timeline.fork` 机制。这是默认、正式的创作路径，不依赖 LLM。
- **个人音乐空间**：最近听过（每次聆听独立 PlayEvent + 个人记忆）、我的喜欢（记录心动时间点并「回到当时」）、再听类似、作品列表 / 完整作品播放 / WAV 下载 / 音乐明信片 PNG。
- **自然播放体验**：两首之间约 2.5 s 有效留白（`track_gap_sec`，按上一首尾静音 + 下一首头静音自适应）；手动切歌/选播不等待；等待中暂停不自动播；播放上下文与未读完成提醒持久化（不抢播、不抢焦点、无提示音）。
- **自动补曲（auto radio fill，可手动关闭）**：8 个预置多样化曲目计划（不逐首调 LLM）+ 真实本地渲染；三指标库存（总曲库 / 近期可用候播 / 从未听过新增）；只在玩家活跃时生成、并发 1、本轮/每日上限；完成后进入正式 DJ 候选池并提供「为你新写」入口（初听、立即播放、下一首播放、喜欢、写完这首歌）。
- **新曲优先调度**：未听新曲等待越久优先级越高；连续 2 首历史音乐后优先新曲；多首按到达顺序 FIFO；用户指定插播最优先；「初听」只在真实播放建立 PlayEvent 后改变。
- **数据安全**：收藏/个人留言/创作记录不受缓存清理影响；相同自然续写规格与相同音频（SHA256）去重，重复记录归档保留可恢复关系，不删除用户留言与创作记录。

### 实验性能力（默认关闭，不在正式界面启用）

- **定向续写 `directed_creation`（实验性）**：重建 LM 文本/plan prefix（chat caption 与 plan caption 两处）并保留切点前 music tokens 重新 prefill，尝试让续写意图进入 token 生成。实验证据（**可直接试听**：见上方「定向续写对照案例 W1 / W2 / S46」）：同源同 seed 三向对照（W1 明快木管 / W2 沉静弦乐 / S46 原条件）单用户盲测方向识别 3/3；切点后 token 一致率 0.18% / 0.06%，latent 差约 0.225（caption-only 的 18 倍）。**局限：单源曲、单 seed、单用户、每条件单样本；实验中的条件为手工编写；Qwen4 自动把留言编译为 LM prefix 的效果尚未验证。** 因此不默认开放，也不声称用户留言已能稳定控制音乐；是否启用由使用者决定（`p3/config/directed_creation.json` 或环境变量）。
- **LLM 直接生成 ABC 乐谱**：实测输出过短/重复/无和弦（16 小节、37 音符），正式默认不强制使用。

## 技术架构（Architecture）

```
p3/app/server.py        HTTP API + 同源静态托管 (127.0.0.1:8790) + 调度线程
p3/app/store.py         PlayEvent / Feedback / CreationJob / Work / 队列 / 去重
p3/app/dj.py            选曲打分：情境匹配、近期多样性、疲劳软约束、新曲优先
p3/app/radio.py         自动补曲策略（库存三指标、玩家活跃门控、上限、预置计划池）
p3/app/real_worker.py   真实渲染 worker：写 spec → 子进程 → 质检 → 原子入库
p3/scripts/real_render.py  ACE MLX 真实渲染（Session/Timeline.fork，10.24s 交叉淡化）
p3/app/cut.py           续写切点规则（60%–90% 区间 + onset/乐句代理；G2b 默认 46.16 s）
p3/app/llm.py           可选本地 LLM 适配（仅实验性 directed_creation）
p3/frontend/index.html 同源正式前端（app.js 控制器）
p3/config/*.json        电台计划池、补曲策略、留白、实验开关
```

- 数据层：SQLite 单文件（tracks / play_events / preferences / feedback / creation_jobs / works / play_queue / cache_entries / job_messages / context_snapshots / events / kv）。
- 设计要点：
  - **自然续写与接缝**：`Timeline.fork` 保留切点前 latent/PCM；`pending` 256 帧（10.24 s）线性交叉淡化。
  - **控制力消融**：仅修改 DiT `condition.caption` 时 music tokens 100% 不变、latent 差 mean|Δ|≈0.012、波形相关 0.9997+ → 控制必须进入 LM prefix，而不是只改 DiT caption。
  - **偏好机制**：大提琴 / 高音钢琴仅为「近期疲劳」软偏好（DJ 软降权），不是硬禁止；只有用户明确禁止才作为硬校验。
  - **自然留白**：`wait = max(0, 2.5 − 上一首尾静音 − 下一首头静音)`；未知用默认值；不修改原始 WAV、不做跨曲交叉淡化。
  - **去重**：自然续写同规格（同曲/同切点/同 seed/同时长）与最终 WAV SHA256 相同均不重复生成/存储，记录归档关联保留。
- 隐私：服务只绑定 `127.0.0.1`；SQLite、音频、生成中间状态、日志均在本地；无遥测、无外部账号、无定时任务。

## 关键实验（Key Experiments）

完整脱敏摘要见 [`docs/EXPERIMENTS.md`](docs/EXPERIMENTS.md)，关键决策见 [`docs/DECISIONS.md`](docs/DECISIONS.md)。

1. **自然续写与 10.24 s 交叉淡化**：三切点对照（约 37 / 46 / 52 s）中 46.16 s 接缝主观最自然；保留全部前缀 PCM 是接缝自然的关键机制。
2. **DiT caption 控制失效**：仅替换 `condition.caption` 的对照中 music tokens 100% 相同、latent 差 ≈0.012、波形相关 0.9997+；说明必须重建 LM prefix 才能影响旋律/配器。
3. **重建 LM prefix 定向续写对照（W1 / W2 / S46）**：切点后 token 一致率 0.18% / 0.06%；客观方向代理（onset 密度 3.23 / 3.90 / 3.56；谱质心 239 / 310 / 261 Hz；后段低频占比 0.714 / 0.501 / 0.721）与单用户盲测方向判断 3/3 一致；**单源曲、单 seed、单用户、单样本，不构成稳定控制结论**。
4. **自动补曲 2 首实测**：预置计划不调用 LLM，真实 ACE 渲染单首约 52–78 s；库存三指标/玩家活跃门控/并发 1/上限生效；新曲通过「为你新写」可直接播放。
5. **自然留白**：目标 2.5 s，实测 2.04 s（上一首尾静音 0 + 下一首头静音 0.44）；手动切歌/暂停/刷新边界通过。
6. **去重**：相同规格自然续写两次渲染 SHA256 完全一致 → 归档重复记录 + 规格/SHA256 去重。
7. **LLM ABC 乐谱**：与人工 65 小节/7 段大纲相比，LLM 输出的 16 小节 ABC 简单重复、覆盖不足；正式默认不强制使用。

## 已知限制（Known Limitations）

- 单用户、本地、单机实验项目；主观听感与三向盲测均来自单一样本，不能外推为普遍结论或永久偏好。
- 续写保留原曲 BPM / 调性 / 织体骨架；ABC 乐谱仅用于新作；`directed_creation` 为默认关闭的实验能力。
- 自动补曲依赖本地算力（60 s 曲目渲染约 52–78 s，内存峰值约 4.5–9 GB），计划池有限（8 个预置计划），仅玩家活跃时生成。
- 仓库不包含模型权重与实验音频，首次使用需按第 2 步准备 ACE Music 与模型；基线曲库需自行用实验脚本生成或导入。
- 公网分享链接/二维码、原生 Widget、多用户同步不在 v0.1.0 范围；不自动发布/不自动运营。
- 界面文案以中文为主；部分标签/标题为中文自然命名；未做完整国际化。
- 更细的已知问题见 [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md)。

## 数据、许可与第三方（Data, License & Third-party）

- **本仓库不包含**：模型权重（约 10 GB）、生成/运行缓存、原始 WAV/实验音频（仅含 `samples/` 下 8 首演示 MP3）、SQLite 用户数据库、私人留言与个人记忆、真实偏好档案、个人路径/内部 URL/身份信息/密钥、未确认许可的第三方原型页面。
- **第三方资源**：ACE Music（源码与权重）、可选本地 LLM（llama.cpp / Ollama）、Python 依赖均不随本仓库打包；安装与使用请遵循各自许可。详见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。
- **本项目代码与示例音频**：代码见 [`LICENSE`](LICENSE)（MIT）；`samples/` 中的 8 首 MP3 为本项目本地生成产出，仅作能力演示使用。
- 题记经作者本人授权公开；其余个人留言、个人记忆、真实偏好档案与原始用户反馈保持私有。

## NightLab

NL-003 · MoodFM 是 [NightLab](https://github.com/ronfe2) 周末个人 Hackathon 的第三期（NL-001 Player Scope、NL-002 Chunk Reflex、NL-003 MoodFM）。以个人兴趣、技术探索与创造体验为核心，不依据流量决定选题；分享不是强制交付。

*2026-12-19/20 · v0.1.0*

<!-- nightlab:begin -->

---

![夜航 NightLab](assets/NightLab-banner.png)

**夜航是我留给好奇心的周末。**

我会挑一个自己真想弄明白的问题，趁周末夜里有几个小时空闲，和 AI 一起做出一个能亲手试试的东西。尽量在自己的电脑上跑，自己做第一个用户。收工时，把做出来的东西、踩过的坑和没想明白的地方一起放在这里。

选题只凭兴致。要是你也好奇，欢迎上船。

[001 · PlayerScope](https://github.com/ronfe2/nightlab-001-playerscope)　·　[002 · Chunk Reflex](https://github.com/ronfe2/nightlab-002-chunk-reflex)　·　[003 · MoodFM](https://github.com/ronfe2/nightlab-003-moodfm)

<!-- nightlab:end -->
