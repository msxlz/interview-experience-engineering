"""在本地分段，并对已授权的音频执行 ASR 转写。

内置实现为智谱 GLM-ASR-2512（无热词）；更换其他服务只需替换 settings() 与 send_segment()。
"""

import io
import json
import os
import re
import subprocess
import time
import wave
from urllib.parse import urlsplit

DEFAULT_MODEL = "glm-asr-2512"
RATE = 16000
MAX_SAMPLES = 29 * RATE


def get_audio(source):
    result = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(source), "-vn",
                             "-af", "silencedetect=noise=-35dB:d=0.40", "-ac", "1", "-ar", str(RATE),
                             "-f", "s16le", "pipe:1"], capture_output=True, check=True)
    samples = len(result.stdout) // 2
    if not samples:
        raise ValueError("视频未提取到音频")
    pauses = []
    start = None
    markers = re.findall(r"silence_(start|end):\s*(-?\d+(?:\.\d+)?)", result.stderr.decode(errors="replace"))
    for label, seconds in markers:
        if label == "start":
            start = float(seconds)
        elif start is not None:
            pauses.append(round(RATE * (start + float(seconds)) / 2))
            start = None
    bounds = [0]
    while samples - bounds[-1] > MAX_SAMPLES:
        start = bounds[-1]
        options = [pause for pause in pauses if start + 18 * RATE <= pause <= start + MAX_SAMPLES]
        bounds.append(max(options, default=start + 28 * RATE))
    bounds.append(samples)
    return result.stdout, list(zip(bounds, bounds[1:]))


def as_wave(pcm, start, end):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        writer.writeframes(pcm[start * 2:end * 2])
    return buffer.getvalue()


def settings(dotenv):
    names = {"ZHIPUAI_API_KEY", "ZHIPUAI_BASE_URL"}
    configured = {}
    if dotenv.is_file():
        for line in dotenv.read_text(encoding="utf-8-sig").splitlines():
            name, separator, value = line.partition("=")
            if separator and name.strip() in names:
                configured[name.strip()] = value.strip().strip("\"'")
    key = os.environ.get("ZHIPUAI_API_KEY") or configured.get("ZHIPUAI_API_KEY")
    base = (os.environ.get("ZHIPUAI_BASE_URL") or configured.get("ZHIPUAI_BASE_URL") or
            "https://open.bigmodel.cn/api/paas/v4").rstrip("/")
    target = urlsplit(base)
    if (
        not key or target.scheme != "https" or target.hostname not in {"open.bigmodel.cn", "api.z.ai"}
        or target.username or target.password or target.query or target.fragment or target.port not in {None, 443}
    ):
        raise ValueError("智谱密钥或 HTTPS 服务地址未正确配置")
    return key, base + "/audio/transcriptions"


def validate_model(model):
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", model):
        raise ValueError("ASR_MODEL 配置无效")
    return model


def transcript_path(folder, work_id, model):
    return folder / f"{work_id}.{validate_model(model).upper()}.无热词.jsonl"


def model_name(dotenv):
    """读取 ASR_MODEL（也兼容旧的 ZHIPUAI_ASR_MODEL），缺省为内置的 glm-asr-2512。"""
    configured = {}
    if dotenv.is_file():
        for line in dotenv.read_text(encoding="utf-8-sig").splitlines():
            name, separator, value = line.partition("=")
            if separator and name.strip() in {"ASR_MODEL", "ZHIPUAI_ASR_MODEL"}:
                configured[name.strip()] = value.strip().strip("\"'")
    model = (os.environ.get("ASR_MODEL") or os.environ.get("ZHIPUAI_ASR_MODEL") or
             configured.get("ASR_MODEL") or configured.get("ZHIPUAI_ASR_MODEL") or DEFAULT_MODEL).strip()
    return validate_model(model)


def send_segment(session, endpoint, wav, model):
    import requests

    for attempt in range(3):
        try:
            response = session.post(endpoint, files={"file": ("audio.wav", wav, "audio/wav")},
                                    data={"model": model}, timeout=(8, 35), allow_redirects=False)
            status = response.status_code
            if status == 200:
                text = response.json().get("text")
                if isinstance(text, str):
                    return status, text
            elif status < 500 and status not in {408, 429}:
                return status, None
        except (requests.RequestException, ValueError) as exc:
            status = type(exc).__name__
        if attempt < 2:
            time.sleep(2 ** attempt)
    return status, None


