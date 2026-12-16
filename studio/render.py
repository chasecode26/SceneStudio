import asyncio
import json
import math
import re
import shutil
import subprocess
from pathlib import Path


SUBTITLE_FONTS = {
    "yahei": "Microsoft YaHei",
    "heiti": "SimHei",
    "songti": "SimSun",
    "kaiti": "KaiTi",
}
SUBTITLE_DEFAULTS = {"subtitle_font": "yahei", "subtitle_size": 12}
MASK_DEFAULTS = {"enabled": False, "top": 76, "height": 16}


def subtitle_style(config):
    font = SUBTITLE_FONTS.get(config.get("subtitle_font", "yahei"))
    size = int(config.get("subtitle_size", 12))
    if not font or not 8 <= size <= 28:
        raise ValueError("请选择可用的字幕字体和 8–28 的字号。")
    return f"FontName={font},FontSize={size},PrimaryColour=&H00FFFFFF,OutlineColour=&H00202020,Outline=1.6,Shadow=0,MarginV=31"


def subtitle_mask(value):
    mask = MASK_DEFAULTS | (value or {})
    top, height = int(mask["top"]), int(mask["height"])
    if not 0 <= top <= 95 or not 5 <= height <= 35 or top + height > 100:
        raise ValueError("遮挡起点须为 0–95，遮挡高度须为 5–35，两者之和不能超过 100。")
    return {"enabled": bool(mask["enabled"]), "top": top, "height": height}


def binary(config, name):
    program = config.get(name) or shutil.which(name)
    if not program:
        raise ValueError(f"请在 settings.json 配置 {name} 路径，或将它加入 PATH。")
    return program


