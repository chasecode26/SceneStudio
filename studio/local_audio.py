import math
import re
import subprocess
from pathlib import Path
from threading import Lock

import httpx

from . import planning, render

ASR_LOCK = Lock()
TTS_LOCK = Lock()
EMOTIONS = {"", "happy", "angry", "sad", "afraid", "disgusted", "melancholic", "surprised", "calm"}
DEFAULTS = {
    "tts_engine": "edge", "voice": "zh-CN-YunxiNeural",
    "index_url": "http://127.0.0.1:18082", "asr_url": "http://127.0.0.1:17861",
    "asr_engine": "sensevoice", "asr_model": "", "asr_language": "zh",
    "reference_id": "", "emotion": "", "emotion_strength": .6, "speech_speed": 1,
}


def service_url(config, key):
    from urllib.parse import urlsplit

    value = (config.get(key) or DEFAULTS[key]).rstrip("/")
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in {"", "/v1"} or not parsed.port):
        raise ValueError("本地语音服务需要含端口的本机地址，例如 http://127.0.0.1:17861。")
    return value.removesuffix("/v1")


def service_status(config, key):
    try:
        with httpx.Client(timeout=2, trust_env=False) as client:
            response = client.get(service_url(config, key) + "/health")
        return response.is_success
    except (httpx.HTTPError, ValueError):
        return False


def request_audio(config, key, route, fields, name, path, target=None):
    address = service_url(config, key)
    try:
        with path.open("rb") as source, httpx.Client(timeout=httpx.Timeout(600, connect=4), trust_env=False) as client:
            with client.stream("POST", address + route, files={name: (path.name, source)}, data=fields) as response:
                if response.is_error:
                    error = response.read().decode("utf-8", errors="replace")
                    if "out of memory" in error.lower():
                        raise ValueError("本地模型显存不足。请释放显卡占用，或用 CPU 启动 SenseVoice 后重试。")
                    raise ValueError(f"本地语音服务 HTTP {response.status_code}：{error[:350]}")
                if not target:
                    return response.read()
                with target.open("wb") as output:
                    for chunk in response.iter_bytes():
                        output.write(chunk)
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        raise ValueError(f"本地服务未连接（{address}）。请运行 start-all.ps1 或检查服务地址。") from error
    except httpx.TimeoutException as error:
        raise ValueError(f"本地语音服务超时（{address}）。请检查服务日志。") from error


def voice_options(config, override=None):
    result = {key: config.get(key, DEFAULTS[key]) for key in
              ("reference_id", "emotion", "emotion_strength", "speech_speed")}
    if override:
        result.update({key: override[key] for key in result if key in override})
    if result["emotion"] not in EMOTIONS:
        raise ValueError("请选择有效的情绪。")
    if not isinstance(result["reference_id"], str) or (result["reference_id"] and
            not re.fullmatch(r"[a-f0-9]{32}", result["reference_id"])):
        raise ValueError("参考音频无效。")
    result["emotion_strength"] = float(result["emotion_strength"])
    result["speech_speed"] = float(result["speech_speed"])
    if not 0 <= result["emotion_strength"] <= 1 or not .5 <= result["speech_speed"] <= 2:
        raise ValueError("情绪强度需为 0–1，语速需为 0.5–2 倍。")
    return result


def speak(config, options, text, output, reference):
    if not reference or not reference.is_file():
        raise ValueError("使用 IndexTTS 2.5 前，请上传并选择参考音频。")
    with TTS_LOCK:
        request_audio(config, "index_url", "/v1/audio/speech/upload",
                      {"text": text, "emotion": options["emotion"], "emo_alpha": options["emotion_strength"],
                       "speed": options["speech_speed"]}, "reference_audio", reference, output)
    duration, streams = render.probe(config, output)
    if duration <= 0 or "audio" not in streams:
        raise ValueError("IndexTTS 返回了不可用的音频。")
    return duration


def narration_groups(text, limit=33):
    parts = re.findall(r"[^。！？!?；;\n，,、：:]+[。！？!?；;\n，,、：:]*|[。！？!?；;\n，,、：:]+", text.strip())
    group = ""
    for part in parts:
        for start in range(0, len(part), limit):
            piece = part[start:start + limit]
            if group and len(group) + len(piece) > limit:
                yield group.strip()
                group = ""
            group += piece
            if group.endswith(("。", "！", "？", "!", "?", "\n")) and len(group) >= 8:
                yield group.strip()
                group = ""
    if group.strip():
        yield group.strip()


