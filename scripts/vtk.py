#!/usr/bin/env python3
"""Prepare Bilibili evidence and export notes authored by an Agent Skills host."""

import argparse
import importlib.metadata
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import bilibili
from evidence import (
    chunk_ranges, citation, clock, cues_from_rows, gap_ranges, plain_md,
    read_subtitles, timestamp_seconds, transcript_markdown, write_json,
)

CACHE_VERSION = 1
FENCE = chr(96) * 3
CATEGORIES = ("理论课程", "实操教程", "商业案例", "观点访谈")
CATEGORY_FOLDERS = {"观点访谈": "01-观点访谈"}


def emit(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def diagnostic(error):
    return re.sub(r"https?://\S+", "[URL]", str(error)).strip()[:500]


def local_command(command, *, timeout=None):
    result = subprocess.run(
        command, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    if result.returncode:
        message = result.stderr.strip().splitlines()
        raise ValueError(diagnostic(message[-1] if message else f"退出码 {result.returncode}"))
    return result.stdout.strip()


def cached_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def cached_video(args, *, online=False):
    identity, linked_part = bilibili.parse_source(args.source, resolve_short=online)
    if not online and not identity.startswith("BV"):
        raise ValueError("离线命令请使用 prepare 返回的标准 BV 链接。")
    cached = args.cache / identity / "video.json"
    if cached.is_file() and not (online and args.refresh):
        meta = cached_json(cached)
    elif online:
        meta = bilibili.metadata(identity)
        write_json(args.cache / meta["id"] / "video.json", meta)
    else:
        raise ValueError("没有找到缓存，请先用 prepare 获取正文。")
    part = args.part or linked_part
    if args.part and linked_part and args.part != linked_part:
        raise ValueError("--part 与视频链接中的 p 不一致。")
    pages = [page for page in meta["pages"] if part is None or page["part"] == part]
    if not pages:
        raise ValueError(f"该视频没有 P{part}。")
    return meta, pages, args.cache / meta["id"]


def cache_path(directory, page):
    return directory / f"p{page['part']:03d}-{page['cid']}.json"


def load_part(directory, page):
    path = cache_path(directory, page)
    if path.is_file():
        value = cached_json(path)
        if value.get("version") == CACHE_VERSION and value.get("cues"):
            return value
    return None


def subtitle_source(bvid, page, preferred, diagnostics):
    try:
        tracks, login = bilibili.subtitle_tracks(bvid, page)
    except bilibili.NETWORK_ERRORS as error:
        diagnostics.append("字幕查询失败 · " + diagnostic(error))
        return None

    def automatic(track):
        return str(track.get("type", "")) == "1" or str(track.get("lan", "")).startswith("ai-")

    def rank(track):
        language = (track.get("lan") or "").lower().removeprefix("ai-").replace("_", "-")
        prefers_track = not preferred or language == preferred or language.split("-")[0] == preferred
        return not prefers_track, automatic(track)

    for track in sorted(tracks, key=rank):
        if not track.get("subtitle_url"):
            continue
        try:
            payload = bilibili.subtitle_payload(track, page)
            cues = cues_from_rows(payload.get("body"), ("from", "to", "content"), strict=True)
            if cues:
                return {
                    "origin": "B 站 AI 字幕" if automatic(track) else "B 站平台字幕",
                    "language": track.get("lan"), "cues": cues,
                }
        except bilibili.NETWORK_ERRORS as error:
            diagnostics.append("字幕轨下载或解析失败 · " + diagnostic(error))
    if not diagnostics:
        diagnostics.append("匿名访问需要登录才能取字幕。" if login else "匿名接口没有可用字幕轨。")
    return None


def media_file(bvid, page, directory, kind):
    try:
        return bilibili.download_dash(bvid, page, directory, kind)
    except bilibili.NETWORK_ERRORS as public_error:
        if not shutil.which("yt-dlp") and package_version("yt-dlp") is None:
            raise ValueError(
                f"公开媒体获取失败 · {diagnostic(public_error)} "
                "可安装 yt-dlp 作为备用下载器，或导入对应字幕。"
            ) from None
        command = [sys.executable, "-m", "yt_dlp"] if package_version("yt-dlp") else [shutil.which("yt-dlp")]
        try:
            local_command([
                *command, "--ignore-config", "--no-plugin-dirs", "--no-playlist", "--no-progress",
                "--socket-timeout", "25", "--retries", "1", "--fragment-retries", "1",
                "-f", "bestaudio/best" if kind == "audio" else "bestvideo[height<=720]/best[height<=720]/best",
                "-o", str(directory / "ytdlp.%(ext)s"), "--", page["url"],
            ])
        except ValueError as error:
            raise ValueError(
                f"公开媒体获取失败 · {diagnostic(public_error)} / yt-dlp · {diagnostic(error)}"
            ) from None
        files = list(directory.glob("ytdlp.*"))
        if len(files) != 1 or not files[0].stat().st_size:
            raise ValueError("yt-dlp 没有产生完整媒体文件。")
        return files[0]


def speech_source(args, bvid, page, workdir, models):
    if args.no_asr:
        raise ValueError("已禁用本地语音识别。可重试或导入对应字幕。")
    if not args.backend_script and package_version("faster-whisper") is None:
        raise ValueError("请安装 requirements-asr.txt，或指定可信本地转写脚本 / 导入字幕。")
    with tempfile.TemporaryDirectory(dir=workdir, prefix="audio-") as temporary:
        temporary = Path(temporary)
        audio = media_file(bvid, page, temporary, "audio")
        if args.backend_script:
            command = [
                sys.executable, str(args.backend_script.resolve()), "--input", str(audio.resolve()),
            ]
            if args.language:
                command.extend(["--language", args.language])
            payload = json.loads(local_command(command))
            if not isinstance(payload, dict):
                raise ValueError("本地转写脚本必须输出 JSON 对象。")
            payload.setdefault("origin", "本地自定义语音识别")
            payload.setdefault("language", args.language)
            payload["cues"] = cues_from_rows(payload.get("segments"), strict=True)
            return {key: payload.get(key) for key in ("origin", "language", "cues", "media_duration")}
        if not models:
            from faster_whisper import WhisperModel
            models.append(WhisperModel(
                args.model, device="cpu", compute_type="int8", download_root=str(args.cache / "models"),
                local_files_only=args.offline_model,
            ))
        try:
            segments, info = models[0].transcribe(str(audio), language=args.language, vad_filter=True)
        except TypeError as error:
            if "metadata_errors" in str(error):
                raise ValueError("faster-whisper 与当前 PyAV 不兼容，请安装 requirements-asr.txt。") from None
            raise
        cues = cues_from_rows([
            {"start": segment.start, "end": segment.end, "text": segment.text} for segment in segments
        ], strict=True)
        return {
            "origin": "本地 faster-whisper 语音识别", "language": info.language,
            "cues": cues, "media_duration": info.duration,
        }


def validate_part(item, page):
    duration = page["duration"]
    cues = item["cues"]
    if not cues:
        raise ValueError("没有获取到任何带时间戳的正文。")
    if duration and max(cue["end"] for cue in cues) > duration + 4:
        raise ValueError("转写时间戳超过该分 P 时长，请检查字幕是否对应当前分 P。")
    measured = item.get("media_duration")
    if measured is not None and (
        not math.isfinite(float(measured)) or float(measured) <= 0
        or duration and abs(float(measured) - duration) > max(4, duration * 0.02)
    ):
        raise ValueError("解码后的音轨时长与视频不符，请检查媒体是否完整。")


def prepare(args):
    meta, pages, directory = cached_video(args, online=True)
    if args.import_subtitles and len(pages) != 1:
        raise ValueError("导入字幕时须指定一个分 P。")
    results = []
    models = []
    for page in pages:
        diagnostics = []
        result = {"part": page["part"], "title": page["title"], "duration": page["duration"]}
        try:
            evidence = None if args.refresh or args.prefer_asr or args.import_subtitles else load_part(directory, page)
            reused = bool(evidence)
            if not evidence:
                if args.import_subtitles:
                    evidence = {
                        "origin": "用户提供的字幕", "language": args.subtitle_language or args.language,
                        "cues": read_subtitles(args.import_subtitles),
                    }
                elif not args.prefer_asr:
                    evidence = subtitle_source(meta["id"], page, args.subtitle_language, diagnostics)
                    if evidence:
                        try:
                            validate_part(evidence, page)
                        except ValueError as error:
                            diagnostics.append("字幕校验失败 · " + diagnostic(error))
                            evidence = None
                if not evidence:
                    evidence = speech_source(args, meta["id"], page, directory, models)
                validate_part(evidence, page)
                evidence["version"] = CACHE_VERSION
                write_json(cache_path(directory, page), evidence)
            result.update(
                status="cached" if reused else "ready", origin=evidence["origin"], cues=len(evidence["cues"]),
                first=evidence["cues"][0]["start"], last=max(cue["end"] for cue in evidence["cues"]),
                gaps=list(gap_ranges(evidence["cues"], page["duration"])),
            )
        except (ValueError, TypeError, OSError, RuntimeError, ImportError, KeyError, subprocess.SubprocessError) as error:
            result.update(status="failed", error=diagnostic(error))
        if diagnostics:
            result["diagnostics"] = diagnostics
        results.append(result)
    emit({key: value for key, value in meta.items() if key != "pages"} | {
        "cache": str(args.cache.resolve()), "parts": results,
    })
    return 2 if any(result["status"] == "failed" for result in results) else 0


def get_evidence(args, *, allow_partial=False):
    meta, pages, directory = cached_video(args)
    present = []
    missing = []
    for page in pages:
        item = load_part(directory, page)
        if item:
            present.append((page, item))
        else:
            missing.append(page["part"])
    if missing and not allow_partial:
        raise ValueError(f"缺少正文的分 P · {', '.join(map(str, missing))}。可重试或缩小处理范围。")
    if not present:
        raise ValueError("没有可用的正文缓存。")
    return meta, present, missing, directory


def plan(args):
    meta, items, missing, _ = get_evidence(args, allow_partial=True)
    parts = []
    for page, item in items:
        cues = item["cues"]
        chunks = []
        for index, (first, last) in enumerate(chunk_ranges(cues, args.max_chars, args.max_seconds), 1):
            chunks.append({
                "chunk": index, "start_cue": first + 1, "end_cue": last,
                "start": cues[first]["start"], "end": max(cue["end"] for cue in cues[first:last]),
            })
        parts.append(page | {
            "origin": item["origin"], "language": item["language"], "cues": len(cues),
            "gaps": list(gap_ranges(cues, page["duration"])), "chunks": chunks,
        })
    emit({key: value for key, value in meta.items() if key != "pages"} | {
        "parts": parts, "missing_parts": missing,
    })


def chunk(args):
    _, items, _, _ = get_evidence(args)
    if len(items) != 1:
        raise ValueError("chunk 需要明确选择一个分 P。")
    page, item = items[0]
    if not 1 <= args.start <= args.end <= len(item["cues"]):
        raise ValueError("请使用 plan 给出的片段索引（从 1 开始）。")
    emit(cited_cues(page, item["cues"][args.start - 1:args.end], args.start))


def cited_cues(page, cues, first):
    return [
        {"cue": index, "part": page["part"], **cue, "cite": citation(page, cue["start"])}
        for index, cue in enumerate(cues, first)
    ]


def search(args):
    _, items, missing, _ = get_evidence(args, allow_partial=True)
    terms = {term.casefold().strip() for term in args.term if term.strip()}
    if not terms:
        raise ValueError("请提供至少一个搜索词。")
    matches = []
    for page, item in items:
        cues = item["cues"]
        for index, cue in enumerate(cues):
            text = cue["text"].casefold()
            score = sum(term in text for term in terms)
            if score:
                matches.append((score, page, cues, index))
    matches.sort(key=lambda match: -match[0])
    hits = []
    for _, page, cues, index in matches[:args.limit]:
        first = max(0, index - args.context)
        hits.append({
            "matched_cue": index + 1,
            "context": cited_cues(page, cues[first:index + args.context + 1], first + 1),
        })
    emit({"total_matches": len(matches), "hits": hits, "missing_parts": missing})


def frames(args):
    meta, pages, directory = cached_video(args)
    if len(pages) != 1:
        raise ValueError("抽帧需要选择一个分 P。")
    ffmpeg = shutil.which(args.ffmpeg)
    if not ffmpeg:
        raise ValueError("找不到 FFmpeg。请安装官方 FFmpeg 或用 --ffmpeg 指定可执行文件。")
    page = pages[0]
    seek_format = r"(?:[0-9]{1,9}|(?:[0-9]{1,6}:)?[0-5]?[0-9]:[0-5][0-9])(?:\.[0-9]{1,3})?"
    if any(not re.fullmatch(seek_format, value) for value in args.at):
        raise ValueError("抽帧时间请使用 HH:MM:SS、MM:SS 或秒数。")
    times = sorted({round(timestamp_seconds(value) * 1000) for value in args.at})
    if any(value < 0 or value >= page["duration"] * 1000 for value in times):
        raise ValueError("抽帧时间须在当前分 P 时长以内。")
    frame_dir = directory / "frames"
    frame_dir.mkdir(exist_ok=True)
    records = []
    with tempfile.TemporaryDirectory(dir=directory, prefix="video-") as temporary:
        temporary = Path(temporary)
        media = None
        for value in times:
            name = f"p{page['part']:03d}-{page['cid']}-{value:09d}.jpg"
            target = frame_dir / name
            if not target.is_file():
                if media is None:
                    media = media_file(meta["id"], page, temporary, "video")
                staged = temporary / name
                local_command([
                    ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
                    "-ss", str(value / 1000), "-i", str(media), "-frames:v", "1",
                    "-an", "-q:v", "2", str(staged),
                ], timeout=180)
                if not staged.is_file() or not staged.stat().st_size:
                    raise ValueError(f"没有读到 {clock(value / 1000, True)} 的画面。")
                staged.replace(target)
            records.append({
                "time": value / 1000, "cite": citation(page, value / 1000),
                "file": str(target.resolve()), "relative": f"attachments/{name}",
            })
    emit(records)


def folder_name(title):
    # Keep the displayed title recognizable while using a portable path component.
    name = title.translate(str.maketrans('<>:"/\\|?*', '＜＞：＂／＼｜？＊'))
    name = re.sub(r"[\x00-\x1f]+", " ", name)
    name = " ".join(name.split()).strip(" .")[:100].rstrip(" .")
    if not name:
        return "未命名视频"
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", name.split(".")[0].rstrip(), re.I):
        return f"《{name}》"
    return name


def note_markdown(meta, items, args, draft, heading):
    pages = [page for page, _ in items]
    single = len(pages) == 1 and len(meta["pages"]) > 1
    title = f"{meta['title']} · P{pages[0]['part']} {pages[0]['title']}" if single else meta["title"]
    source = pages[0]["url"] if single else meta["source"]
    values = {
        "title": title, "source": source, "author": meta["author"] or "未知",
        "duration": clock(sum(page["duration"] for page in pages)),
        "duration_seconds": sum(page["duration"] for page in pages),
        "published": (meta.get("published") or "")[:10] or None,
        "video_parts": [f"P{page['part']}" for page in pages],
        "category": args.category,
        "tags": list(dict.fromkeys(args.tag or ["视频学习"])),
        "created": args.date.isoformat(),
    }
    header = ["---"]
    for key, value in values.items():
        rendered = value if key in {"created", "published"} and value else json.dumps(value, ensure_ascii=False)
        header.append(f"{key}: {rendered}")
    header.extend(["---", "", f"# {plain_md(heading)}", "", "[打开完整逐字稿](完整逐字稿.md)", ""])
    return "\n".join(header) + "\n" + draft.rstrip() + "\n"


def chinese_audio(item, override=None):
    language = (override or item.get("language") or "").lower().removeprefix("ai-").replace("_", "-")
    if language:
        return language.split("-")[0] in {"zh", "cmn", "yue", "chinese"}
    return any(re.search(r"[\u3400-\u9fff]", cue["text"]) for cue in item["cues"])


@contextmanager
def export_destination(root, title, category):
    lock = root / ".vtk-export.lock"
    try:
        handle = lock.open("x", encoding="utf-8")
    except FileExistsError:
        raise ValueError("该分类正在导出，请待当前导出完成后重试。异常退出后可检查并清理 .vtk-export.lock。") from None
    try:
        handle.close()
        name = folder_name(title)
        if category == "观点访谈":
            folders = [path.name for path in root.iterdir() if path.is_dir()]
            if name in folders or any(re.fullmatch(r"01-[0-9]+-" + re.escape(name), value) for value in folders):
                raise ValueError(f"目标目录已存在 · {name}。请检查已有视频笔记。")
            numbers = [int(match[1]) for value in folders if (match := re.match(r"^01-([0-9]+)-", value))]
            name = f"01-{max(numbers, default=0) + 1}-{name}"
        yield root / name
    finally:
        lock.unlink(missing_ok=True)


def export(args):
    if not args.vault and not args.output:
        settings = Path(__file__).resolve().parent.parent / "settings.local.json"
        configured = cached_json(settings) if settings.is_file() else {}
        vault_path = configured.get("vault")
        if not isinstance(vault_path, str) or not vault_path.strip():
            raise ValueError("请指定 --vault、--output，或在 settings.local.json 中设置 vault。")
        args.vault = Path(vault_path)
        if not args.folder:
            args.folder = configured.get("folder")
    meta, items, _, directory = get_evidence(args)
    transcript_items = items
    override = getattr(args, "source_language", None)
    if any(chinese_audio(item, override) for _, item in items):
        try:
            from opencc import OpenCC
        except ImportError:
            raise ValueError("导出简体逐字稿需要 opencc-python-reimplemented，请安装 requirements.txt。") from None
        converter = OpenCC("t2s")
        transcript_items = [
            (page, item | {"cues": [
                cue | {"text": converter.convert(cue["text"])} for cue in item["cues"]
            ]} if chinese_audio(item, override) else item)
            for page, item in items
        ]
    draft = args.draft.read_text(encoding="utf-8-sig").strip()
    if not re.search(r"(?m)^" + FENCE + r"mermaid[ \t]*\n[\s\S]+?\n" + FENCE + r"$", draft):
        raise ValueError("学习笔记正文须包含 Mermaid 代码块。")
    if not draft.endswith("\n## 我的思考"):
        raise ValueError("学习笔记正文请以留空的「## 我的思考」结尾。")
    warnings = []
    for page, item in items:
        gaps = list(gap_ranges(item["cues"], page["duration"]))
        if gaps:
            spans = "、".join(f"{clock(start)}–{clock(end)}" for start, end in gaps)
            warnings.append(f"P{page['part']} 的这些时段无文本片段：{spans}。可能是静音、纯画面或字幕缺口。")
    part_names = "|".join(f"p{page['part']:03d}-{page['cid']}" for page, _ in items)
    assets = sorted(set(re.findall(r"attachments/([a-z0-9.-]+\.jpg)\)", draft)))
    for name in assets:
        if not re.fullmatch(rf"(?:{part_names})-[0-9]+\.jpg", name) or not (directory / "frames" / name).is_file():
            raise ValueError(f"笔记引用了缺失或范围外的关键帧 · {name}")
    if args.vault:
        vault = args.vault.resolve(strict=True)
        root = (vault / (args.folder or "")).resolve(strict=True)
        if not root.is_relative_to(vault) or not root.is_dir():
            raise ValueError("指定目录必须位于 Vault 内且已存在。")
    else:
        root = args.output.resolve()
        root.mkdir(parents=True, exist_ok=True)
    category_name = CATEGORY_FOLDERS.get(args.category, args.category)
    category_root = root
    if not (args.vault and args.folder and root.name in {args.category, category_name}):
        category_root = root / category_name
        category_root.mkdir(exist_ok=True)
        if category_root.resolve() != category_root:
            raise ValueError("分类目录须直接位于指定的保存位置内。")
    title = items[0][0]["title"] if len(items) == 1 and len(meta["pages"]) > 1 else meta["title"]
    with export_destination(category_root, title, args.category) as target, tempfile.TemporaryDirectory(
        dir=category_root, prefix=".vtk-"
    ) as temporary:
        staged = Path(temporary) / "bundle"
        staged.mkdir()
        (staged / "学习笔记.md").write_text(note_markdown(meta, items, args, draft, title), encoding="utf-8")
        (staged / "完整逐字稿.md").write_text(transcript_markdown(meta, transcript_items, warnings), encoding="utf-8")
        if assets:
            (staged / "attachments").mkdir()
            for name in assets:
                shutil.copyfile(directory / "frames" / name, staged / "attachments" / name)
        try:
            if os.name == "nt":
                # Windows rename is atomic here and rejects an existing destination.
                staged.rename(target)
            else:
                # Reserve on POSIX so rename cannot replace someone else's empty directory.
                target.mkdir()
                try:
                    staged.replace(target)
                except OSError:
                    target.rmdir()
                    raise
        except FileExistsError:
            raise ValueError(f"目标目录已存在 · {target}。请选择其他输出位置。") from None
    emit({"category": args.category, "directory": str(target), "note": str(target / "学习笔记.md"),
          "transcript": str(target / "完整逐字稿.md"), "warnings": warnings})


def package_version(package):
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def doctor(args):
    asr = package_version("faster-whisper")
    asr_import = None
    if asr:
        try:
            from av import open as av_open
            from faster_whisper import WhisperModel
            asr_import = bool(WhisperModel)
            if asr == "1.2.1" and "metadata_errors" not in (av_open.__doc__ or ""):
                asr_import = "PyAV 解码接口不兼容，请安装 requirements-asr.txt"
        except (ImportError, RuntimeError, OSError) as error:
            asr_import = diagnostic(error)
    emit({
        "python": sys.version.split()[0], "public_bilibili": "Python 标准库",
        "yt_dlp": package_version("yt-dlp") or shutil.which("yt-dlp"),
        "faster_whisper": asr, "pyav": package_version("av"),
        "asr_import": asr_import, "ffmpeg": shutil.which(args.ffmpeg),
    })


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("需要正整数")
    return number


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for function in (doctor, prepare, plan, chunk, search, frames, export):
        command = commands.add_parser(function.__name__)
        command.set_defaults(action=function)
        if function != doctor:
            command.add_argument("source", help="B 站视频链接或 BV 号")
            command.add_argument("--cache", type=Path, default=Path(".video-to-knowledge"))
            command.add_argument("--part", type=positive)
        if function in (doctor, frames):
            command.add_argument("--ffmpeg", default="ffmpeg")
        if function == prepare:
            command.add_argument("--refresh", action="store_true")
            modes = command.add_mutually_exclusive_group()
            modes.add_argument("--import-subtitles", type=Path)
            modes.add_argument("--no-asr", action="store_true")
            modes.add_argument("--prefer-asr", action="store_true")
            command.add_argument("--language", help="ASR 语言代码，例如 zh 或 en")
            command.add_argument("--subtitle-language", type=lambda value: value.lower().replace("_", "-"))
            command.add_argument("--model", default="small")
            command.add_argument("--offline-model", action="store_true")
            command.add_argument("--backend-script", type=Path)
        if function == plan:
            command.add_argument("--max-chars", type=positive, default=6500)
            command.add_argument("--max-seconds", type=positive, default=360)
        if function == chunk:
            command.add_argument("--start", type=positive, required=True)
            command.add_argument("--end", type=positive, required=True)
        if function == search:
            command.add_argument("--term", action="append", required=True)
            command.add_argument("--limit", type=positive, default=8)
            command.add_argument("--context", type=int, choices=range(21), default=2)
        if function == frames:
            command.add_argument("--at", action="append", required=True)
        if function == export:
            command.add_argument("--draft", type=Path, required=True)
            command.add_argument("--category", choices=CATEGORIES, required=True)
            paths = command.add_mutually_exclusive_group()
            paths.add_argument("--output", type=Path)
            paths.add_argument("--vault", type=Path)
            command.add_argument("--source-language", help="原音轨语言代码，用于区分字幕语言和视频原语言")
            command.add_argument("--folder", help="Vault 下已存在的相对目录")
            command.add_argument("--tag", action="append")
            command.add_argument("--date", type=date.fromisoformat, default=date.today())
    args = parser.parse_args()
    if getattr(args, "folder", None) and (args.output or Path(args.folder).is_absolute()):
        parser.error("--folder 需要 --vault 和 Vault 相对目录。")
    return args


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    args = parse_args()
    try:
        return args.action(args) or 0
    except (ValueError, OSError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
        print(f"处理失败 · {diagnostic(error)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
