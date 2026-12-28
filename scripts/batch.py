"""面经工程的批次处理命令（供对话式 agent 会话调用）。"""

import argparse
import hashlib
import json
import msvcrt
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from audio import DEFAULT_MODEL, transcribe, transcript_path

ROOT = Path(__file__).resolve().parents[1]
BATCHES = ROOT / "data" / "batches"
REVISION = "4de26bb136282e078d3644449c5ec959853a7ab5"
MANIFEST = "download_manifest.jsonl"
KINDS = {"video": "video", "note": "gallery"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def inside(directory, relative):
    path = (directory / relative).resolve()
    if not path.is_relative_to(directory.resolve()):
        raise ValueError("路径超出预期目录")
    return path


@contextmanager
def batch_lock(batch):
    batch.mkdir(parents=True, exist_ok=True)
    with (batch / ".lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise ValueError("该批次正在运行，请等待当前命令完成") from exc
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def read_sources(batch):
    sources = read_json(batch / "来源.json")["works"]
    if not isinstance(sources, list) or not sources:
        raise ValueError("来源清单缺少作品")
    ids = set()
    for work in sources:
        work_id = work["id"]
        kind = work["kind"]
        if kind not in KINDS or not re.fullmatch(r"(?:\d{18,20}|local-[a-f0-9]{64})", work_id):
            raise ValueError("作品 ID 或媒体类型无效")
        if work_id in ids:
            raise ValueError(f"来源清单存在重复作品 {work_id}")
        ids.add(work_id)
        if work.get("local_files"):
            for file in work["local_files"]:
                inside(batch / "媒体", file)
        elif (
            work.get("url") != f"https://www.douyin.com/{kind}/{work_id}"
            or work.get("detail_verified") is not True
            or not all(isinstance(work.get(field), str) and work[field].strip() for field in ("title", "author"))
        ):
            raise ValueError(f"作品 {work_id} 缺少已核验的原帖信息")
    return sources


def resolve_media(batch, work, manifest):
    media = batch / "媒体"
    work_id = work["id"]
    paths = work.get("local_files")
    if not paths:
        row = manifest.get(work_id)
        if row is None:
            return []
        if (
            row["media_type"] != KINDS[work["kind"]]
            or row["author_name"] != work["author"]
            or (work.get("title_check") and work["title_check"] not in row.get("desc", ""))
        ):
            raise ValueError(f"下载清单与已核验作品不符 {work_id}")
        paths = row["file_paths"]
        if not paths or [Path(name).name for name in paths] != row["file_names"]:
            raise ValueError(f"下载清单文件名与路径不符 {work_id}")
    files = [inside(media, file) for file in paths]
    count = work.get("expected_files", 1 if work["kind"] == "video" else None)
    if count is not None and len(files) != count:
        return []
    if len(files) != len(set(files)) or not all(file.is_file() and file.stat().st_size > 0 for file in files):
        return []
    return files


def media_manifest(batch):
    path = batch / "媒体" / MANIFEST
    return {str(row["aweme_id"]): row for row in read_lines(path)} if path.is_file() else {}


def downloader_environment():
    primary = os.environ.get("DOUYIN_DL_HOME")
    if not primary:
        primary = Path.home() / "AppData" / "Local" / "DouyinInterviewCLI" / "config"
    account = Path(primary).resolve()
    if not (account / "cookies.json").is_file():
        raise ValueError("未找到下载器的本地登录会话，请按运行文档登录")
    environment = dict(os.environ, DOUYIN_DL_HOME=str(account), PYTHONUTF8="1")
    environment.pop("DOUYIN_COOKIE", None)
    environment.pop("PYTHONPATH", None)
    browser_deps = ROOT / ".runtime" / "browser-deps"
    if browser_deps.is_dir():
        environment["PYTHONPATH"] = str(browser_deps)
    return environment


def downloader_command():
    runtime = ROOT / ".runtime" / "python" / "Scripts" / "python.exe"
    vendored = ROOT / "vendor" / "douyin-downloader"
    if not runtime.is_file() or not (vendored / "run.py").is_file():
        raise ValueError("下载器运行环境未安装，见运行环境文档")
    if (vendored / ".git").exists():
        revision = subprocess.check_output(["git", "-C", str(vendored), "rev-parse", "HEAD"], text=True).strip()
        if revision != REVISION:
            raise ValueError("下载器版本与已验收提交不一致")
        changes = subprocess.check_output(["git", "-C", str(vendored), "status", "--porcelain",
                                           "--untracked-files=no"], text=True)
        if changes.strip():
            raise ValueError("下载器工作树存在修改，请核对后再下载")
    else:
        marker = vendored / "UPSTREAM_COMMIT"
        if not marker.is_file() or marker.read_text(encoding="utf-8").strip() != REVISION:
            raise ValueError("下载器版本与已验收提交不一致")
    return vendored, [str(runtime), "-B", "-X", "utf8", "run.py"]


def download(batch, works):
    manifest = media_manifest(batch)
    pending = [work for work in works if not work.get("local_files") and not resolve_media(batch, work, manifest)]
    if not pending:
        return {"requested": 0, "existing": len(works)}
    vendored, command = downloader_command()
    command += ["-c", str(ROOT / "config" / "download.yml"), "-p", str(batch / "媒体")]
    for work in pending:
        command.extend(["-u", work["url"]])
    process = subprocess.run(command, cwd=vendored, env=downloader_environment(), stdin=subprocess.DEVNULL,
                             capture_output=True, timeout=120 + 90 * len(pending))
    manifest = media_manifest(batch)
    missing = [work["id"] for work in pending if not resolve_media(batch, work, manifest)]
    outcome = {"requested": len(pending), "downloaded": len(pending) - len(missing),
               "missing": missing, "downloader_exit": process.returncode}
    write_json(batch / "下载状态.json", outcome)
    if missing:
        raise ValueError(f"下载未完成，已保留成功文件。缺少作品 {', '.join(missing)}")
    return outcome


def inspect_photo(file):
    from PIL import Image

    if file.suffix.lower() not in IMAGE_SUFFIXES:
        raise ValueError("图文文件扩展名不受支持")
    with Image.open(file) as image:
        image.verify()
    with Image.open(file) as image:
        image.load()
        return {"format": image.format, "width": image.width, "height": image.height}


def inspect_video(file):
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                            "format=duration:stream=codec_type,codec_name", "-of", "json", str(file)],
                           capture_output=True, check=True, timeout=30)
    data = json.loads(probe.stdout)
    if {"audio", "video"} - {stream["codec_type"] for stream in data["streams"]}:
        raise ValueError("视频缺少音频流或视频流")
    duration = float(data["format"]["duration"])
    if not 0 < duration < float("inf"):
        raise ValueError("视频时长无效")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(file),
                    "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
                   capture_output=True, check=True, timeout=max(120, 2 * duration))
    return {"duration_s": duration, "streams": data["streams"], "ffmpeg_full_decode": True}