def index_narration(config, options, text, work, reference):
    work.mkdir()
    parts = []
    cues = []
    position = 0.0
    for index, line in enumerate(narration_groups(text)):
        raw = work / f"raw-{index}.wav"
        normalized = work / f"part-{index}.wav"
        spoken_duration = speak(config, options, line, raw, reference)
        render.run(config, ["-i", str(raw), "-af", "apad=pad_dur=0.12", "-ac", "1", "-ar", "24000",
                            "-c:a", "pcm_s16le", str(normalized)])
        duration, _ = render.probe(config, normalized)
        parts.append(f"file '{normalized.name}'\n")
        display = line if len(line) <= 17 else line[:17] + "\n" + line[17:]
        cues.append((position, position + spoken_duration, display))
        position += duration
    if not parts:
        raise ValueError("旁白中没有可合成的文字。")
    (work / "concat.txt").write_text("".join(parts), encoding="ascii")
    output = work / "speech.wav"
    render.run(config, ["-f", "concat", "-safe", "1", "-i", "concat.txt", "-c", "copy", output.name], work)
    return output, cues


def recognize(config, wav):
    import json

    language = config.get("asr_language", "zh")
    fields = {}
    if language and language != "auto":
        fields["language"] = language
    if config.get("asr_engine") == "compatible":
        fields.update(response_format="verbose_json")
        if config.get("asr_model"):
            fields["model"] = config["asr_model"]
    with ASR_LOCK:
        raw = request_audio(config, "asr_url", "/v1/audio/transcriptions", fields, "file", wav)
    return json.loads(raw)


def timed_cues(result, duration):
    rows = []
    for item in result.get("segments") or []:
        try:
            start = float(item["start"])
            end = min(duration, float(item["end"]))
            if math.isfinite(start) and 0 <= start < end:
                text = re.sub(r"<\|[^|]+\|>", "", str(item["text"])).strip()
                if text:
                    rows.append((start, end, text))
        except (ValueError, TypeError, KeyError):
            continue
    if not rows and result.get("srt"):
        rows = [(start, min(end, duration), text)
                for start, end, text in planning.subtitles(result["srt"]).values()
                if start < min(end, duration)]
    return sorted(rows)


def speech_windows(config, path, duration, progress):
    result = subprocess.run([render.binary(config, "ffmpeg"), "-hide_banner", "-i", str(path),
                             "-af", "silencedetect=noise=-36dB:d=0.32", "-f", "null", "-"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise ValueError("无法分析音频中的停顿。")
    offset = 0.0
    active = []
    silence = None
    for name, value in re.findall(r"silence_(start|end):\s*(-?[\d.]+)", result.stderr):
        moment = max(0, min(duration, float(value)))
        if name == "start":
            silence = moment
            if moment - offset > .15:
                active.append((offset, moment))
        else:
            offset = moment
            silence = None
    if silence is None and duration - offset > .15:
        active.append((offset, duration))
    merged = []
    for start, end in active:
        if merged and start - merged[-1][1] <= .55 and end - merged[-1][0] <= 6:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    for start, end in merged:
        count = math.ceil((end - start) / 7)
        for index in range(count):
            left = start + index * (end - start) / count
            right = start + (index + 1) * (end - start) / count
            yield max(0, left - .08 if index == 0 else left), min(duration, right + .10 if index == count-1 else right)


def transcribe(config, source, work, progress):
    work.mkdir(parents=True)
    wav = work / "audio.wav"
    render.run(config, ["-i", str(source), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
                        "-c:a", "pcm_s16le", str(wav)])
    duration, _ = render.probe(config, wav)
    progress("本地模型正在识别原声")
    result = recognize(config, wav)
    cues = timed_cues(result, duration)
    fallback = not cues or any((right - left) > 8 for left, right, _ in cues)
    if fallback:
        if not str(result.get("text") or "").strip() and not cues:
            raise ValueError("未识别到对白，请检查原片音轨。")
        cues = []
        windows = list(speech_windows(config, wav, duration, progress))
        for index, (left, right) in enumerate(windows):
            progress(f"正在按停顿补齐时间轴（{index + 1}/{len(windows)}）")
            part = work / "part.wav"
            render.run(config, ["-ss", str(left), "-i", str(wav), "-t", str(right-left), "-c:a", "pcm_s16le", str(part)])
            piece = recognize(config, part)
            rows = timed_cues(piece, right - left)
            if rows:
                cues.extend((left + a, left + b, line) for a, b, line in rows)
            elif text := re.sub(r"<\|[^|]+\|>", "", str(piece.get("text") or "")).strip():
                cues.append((left, right, text))
    if not cues:
        raise ValueError("模型没有返回带有效时间轴的对白。")
    srt = []
    for a, b, line in sorted(cues):
        a = max(a, srt[-1][1] if srt else 0)
        if b - a >= .10:
            srt.append((a, b, line))
    if not srt:
        raise ValueError("模型没有返回带有效时间轴的对白。")
    return ("\n".join(f"{i}\n{render.timestamp(a)} --> {render.timestamp(b)}\n{line}\n"
                     for i, (a, b, line) in enumerate(srt, 1)), fallback)