def checkpoints(path):
    completed = {}
    if not path.is_file():
        return completed
    lines = path.read_bytes().splitlines(keepends=True)
    for index, line in enumerate(lines):
        try:
            row = json.loads(line)
        except ValueError:
            if index != len(lines) - 1 or line.endswith(b"\n"):
                raise ValueError("转写分段记录损坏") from None
            # 中断可能留下一条尚未写完的尾行，保留所有已提交的完整行。
            with path.open("r+b") as stream:
                stream.truncate(sum(map(len, lines[:index])))
            break
        if row["status"] == "success":
            completed[row["segment"]] = row
        if index == len(lines) - 1 and not line.endswith(b"\n"):
            with path.open("ab") as stream:
                stream.write(b"\n")
    return completed


def is_complete(rows, plan):
    if set(rows) != set(range(1, plan["segments"] + 1)) or not rows:
        return False
    position = 0
    for index in range(1, len(rows) + 1):
        row = rows[index]
        if row["start_sample"] != position or not 0 < row["end_sample"] - position <= MAX_SAMPLES:
            return False
        position = row["end_sample"]
    return position == round(plan["duration_s"] * RATE)


def format_text(path, rows, bounds):
    lines = []
    for index, (start, end) in enumerate(bounds, 1):
        row = rows.get(index)
        text = row["text"] if row else "【待转写】"
        lines.append(f"[{index:03d} {start / RATE:.2f}s–{end / RATE:.2f}s] {text}")
    draft = path.with_suffix(".txt.tmp")
    draft.write_text("\n".join(lines) + "\n", encoding="utf-8")
    draft.replace(path)


def transcribe(source, out, work_id, digest, allow_upload, dotenv):
    model = model_name(dotenv)
    raw = transcript_path(out, work_id, model)
    plain = raw.with_suffix(".txt")
    plan_path = out / f"{work_id}.转写计划.json"
    identity = {"work_id": work_id, "model": model, "hotwords": False, "sample_rate": RATE, "sha256": digest}
    plan = json.loads(plan_path.read_text(encoding="utf-8")) if plan_path.is_file() else None
    if (plan and any(plan.get(key) != value for key, value in identity.items())) or (raw.is_file() and not plan):
        raise ValueError("已有转写记录与当前视频或模型不匹配，请另开批次保留旧结果")
    rows = checkpoints(raw)
    if plan and is_complete(rows, plan):
        if not plain.is_file():
            format_text(plain, rows, [(rows[i]["start_sample"], rows[i]["end_sample"]) for i in sorted(rows)])
        return {"id": work_id, "reused": len(rows), "uploaded": 0}
    if not allow_upload:
        raise ValueError(f"作品 {work_id} 有待转写音频，须在会话中确认本次音频上传授权")

    import requests

    key, endpoint = settings(dotenv)
    pcm, bounds = get_audio(source)
    count = len(bounds)
    if plan and (plan["segments"] != count or round(plan["duration_s"] * RATE) != bounds[-1][1]):
        raise ValueError("分段方案已变化，请另开批次保留旧结果")
    for index, row in rows.items():
        if not 1 <= index <= count or (row["start_sample"], row["end_sample"]) != bounds[index - 1]:
            raise ValueError("已有分段坐标与当前分段方案不匹配")
    out.mkdir(parents=True, exist_ok=True)
    if plan is None:
        plan = {**identity, "segments": count, "duration_s": bounds[-1][1] / RATE}
        temporary = plan_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(plan_path)
    reused = len(rows)
    with requests.Session() as session, raw.open("a", encoding="utf-8") as log:
        session.headers["Authorization"] = f"Bearer {key}"
        for index, (start, end) in enumerate(bounds, 1):
            if index in rows:
                continue
            status, text = send_segment(session, endpoint, as_wave(pcm, start, end), model)
            row = {"segment": index, "start_sample": start, "end_sample": end,
                   "start_s": round(start / RATE, 3), "end_s": round(end / RATE, 3),
                   "status": "failed" if text is None else "success", "http_status": status,
                   "text": "" if text is None else text}
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
            log.flush()
            os.fsync(log.fileno())
            if text is None:
                format_text(plain, rows, bounds)
                raise ValueError(f"第 {index} 段转写失败，状态 {status}，已保存 {len(rows)}/{count} 段")
            rows[index] = row
            if index == 1 or index % 10 == 0 or index == count:
                print(f"语音转写 {len(rows)}/{count}", flush=True)
    format_text(plain, rows, bounds)
    return {"id": work_id, "reused": reused, "uploaded": count - reused}