def verify(batch, works):
    verified = []
    manifest = media_manifest(batch)
    first_by_digest = {}
    for work in works:
        result = {**work, "files": []}
        try:
            files = resolve_media(batch, work, manifest)
            count = work.get("expected_files", 1 if work["kind"] == "video" else None)
            if not files or (count is not None and len(files) != count):
                raise ValueError("媒体缺失或文件数不符")
            for position, file in enumerate(files, 1):
                info = {"path": file.relative_to(batch).as_posix(), "sha256": sha256(file),
                        "bytes": file.stat().st_size, "position": position}
                if work["kind"] == "note":
                    if not work.get("local_files") and file.stem != f"{work['id']}_{position}":
                        raise ValueError("图文顺序与作品 ID 不符")
                    info.update(inspect_photo(file))
                else:
                    if not work.get("local_files") and file.stem != work["id"]:
                        raise ValueError("视频文件名与作品 ID 不符")
                    info.update(inspect_video(file))
                first = first_by_digest.setdefault(info["sha256"], info["path"])
                if first != info["path"]:
                    info["same_content_as"] = first
                result["files"].append(info)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            result.update(status="failed", error=str(exc))
        else:
            result["status"] = "verified"
        verified.append(result)
    write_json(batch / "文件校验.json", {"works": verified})
    return verified


def status(batch, works):
    check = batch / "文件校验.json"
    results = {row["id"]: row["status"] for row in read_json(check)["works"]} if check.is_file() else {}
    report = []
    for work in works:
        work_id = work["id"]
        item = {"id": work_id, "kind": work["kind"], "media": results.get(work_id, "pending"),
                "structured": all((batch / "结构化面经" / f"{work_id}.{suffix}").is_file()
                                  for suffix in ("md", "json"))}
        if work["kind"] == "video":
            folder = batch / "转写文本"
            plan_path = folder / f"{work_id}.转写计划.json"
            plan = read_json(plan_path) if plan_path.is_file() else {}
            # 历史批次使用当时的模型，不受当前环境配置变更影响。
            raw = transcript_path(folder, work_id, plan.get("model", DEFAULT_MODEL))
            expected = plan.get("segments")
            successes = {row["segment"] for row in read_lines(raw) if row["status"] == "success"} if raw.is_file() else set()
            item["transcription"] = {"successful_segments": len(successes), "expected_segments": expected,
                                     "corrected": (folder / f"{work_id}.上下文校正.txt").is_file()}
        report.append(item)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", help="data/batches 下的批次名")
    parser.add_argument("step", choices=("download", "verify", "transcribe", "status"))
    parser.add_argument("--work", help="只转写指定作品 ID")
    parser.add_argument("--upload-audio", action="store_true", help="本次已获得发送该作品音频的授权")
    args = parser.parse_args()
    try:
        batch = inside(BATCHES, args.batch)
        if batch.parent != BATCHES.resolve() or not batch.is_dir():
            raise ValueError("批次必须是 data/batches 下已有的单级目录")
        works = read_sources(batch)
        if args.step == "status":
            result = status(batch, works)
        else:
            with batch_lock(batch):
                if args.step == "download":
                    result = download(batch, works)
                elif args.step == "verify":
                    result = verify(batch, works)
                    if any(work["status"] != "verified" for work in result):
                        print(json.dumps(result, ensure_ascii=False))
                        return 1
                    result = [{"id": work["id"], "files": len(work["files"]), "status": work["status"]} for work in result]
                else:
                    receipts = read_json(batch / "文件校验.json")["works"]
                    selected = [work for work in works if work["kind"] == "video" and
                                (args.work is None or work["id"] == args.work)]
                    if args.work and not selected:
                        raise ValueError("指定作品不在本批视频中")
                    if args.upload_audio and not args.work:
                        raise ValueError("上传音频需通过 --work 指定已获授权的作品")
                    verified = {item["id"]: item for item in receipts if item["status"] == "verified"}
                    result = []
                    for work in selected:
                        if work["id"] not in verified:
                            raise ValueError(f"作品 {work['id']} 尚未通过文件校验")
                        (file,) = verified[work["id"]]["files"]
                        source = inside(batch / "媒体", Path(file["path"]).relative_to("媒体"))
                        if sha256(source) != file["sha256"]:
                            raise ValueError("媒体已变更，请重新校验")
                        result.append(transcribe(source, batch / "转写文本", work["id"],
                                                 file["sha256"], args.upload_audio, ROOT.parent / ".env"))
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"批次处理失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
