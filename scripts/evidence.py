"""Timed evidence, deterministic chunking, and Markdown export helpers."""

import html
import json
import math
import re
import tempfile
from pathlib import Path

TIMECODE = r"(?:[0-9]+:)?[0-9]{2}:[0-9]{2}[.,][0-9]{3}"


def cues_from_rows(rows, fields=("start", "end", "text"), *, strict=False):
    if not isinstance(rows, list):
        raise ValueError("转写结果必须是带时间戳的片段列表。")
    cues = []
    for row in rows:
        try:
            start, end = (float(row[key]) for key in fields[:2])
            content = row[fields[2]].strip()
            if not all(map(math.isfinite, (start, end))) or start < 0 or end <= start:
                raise ValueError("无效时间戳")
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            if strict:
                raise ValueError(f"第 {len(cues) + 1} 条转写片段无效。") from error
            continue
        if content:
            cues.append({"start": round(start, 3), "end": round(end, 3), "text": content})
    return sorted(cues, key=lambda cue: (cue["start"], cue["end"]))


def timestamp_seconds(value):
    text = value.replace(",", ".")
    seconds = 0.0
    for part in text.split(":"):
        seconds = 60 * seconds + float(part)
    return seconds


def read_subtitles(path):
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        payload = json.loads(text)
        if not isinstance(payload, dict):
            raise ValueError("字幕 JSON 须包含 body 或 segments。")
        if "body" in payload:
            return cues_from_rows(payload["body"], ("from", "to", "content"), strict=True)
        return cues_from_rows(payload.get("segments"), strict=True)
    if path.suffix.lower() not in {".srt", ".vtt"}:
        raise ValueError("字幕文件须使用 UTF-8 的 SRT、VTT 或受支持的 JSON 格式。")
    rows = []
    for block in re.split(r"\n[ \t]*\n", text.strip()):
        lines = block.splitlines()
        if not lines or lines[0].startswith(("NOTE", "STYLE", "REGION")):
            continue
        for index, line in enumerate(lines[:2]):
            match = re.match(rf"^\s*({TIMECODE})\s+-->\s+({TIMECODE})(?:\s|$)", line)
            if match:
                rows.append({
                    "start": timestamp_seconds(match[1]),
                    "end": timestamp_seconds(match[2]),
                    "text": html.unescape(re.sub(
                        r"</?(?:[bui]|c(?:\.[^ >]+)?|v(?: [^>]+)?|lang(?: [^>]+)?|ruby|rt)>",
                        "", "\n".join(lines[index + 1:]),
                    )),
                })
                break
    return cues_from_rows(rows, strict=True)


def clock(value, milliseconds=False):
    units = round(value * 1000) if milliseconds else math.floor(value) * 1000
    whole, fraction = divmod(units, 1000)
    hours, rest = divmod(whole, 3600)
    minutes, seconds = divmod(rest, 60)
    stem = f"{hours:02}:{minutes:02}:{seconds:02}"
    return f"{stem}.{fraction:03}" if milliseconds else stem


def citation(page, value, *, precise=False):
    return f"[{clock(value, precise)}]({page['url']}&t={math.floor(value)})"


def chunk_ranges(cues, max_chars, max_seconds):
    first = 0
    chars = 0
    for index, cue in enumerate(cues):
        size = len(cue["text"])
        if index > first and (
            chars + size > max_chars or cue["end"] - cues[first]["start"] > max_seconds
        ):
            yield first, index
            first, chars = index, 0
        chars += size
    if first < len(cues):
        yield first, len(cues)


def gap_ranges(cues, duration, threshold=45):
    last = 0.0
    for cue in cues:
        if cue["start"] - last >= threshold:
            yield [round(last, 3), cue["start"]]
        last = max(last, cue["end"])
    if duration - last >= threshold:
        yield [round(last, 3), duration]


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, encoding="utf-8", newline="\n", delete=False
        ) as temporary:
            temp_path = Path(temporary.name)
            json.dump(payload, temporary, ensure_ascii=False, indent=2, allow_nan=False)
            temporary.write("\n")
        temp_path.replace(path)
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


def plain_md(text):
    # Prevent video text from becoming embeds, links, HTML, or formatting in the vault.
    text = html.escape(str(text), quote=False)
    return re.sub(r"([\\*_{}\[\]#!|~" + chr(96) + r"])", r"\\\1", text)


def transcript_markdown(meta, evidence, warnings):
    lines = [
        "# 完整逐字稿", "", "[返回学习笔记](学习笔记.md)", "",
        f"[{plain_md(meta['title'])}]({meta['source']}) · {plain_md(meta['author'] or '作者未知')}",
        "", "收录所选分 P 的全部字幕或转写片段。时间戳按每个分 P 独立计时。", "",
    ]
    lines.extend(f"> {warning}\n" for warning in warnings)
    for page, item in evidence:
        lines.extend([
            f"## P{page['part']} · {plain_md(page['title'])}", "",
            f"来源 · {plain_md(item['origin'])} · {plain_md(item['language'] or '语言未知')}", "",
        ])
        for cue in item["cues"]:
            start = citation(page, cue["start"], precise=True)
            end = clock(cue["end"], milliseconds=True)
            cue_lines = cue["text"].splitlines()
            lines.append(f"- {start}–{end} {plain_md(cue_lines[0])}")
            lines[-1] += "".join(f"  \n  {plain_md(line)}" for line in cue_lines[1:])
        lines.append("")
    return "\n".join(lines)
