# 面经工程（Interview Experience Engineering）

一套面向抖音面经作品的工程化工作流：给定作品链接（或本地素材），完成下载、文件校验、音频转写（ASR）、上下文校正、结构化整理与批次汇总。

**本仓库只包含脚本与工作流文档，不包含任何采集到的面经素材或数据**（`data/` 已被 `.gitignore` 忽略）。

## 仓库内容

- `scripts/batch.py`：批次处理命令（`download` / `verify` / `transcribe` / `status`）
- `scripts/audio.py`：音频切段与 ASR 转写（分段 JSONL、断点续跑；内置实现为智谱 GLM-ASR-2512，可替换 `settings()`/`send_segment()` 接入其他服务）
- `vendor/douyin-downloader/`：随仓库内嵌的第三方下载器（上游 jiji262/douyin-downloader，固定提交 `4de26bb`，MIT）
- `config/download.yml`、`config/downloader-requirements.txt`：下游下载器配置与依赖
- [工作流.md](工作流.md)：通用批次工作流（来源筛选、批次控制、内容整理、交付规范）
- [profile.example.md](profile.example.md)：个人偏好模板；复制为 `profile.local.md` 后修改（该文件已被忽略，可自定义目标方向、城市和统计口径）
- [运行环境.md](运行环境.md)：环境恢复、下载器固定提交、本地会话与 ASR 说明
- [AGENTS.md](AGENTS.md)：给 Codex 等对话式 agent 的项目执行约定
- `.env.example`：转写服务配置模板（内置智谱实现示例）
- [LICENSE](LICENSE)：MIT License

## 环境要求

- Windows（脚本使用 `msvcrt` 文件锁）、Python 3.13+、Git、FFmpeg / FFprobe
- Python 依赖：`Pillow==13.0.0`、`requests==2.33.1`；下载器依赖见 `config/downloader-requirements.txt`
- 下载器：已内嵌在 `vendor/douyin-downloader/`（上游 <https://github.com/jiji262/douyin-downloader>，固定提交 `4de26bb136282e078d3644449c5ec959853a7ab5`，MIT 许可，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）
- 已登录的抖音下载器会话（默认 `AppData/Local/DouyinInterviewCLI/config/cookies.json`）与所选 ASR 服务的 API Key（内置实现使用智谱开放平台）

## 快速开始

1. 按 [运行环境.md](运行环境.md) 恢复 Python 环境、安装依赖（下载器已随仓库提供）。
2. 配置转写服务：复制 `.env.example` 到工程的上一级目录 `.env`（与 `面经工程/` 同级，例如 `../.env`）或设置同名环境变量（环境变量优先）。内置实现为智谱 GLM-ASR-2512（作者自用），填写 `ZHIPUAI_API_KEY` 即可；可选 `ASR_MODEL` 覆盖模型。若使用其他 ASR 服务，修改 `scripts/audio.py` 的 `settings()` 与 `send_segment()` 两个函数。
3. （可选）复制 `profile.example.md` 为 `profile.local.md` 填写个人筛选偏好与统计口径（不入库、可随时改）。
4. 将 [来源.example.json](来源.example.json) 复制到新批次目录 `data/batches/<批次名>/` 并改名为 `来源.json`。示例为虚构占位数据，删除不用的条目，按[工作流](工作流.md#来源与批次控制)核验并替换后再下载。
5. 从工程根目录执行：

```bash
python -B -X utf8 scripts/batch.py <批次名> download
python -B -X utf8 scripts/batch.py <批次名> verify
python -B -X utf8 scripts/batch.py <批次名> transcribe --work <作品ID> --upload-audio   # 需先确认授权上传该作品音频
python -B -X utf8 scripts/batch.py <批次名> status
```

`transcribe` 仅发送 `--work` 指定作品提取的 16 kHz 单声道音频段至所配置的转写服务（内置实现为智谱 GLM-ASR-2512，无热词）；默认复用已完成结果，支持断点续跑。

## 数据目录

`data/` 保存批次的来源清单、媒体文件、校验记录、转写文本、结构化面经与汇总，默认被 `.gitignore` 忽略。采集的面经素材版权归原作者所有，本仓库不随代码分发。

## 许可与合规

- 本仓库代码与文档采用 [MIT License](LICENSE)。
- 第三方下载器 `douyin-downloader` 已内嵌于 `vendor/douyin-downloader/`，采用 MIT License（Copyright (c) 2026 jiji262），许可证原文保留在该目录 `LICENSE` 中，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)；使用时请遵守其许可与抖音平台规则。
- 使用转写功能前请阅读并遵守所选 ASR 服务（内置实现为智谱开放平台）的条款与计费规则。
