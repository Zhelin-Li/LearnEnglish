# LearnEnglish

一个本地运行的 **雅思阅读 7.5+ 极速回忆与同义替换** Web 应用（Flask + 浏览器前端），把「极速背诵 / 记生词与同义词 / 词库管理」收在一个页面里。
所有学习记录（`Words.md`、`progress.json`、`srs.json`、`examples.json`、`paraphrases.json`）均保存在 `data_dir.txt` 指定的云同步数据目录中，方便多端同步。

## 快速开始

```bash
pip install -r requirements.txt
python app.py
```

启动后浏览器会自动打开 <http://127.0.0.1:5050>（默认使用 `5050` 端口以避开 macOS AirPlay 占用的 `5000`，可用 `LE_PORT` 覆盖）。

数据目录的解析顺序（见 [core/paths.py](core/paths.py)）：环境变量 `LEARNENGLISH_DATA_DIR` → 仓库根目录的 `data_dir.txt`（每机器一份、不进 git）→ 仓库内的 `Data/`（兜底，不进 git）。若目标目录中 `Words.md` 尚未同步就绪，服务会主动报错失败，避免误建空文件覆盖云盘数据。

> AI 例句与雅思同义替换走 DeepSeek 在线 API（默认模型 `deepseek-flash`，可通过 `API_BASE_URL` / `API_MODEL` 覆盖）。API key 解析顺序：仓库根目录 `API.txt` → 环境变量 `API_KEY`。未配置时其余功能照常离线可用。设 `LE_NO_BROWSER=1` 可禁止启动时自动打开浏览器。

## 三大功能

### 1. 背诵 (Recite) — 面向阅读流畅度的极速主动回忆

- **防逾期复习 + 每日目标动态补齐**：到期复习词**全部纳入、不设上限**（确保不逾期）；每日按目标总词量（默认 60 词）动态补足新词（单日自动新词上限 40 词，复习词已达 60+ 时当天自动 0 新词）；完成页还支持随时点击「再学 20 个新词 →」主动加餐。
- **两种题型**：
  - **极速回忆（主模式）**：正面仅展示裸英文单词 + 真人发音（隐藏例句避免语境拐杖）；按 `空格 / Enter` 翻面核对中文释义、**雅思同义替换芯片（`↔`）**、熟词僻义提示与高亮 AI 例句。
  - **语境盲读（错词 / 错词重刷）**：上次选「不认识」的词在下次复习时、以及当天重考轮，正面直接展示 14–24 词地道外刊/科技语境例句（高亮目标词），训练在真实语境中解码词义与核心搭配。
- **三级流畅度分级与 SRS**：
  - `1 / ←` **不认识**：SRS 归零（明天重考），下次复习改用语境盲读。
  - `2 / 空格` **犹豫**：反应慢（> 1.5s），保持 1–3 天短间隔强化反应速度。
  - `3 / Enter` **秒懂**：SRS 升级 `1 → 3 → 7 → 15 → 30 → 60 → 120` 天。
- **跨平台真人语音**：后端采用 `edge-tts`（微软神经美音 `en-US-AvaNeural`）+ 有道词典 HTTPS 容灾 + 本机磁盘缓存 + 前端静默预加载，断网时回退至精选系统人声。

### 2. 记录生词 (Add)

输入 `英文` + `释义` + 可选 `雅思同义替换（逗号分隔）`，追加进 `Words.md` 并同步写入 `paraphrases.json`：
- 若该词已存在：不重复添加，合并新录入的同义词，按「不认识」处理并安排明天复习。

### 3. 词库与统计 (Words)

查看总词量、已学词数与今日到期统计；支持按英文、中文释义及同义替换实时检索，行内编辑拼写、释义与同义词（修改英文拼写会自动迁移 `srs.json`、`progress.json`、`paraphrases.json` 并刷新例句缓存）。

## 项目结构

```
app.py              Flask 后端（API + 静态文件服务）
core/
  paths.py          数据目录解析与本地跨进程文件锁
  examples.py       AI 雅思例句与同义替换生成（DeepSeek API）
  tts.py            跨平台神经网络语音合成与本机缓存（edge-tts + 有道容灾）
  recite.py         词库解析 / 极速回忆与语境盲读 / 三级 SRS / 防积压调度
static/
  index.html        单页界面（背诵 / 记录 / 词库）
  style.css         Apple 风格设计（明暗主题、WCAG AA 对比度）
  app.js            前端交互（极速回忆闪卡、快捷键、多级容灾朗读）
tools/
  proofread.py      AI 校对词库（拼写 / 词性），--apply 安全写回并同步状态
  test_verdict.py   回归测试（三级 SRS / 队列防积压 / Flask 端到端测试）
数据目录（由 data_dir.txt 指定，云盘同步）
  Words.md          单词库（Markdown 表格，可手工编辑）
  progress.json     当日背诵进度（自动维护）
  srs.json          间隔重复调度（自动维护）
  examples.json     AI 例句缓存（自动维护）
  paraphrases.json  雅思同义替换与考点提示（自动维护）
```

## 回归测试与校对

```bash
python tools/test_verdict.py        # 端到端回归测试（不碰真实数据）
python tools/proofread.py           # 只报告拼写 / 词性问题
python tools/proofread.py --apply   # 在线安全写回修正
```