def run(config, args, cwd=None):
    process = subprocess.run([binary(config, "ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", *args],
                             cwd=cwd, capture_output=True, encoding="utf-8", errors="replace")
    if process.returncode:
        raise ValueError("FFmpeg " + process.stderr[-1000:])


def probe(config, path):
    result = subprocess.run([binary(config, "ffprobe"), "-v", "error", "-show_streams", "-show_format",
                             "-of", "json", str(path)], capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise ValueError("无法解析素材，请检查文件和编码。")
    data = json.loads(result.stdout)
    duration = float(data.get("format", {}).get("duration", 0))
    kinds = {s.get("codec_type") for s in data.get("streams", [])}
    return duration, kinds


async def synthesize(text, voice, output, speed=1):
    import edge_tts

    speaker = edge_tts.Communicate(text, voice, rate=f"{round((speed - 1) * 100):+d}%", boundary="WordBoundary")
    boundaries = []
    with output.open("wb") as file:
        async for event in speaker.stream():
            if event["type"] == "audio":
                file.write(event["data"])
            elif event["type"] == "WordBoundary":
                start = event["offset"] / 10_000_000
                end = start + event["duration"] / 10_000_000
                boundaries.append((start, end, event["text"]))
    return boundaries


def timestamp(seconds):
    ms = max(0, round(seconds * 1000))
    sec, ms = divmod(ms, 1000)
    mins, sec = divmod(sec, 60)
    hours, mins = divmod(mins, 60)
    return f"{hours:02}:{mins:02}:{sec:02},{ms:03}"


def captions(boundaries):
    segment = ""
    for left, right, text in boundaries:
        if not segment:
            start = left
        separator = " " if segment and segment[-1].isascii() and text[0].isascii() else ""
        segment += separator + text
        end = right
        if len(segment) >= 16 or end - start > 3:
            yield start, end, segment
            segment = ""
    if segment:
        yield start, end, segment


def render(config, project, work, asset_path, progress, reference_path=None):
    from . import local_audio

    work.mkdir(parents=True)
    width = int(config.get("output_width", 1080))
    if width not in {360, 540, 720, 1080}:
        raise ValueError("output_width 可设为 360、540、720 或 1080。")
    height = width * 16 // 9
    shots = project["shots"]
    assets = {a["id"]: a for a in project["assets"]}
    count = len(shots)
    if not count or any(shot.get("asset_id") not in assets for shot in shots):
        raise ValueError("请先为每个镜头选择画面。")
    mask = subtitle_mask(project.get("subtitle_mask"))
    timeline = 0
    srt = []
    for index, shot in enumerate(shots):
        progress(f"正在处理镜头 {index + 1} / {count}")
        asset = assets[shot["asset_id"]]
        source = asset_path(asset)
        duration = float(shot["duration"])
        start = float(shot.get("start", 0))
        limit = float(shot.get("end") or asset["duration"])
        is_video = asset["kind"] == "video"
        if is_video and not 0 <= start < limit <= asset["duration"] + .05:
            raise ValueError(f"镜头 {index + 1} 的入出点超出素材范围。")
        if not 0.3 <= duration <= 180:
            raise ValueError(f"镜头 {index + 1} 的时长需在 0.3 到 180 秒之间。")
        voice = None
        narration = shot.get("narration", "").strip()
        if shot["audio"] != "original" and narration:
            options = local_audio.voice_options(config, shot.get("voice_options"))
            if config.get("tts_engine") == "index":
                reference = reference_path(options["reference_id"]) if reference_path else None
                voice, voice_cues = local_audio.index_narration(config, options, narration,
                                                               work / f"voice_{index}", reference)
            else:
                voice = work / f"voice_{index}.mp3"
                words = asyncio.run(synthesize(narration, config.get("voice", "zh-CN-YunxiNeural"), voice,
                                               options["speech_speed"]))
                voice_cues = captions(words)
            voice_duration, _ = probe(config, voice)
            if voice_duration > 180:
                raise ValueError(f"镜头 {index + 1} 的旁白过长，请拆分。")
            duration = max(duration, voice_duration + .18)
            for left, right, line in voice_cues:
                srt.append((timeline + left, timeline + right, line))
        if is_video and asset.get("srt") and shot["audio"] == "original" and config.get("source_captions", True):
            from .planning import subtitles
            for left, right, line in subtitles(asset["srt"]).values():
                right = min(right, limit, start + duration)
                left = max(left, start)
                if right - left > .05:
                    srt.append((timeline + left - start, timeline + right - start, line))
        if is_video and shot["audio"] == "original" and duration > limit - start + .05:
            raise ValueError(f"镜头 {index + 1} 的原声模式时长超过源片范围。")
        duration = math.ceil(duration * 30) / 30
        args = ["-filter_complex_threads", "1"]
        if is_video:
            args += ["-ss", str(start), "-t", str(limit - start), "-i", str(source)]
        else:
            args += ["-loop", "1", "-framerate", "30", "-i", str(source)]
        length = f"{duration:.6f}"
        video_filter = "[0:v]setsar=1"
        if is_video and mask["enabled"]:
            video_filter += (
                f",drawbox=x=0:y=ih*{mask['top']}/100:w=iw:h=ih*{mask['height']}/100"
                ":color=0x18181b:t=fill"
            )
        filters = [
            video_filter + ",split=2[bgsrc][fgsrc]",
            f"[bgsrc]scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
            f"crop={width}:{height},boxblur=18:2[bg]",
            f"[fgsrc]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2[fg]",
            "[bg][fg]overlay=(W-w)/2:(H-h)/2:shortest=1,fps=30,"
            f"tpad=stop_mode=clone:stop_duration={length},trim=duration={length},"
            "setpts=PTS-STARTPTS,format=yuv420p[v]",
        ]
        original = is_video and asset.get("has_audio") and shot["audio"] in {"original", "mixed"}
        audio_format = "aformat=sample_rates=48000:channel_layouts=stereo"
        if voice:
            args += ["-i", str(voice)]
            filters.append(f"[1:a]{audio_format},volume=1.15[voice]")
        if original and voice:
            source_volume = "volume=0.24"
            if project.get("mute_original_during_voice"):
                source_volume = f"volume='if(lt(t,{voice_duration:.6f}),0,1)':eval=frame"
            filters.extend([f"[0:a]{audio_format},asetpts=PTS-STARTPTS,{source_volume}[src]",
                            "[voice][src]amix=inputs=2:duration=longest:normalize=0[mix]"])
            audio = "[mix]"
        elif original:
            audio = "[0:a]"
        elif voice:
            audio = "[voice]"
        else:
            args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
            audio = "[1:a]"
        filters.append(f"{audio}{audio_format},apad,atrim=duration={length},asetpts=PTS-STARTPTS[a]")
        run(config, [*args, "-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]",
                     "-t", length, "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-threads", "4",
                     "-c:a", "pcm_s16le", f"{index:04}.mkv"], work)
        timeline += duration
    progress("正在合成字幕、声音与画面")
    (work / "concat.txt").write_text("".join(f"file '{i:04}.mkv'\n" for i in range(count)), encoding="utf-8")
    filters = []
    if srt:
        cues = []
        for index, (start, end, line) in enumerate(sorted(srt), 1):
            line = re.sub(r"<[^>]+>|[{}]", "", line)
            cues.append(f"{index}\n{timestamp(start)} --> {timestamp(end)}\n{line}\n")
        (work / "captions.srt").write_text("\n".join(cues), encoding="utf-8")
        filters = ["-vf", f"subtitles=captions.srt:force_style='{subtitle_style(config)}'"]
    audio = "alimiter=limit=0.94:level=false"
    if project.get("music_id"):
        music = assets.get(project["music_id"])
        if not music or music["kind"] != "audio":
            raise ValueError("背景音乐素材无效。")
        extra = ["-stream_loop", "-1", "-i", str(asset_path(music)), "-filter_complex",
                 "[1:a]volume=0.11[m];[0:a][m]amix=inputs=2:duration=first:normalize=0,"
                 + audio + "[a]", "-map", "0:v", "-map", "[a]"]
    else:
        extra = ["-map", "0:v", "-map", "0:a", "-af", audio]
    run(config, ["-f", "concat", "-safe", "1", "-i", "concat.txt", *extra, *filters,
                 "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-threads", "4", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", "preview.mp4"], work)
    return work / "preview.mp4"
