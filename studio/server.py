import json
import mimetypes
import os
import re
import shutil
import sqlite3
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from . import doubao, local_audio, planning, render


ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("SCENESTUDIO_DATA", ROOT / "data")).resolve()
WEB = ROOT / "web"
WORKERS = ThreadPoolExecutor(max_workers=2)
LOCK = threading.RLock()
MEDIA_SUFFIXES = {
    **dict.fromkeys((".mp4", ".mov", ".mkv", ".webm", ".m4v"), "video"),
    **dict.fromkeys((".jpg", ".jpeg", ".png", ".webp"), "image"),
    **dict.fromkeys((".mp3", ".wav", ".aac", ".m4a", ".flac"), "audio"),
}


def settings():
    file = ROOT / "settings.json"
    values = json.loads(file.read_text(encoding="utf-8-sig")) if file.exists() else {}
    return {**local_audio.DEFAULTS, **render.SUBTITLE_DEFAULTS, **values}


PUBLIC_SETTINGS = (
    "llm_base_url", "llm_model", "doubao_server", "doubao_python", "doubao_image_model", "doubao_video_model",
    "voice", "tts_engine", "index_url", "asr_url", "asr_engine", "asr_model", "asr_language",
    "reference_id", "emotion", "emotion_strength", "speech_speed", "source_captions", "output_width", "subtitle_font", "subtitle_size",
)


def public_settings():
    config = settings()
    data = {key: config.get(key, "") for key in PUBLIC_SETTINGS}
    data["llm_key_set"] = bool(config.get("llm_api_key"))
    return data


def store_settings(data):
    with LOCK:
        config = settings()
        for key in PUBLIC_SETTINGS:
            if key in data:
                config[key] = data[key]
        if data.get("clear_key"):
            config["llm_api_key"] = ""
        elif data.get("llm_api_key"):
            config["llm_api_key"] = str(data["llm_api_key"]).strip()
        config.update(local_audio.voice_options(config))
        if config["tts_engine"] not in {"edge", "index"} or config["asr_engine"] not in {"sensevoice", "compatible"}:
            raise ValueError("未知的语音引擎。")
        for key in ("index_url", "asr_url"):
            config[key] = local_audio.service_url(config, key)
        config["output_width"] = int(config.get("output_width", 1080))
        if config["output_width"] not in {360, 540, 720, 1080}:
            raise ValueError("请选择有效的导出分辨率。")
        render.subtitle_style(config)
        config["subtitle_size"] = int(config["subtitle_size"])
        temp = ROOT / "settings.json.tmp"
        temp.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(ROOT / "settings.json")
    return public_settings()


def voice_refs():
    with db() as connection:
        return [json.loads(raw) for (raw,) in connection.execute("SELECT payload FROM voices ORDER BY rowid DESC")]


def reference_path(reference):
    if not reference:
        return None
    return DATA / "voices" / get("voices", reference)["file"]


def uid():
    return uuid.uuid4().hex


@contextmanager
def db():
    connection = sqlite3.connect(DATA / "studio.sqlite3")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize():
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "media").mkdir(exist_ok=True)
    (DATA / "voices").mkdir(exist_ok=True)
    with db() as connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS voices (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        """)
        generated = {}
        for identifier, raw in connection.execute("SELECT id, payload FROM jobs").fetchall():
            job = json.loads(raw)
            if job.get("operation") in {"image", "video"} and job.get("asset"):
                generated.setdefault(job["project_id"], set()).add(job["asset"]["id"])
            if job["state"] in {"queued", "running"}:
                job.update(state="failed", message="服务重启，任务中断。请先确认上游是否已有结果。")
                connection.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(job), identifier))


        for project_id, raw in connection.execute("SELECT id, payload FROM projects").fetchall():
            project = json.loads(raw)
            changed = False
            for asset in project["assets"]:
                if not asset.get("generated") and asset["id"] in generated.get(project_id, ()):
                    asset["generated"] = True
                    changed = True
            if changed:
                connection.execute("UPDATE projects SET payload=? WHERE id=?",
                                   (json.dumps(project, ensure_ascii=False), project_id))


def get(table, key):
    with db() as connection:
        row = connection.execute(f"SELECT payload FROM {table} WHERE id=?", (key,)).fetchone()
    if row is None:
        raise FileNotFoundError("记录不存在。")
    return json.loads(row[0])


def save(table, item):
    with db() as connection:
        connection.execute(f"INSERT OR REPLACE INTO {table} VALUES (?, ?)",
                           (item["id"], json.dumps(item, ensure_ascii=False)))


def asset_path(asset):
    return DATA / "media" / asset["file"]


def register_asset(project_id, path, name, config, *, generated=False):
    kind = MEDIA_SUFFIXES.get(path.suffix.lower())
    duration, streams = render.probe(config, path)
    required = "audio" if kind == "audio" else "video"
    if not kind or required not in streams or (kind != "image" and not duration > 0):
        raise ValueError("素材编码和文件类型不匹配，或没有有效时长。")
    asset = {"id": uid(), "file": path.name, "name": name, "kind": kind,
             "duration": round(duration, 3), "has_audio": "audio" in streams, "generated": generated}
    with LOCK:
        project = get("projects", project_id)
        project["assets"].append(asset)
        save("projects", project)
    return asset


def remove_generated_asset(project, identifier):
    asset = next((item for item in project["assets"] if item["id"] == identifier), None)
    if not asset or not asset.get("generated"):
        raise ValueError("未找到可删除的生成素材。")
    project["assets"].remove(asset)
    for shot in project["shots"]:
        if shot.get("asset_id") == identifier:
            shot.update(asset_id="", start=0, end=0)


def patch_project(project, data):
    name = str(data.get("name", project["name"])).strip()
    if not name or len(name) > 100:
        raise ValueError("项目名称需要 1 到 100 个字符。")
    project["name"] = name
    project["source"] = str(data.get("source", project["source"]))[:100_000]
    if project["mode"] == "drama":
        plot_context = data.get("plot_context", project.get("plot_context", ""))
        if not isinstance(plot_context, str):
            raise ValueError("剧情补充需要是文本。")
        project["plot_context"] = plot_context[:6000]
    project["planning_preset"] = str(data.get("planning_preset", project.get("planning_preset", "")))[:40]
    project["planning_note"] = str(data.get("planning_note", project.get("planning_note", "")))[:1200]
    ratio = data.get("narration_ratio", project.get("narration_ratio"))
    if ratio is not None and (type(ratio) is not int or not 0 <= ratio <= 100):
        raise ValueError("旁白占比需要是 0 到 100 的整数。")
    project["narration_ratio"] = ratio
    project["mute_original_during_voice"] = bool(data.get(
        "mute_original_during_voice", project.get("mute_original_during_voice", False)
    ))
    project["subtitle_mask"] = render.subtitle_mask(data.get("subtitle_mask", project.get("subtitle_mask")))
    asset_kinds = {asset["id"]: asset["kind"] for asset in project["assets"]}
    music = data.get("music_id", project["music_id"])
    if music and asset_kinds.get(music) != "audio":
        raise ValueError("背景音乐必须是项目内的音频。")
    project["music_id"] = music
    if "shots" in data:
        rows = data["shots"]
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError("项目最多支持 100 个分镜。")
        clean = []
        for row in rows:
            existing = row.get("id")
            if not isinstance(existing, str) or not re.fullmatch(r"[a-f0-9]{32}", existing):
                existing = uid()
            shot = {k: str(row.get(k, ""))[:limit] for k, limit in
                    {"title": 100, "narration": 2500, "prompt": 3500, "evidence": 3000}.items()}
            shot.update({k: float(row.get(k) or default) for k, default in
                         {"duration": 4, "start": 0, "end": 0}.items()})
            if not .3 <= shot["duration"] <= 180 or not 0 <= shot["start"] <= 864000 or not 0 <= shot["end"] <= 864000:
                raise ValueError("请输入有效的镜头时长与源片时间。")
            shot["audio"] = row.get("audio", "voice")
            if shot["audio"] not in {"voice", "mixed", "original"}:
                raise ValueError("未知的音频模式。")
            shot["asset_id"] = row.get("asset_id") or ""
            if shot["asset_id"] and asset_kinds.get(shot["asset_id"]) not in {"image", "video"}:
                raise ValueError("分镜需要图片或视频素材。")
            if row.get("voice_options"):
                shot["voice_options"] = local_audio.voice_options(local_audio.DEFAULTS, row["voice_options"])
            clean.append({"id": existing, **shot})
        if len({shot["id"] for shot in clean}) != len(clean):
            raise ValueError("重复的镜头 ID。")
        project["shots"] = clean
    return project


def start_job(project, operation, details):
    if operation not in {"plan", "narrate", "image", "video", "export", "asr", "voice_preview"}:
        raise ValueError("未知的任务类型。")
    job = {"id": uid(), "project_id": project["id"] if project else None, "operation": operation,
           "state": "queued", "message": "等待处理"}
    save("jobs", job)

    def update(**fields):
        job.update(fields)
        save("jobs", job)

    def work():
        try:
            update(state="running", message="正在处理")
            config = settings()
            if operation == "plan":
                target = float(details.get("target", 45))
                if not 5 <= target <= 180:
                    raise ValueError("目标时长需要在 5 到 180 秒之间。")
                shots = planning.plan(config, project, target, str(details.get("note", ""))[:2000])
                if not 1 <= len(shots) <= 100:
                    raise ValueError("模型没有返回有效分镜。")
                if project["mode"] == "drama":
                    for index, current in enumerate(shots):
                        if any(previous["asset_id"] == current["asset_id"]
                               and min(previous["end"], current["end"]) - max(previous["start"], current["start"]) > 0.05
                               for previous in shots[:index]):
                            raise ValueError("分镜含重复原片区间，请调整提示后重试。")
                update(shots=[{"id": uid(), **shot} for shot in shots])
            elif operation == "narrate":
                update(message="正在为现有分镜补写旁白")
                update(narration=planning.supplement_narration(
                    config, project, str(details.get("note", ""))[:2000], details.get("shot_id")
                ))
            elif operation == "asr":
                asset = next((a for a in project["assets"] if a["id"] == details.get("asset_id")
                              and a["kind"] in {"video", "audio"}), None)
                if not asset or not asset.get("has_audio"):
                    raise ValueError("请选择包含音轨的素材。")
                workdir = DATA / "jobs" / job["id"]
                try:
                    srt, estimated = local_audio.transcribe(config, asset_path(asset), workdir,
                                                           lambda message: update(message=message))
                finally:
                    for name in ("audio.wav", "part.wav"):
                        (workdir / name).unlink(missing_ok=True)
                update(srt=srt, estimated=estimated)
            elif operation == "voice_preview":
                if details.get("index_url"):
                    config["index_url"] = local_audio.service_url(details, "index_url")
                options = local_audio.voice_options(config, details.get("voice_options"))
                narration = str(details.get("text") or "她推开门，发现那封信还在桌上。").strip()
                if not 1 <= len(narration) <= 120:
                    raise ValueError("试音文字需为 1–120 个字符。")
                workdir = DATA / "jobs" / job["id"]
                workdir.mkdir(parents=True)
                if details.get("engine", config["tts_engine"]) == "index":
                    update(message="IndexTTS 2.5 正在试音")
                    local_audio.speak(config, options, narration, workdir / "speech.wav",
                                      reference_path(options["reference_id"]))
                    update(url=f"/voice-preview/{job['id']}/speech.wav")
                else:
                    import asyncio
                    update(message="Edge TTS 正在试音")
                    asyncio.run(render.synthesize(narration, str(details.get("voice") or config["voice"])[:100],
                                                  workdir / "speech.mp3",
                                                  options["speech_speed"]))
                    update(url=f"/voice-preview/{job['id']}/speech.mp3")
            elif operation == "export":
                result = render.render(config, project, DATA / "jobs" / job["id"], asset_path,
                                       lambda message: update(message=message), reference_path)
                update(url=f"/exports/{job['id']}/{result.name}")
            else:
                shot = next((s for s in project["shots"] if s["id"] == details.get("shot_id")), None)
                if not shot or not shot["prompt"].strip():
                    raise ValueError("请在分镜中填写生图或生视频提示词。")
                reference_id = details.get("reference")
                reference = next((a for a in project["assets"]
                                  if a["id"] == reference_id and a["kind"] == "image"), None)
                if reference_id and not reference:
                    raise ValueError("参考图需要从项目素材库选择。")
                seconds = int(details.get("seconds", 5))
                if seconds not in {5, 10}:
                    raise ValueError("豆包视频可选择 5 秒或 10 秒。")
                update(message="等待豆包返回素材")
                path = doubao.run(config, operation, shot["prompt"], DATA / "jobs" / job["id"],
                                  asset_path(reference) if reference else None, seconds)
                dest = DATA / "media" / (uid() + path.suffix.lower())
                shutil.copyfile(path, dest)
                try:
                    asset = register_asset(project["id"], dest, shot["title"] or path.name, config, generated=True)
                except Exception:
                    dest.unlink(missing_ok=True)
                    raise
                update(asset=asset)
            update(state="done", message="已完成")
        except Exception as exception:
            import traceback
            traceback.print_exc()
            update(state="failed", message=str(exception)[:1000])

    WORKERS.submit(work)
    return job


class Handler(BaseHTTPRequestHandler):
    def json(self, status, data):
        payload = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        if not 0 <= length <= 2_000_000:
            raise ValueError("请求太大。")
        if self.headers.get_content_type() != "application/json":
            raise ValueError("需要 JSON 请求。")
        return json.loads(self.rfile.read(length))

    def serve_file(self, path, download=False):
        if not path.is_file():
            raise FileNotFoundError("文件不存在。")
        size = path.stat().st_size
        start, end = 0, size - 1
        status = 200
        if self.headers.get("Range"):
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers["Range"])
            if match and any(match.groups()):
                left, right = match.groups()
                start = int(left) if left else max(0, size - int(right))
                end = min(end, int(right)) if left and right else end
                status = 206
            if not match or not any(match.groups()) or end < start:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        self.send_response(status)
        self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
        self.end_headers()
        with path.open("rb") as source:
            source.seek(start)
            remaining = end - start + 1
            while remaining:
                block = source.read(min(remaining, 1024 * 1024))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def upload(self, project):
        length = int(self.headers.get("Content-Length", 0))
        name = Path(unquote(self.headers.get("X-Filename", ""))).name
        suffix = Path(name).suffix.lower()
        if suffix not in MEDIA_SUFFIXES or not 0 < length <= 6 * 1024**3:
            raise ValueError("请选择支持的图片、音频或视频文件，单文件上限 6 GiB。")
        path = DATA / "media" / (uid() + suffix)
        try:
            with path.open("wb") as dest:
                while length:
                    block = self.rfile.read(min(length, 1024 * 1024))
                    if not block:
                        raise ValueError("上传未完成。")
                    dest.write(block)
                    length -= len(block)
            return register_asset(project["id"], path, name, settings())
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def upload_voice(self):
        length = int(self.headers.get("Content-Length", 0))
        name = Path(unquote(self.headers.get("X-Filename", ""))).name
        if MEDIA_SUFFIXES.get(Path(name).suffix.lower()) != "audio" or not 0 < length <= 80 * 1024**2:
            raise ValueError("参考音频需为 WAV、MP3、M4A、AAC 或 FLAC，单文件上限 80 MiB。")
        identifier = uid()
        path = DATA / "voices" / (identifier + ".wav")
        source = path.with_suffix(Path(name).suffix if Path(name).suffix.lower() != ".wav" else ".upload.wav")
        try:
            with source.open("wb") as dest:
                while length:
                    block = self.rfile.read(min(length, 1024**2))
                    if not block:
                        raise ValueError("上传未完成。")
                    dest.write(block)
                    length -= len(block)
            config = settings()
            duration, streams = render.probe(config, source)
            if "audio" not in streams or not 1 <= duration <= 300:
                raise ValueError("参考音频需要有效音轨，时长为 1 秒到 5 分钟。")
            render.run(config, ["-i", str(source), "-vn", "-ac", "1", "-ar", "24000",
                                "-c:a", "pcm_s16le", str(path)])
            item = {"id": identifier, "name": name, "file": path.name, "duration": round(duration, 2)}
            save("voices", item)
            return item
        except Exception:
            path.unlink(missing_ok=True)
            raise
        finally:
            source.unlink(missing_ok=True)

    def route(self, method):
        url = urlsplit(self.path)
        path = url.path
        if method == "GET" and path in {"/", "/app.js", "/style.css"}:
            return self.serve_file(WEB / ("index.html" if path == "/" else path[1:]))
        if method == "GET" and re.fullmatch(r"/media/[a-f0-9]{32}\.[a-z0-9]{2,4}", path):
            return self.serve_file(DATA / path[1:])
        if method == "GET" and re.fullmatch(r"/exports/[a-f0-9]{32}/preview\.mp4", path):
            return self.serve_file(DATA / "jobs" / path.split("/")[2] / "preview.mp4", url.query == "download")
        if method == "GET" and re.fullmatch(r"/voice-preview/[a-f0-9]{32}/speech\.(?:wav|mp3)", path):
            _, _, jobid, filename = path.split("/")
            return self.serve_file(DATA / "jobs" / jobid / filename)
        if method == "GET" and re.fullmatch(r"/voices/[a-f0-9]{32}\.wav", path):
            return self.serve_file(DATA / path[1:])
        if path == "/api/settings":
            if method == "GET":
                return self.json(200, public_settings())
            return self.json(200, store_settings(self.read_json()))
        if path == "/api/settings/status" and method == "GET":
            config = settings()
            return self.json(200, {key: local_audio.service_status(config, key) for key in ("index_url", "asr_url")})
        if path == "/api/voices":
            if method == "GET":
                return self.json(200, voice_refs())
            if self.headers.get("X-Filename") is None:
                raise ValueError("缺少参考音频文件名。")
            return self.json(201, self.upload_voice())
        if path == "/api/settings/preview" and method == "POST":
            return self.json(202, start_job(None, "voice_preview", self.read_json()))
        if path == "/api/projects":
            if method == "GET":
                with db() as connection:
                    projects = [json.loads(raw) for (raw,) in connection.execute("SELECT payload FROM projects ORDER BY rowid DESC")]
                return self.json(200, [{k: p[k] for k in ("id", "name", "mode")} for p in projects])
            data = self.read_json()
            if data.get("mode") not in {"drama", "novel"}:
                raise ValueError("请选择创作模式。")
            project = {"id": uid(), "mode": data["mode"], "name": "未命名项目",
                       "source": "", "assets": [], "shots": [], "music_id": ""}
            project = patch_project(project, data)
            save("projects", project)
            return self.json(201, project)
        if job_route := re.fullmatch(r"/api/jobs/([a-f0-9]{32})", path):
            if method == "GET":
                return self.json(200, get("jobs", job_route[1]))
        if match := re.fullmatch(r"/api/projects/([a-f0-9]{32})(?:/(media|subtitle|jobs|remove-asset))?", path):
            project = get("projects", match[1])
            action = match[2]
            if method == "GET" and not action:
                return self.json(200, project)
            if method == "POST":
                if action == "media":
                    return self.json(201, self.upload(project))
                data = self.read_json()
                if action == "jobs":
                    return self.json(202, start_job(project, data.get("action"), data))
                with LOCK:
                    project = get("projects", match[1])
                    if action == "remove-asset":
                        remove_generated_asset(project, data.get("id"))
                    elif action == "subtitle":
                        asset = next((a for a in project["assets"] if a["id"] == data.get("id") and a["kind"] in {"video", "audio"}), None)
                        text = str(data.get("text", ""))
                        if asset is None or not planning.subtitles(text):
                            raise ValueError("需要选择视频并上传有效 SRT。")
                        asset["srt"] = text
                        asset["srt_estimated"] = bool(data.get("estimated"))
                    else:
                        project = patch_project(project, data)
                    save("projects", project)
                return self.json(200, project)
        raise FileNotFoundError("页面不存在。")

    def dispatch(self, method):
        try:
            host = self.headers.get("Host", "").split(":", 1)[0]
            origin = self.headers.get("Origin")
            if host not in {"127.0.0.1", "localhost"} or (origin and urlsplit(origin).netloc != self.headers["Host"]):
                return self.json(403, {"error": "仅接受本机工作台请求。"})
            self.route(method)
        except FileNotFoundError as exception:
            self.json(404, {"error": str(exception)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, TypeError, KeyError) as exception:
            self.json(400, {"error": str(exception)})
        except Exception:
            import traceback
            traceback.print_exc()
            self.json(500, {"error": "请求失败，请查看服务端终端。"})

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")


def main():
    initialize()
    port = int(os.environ.get("SCENESTUDIO_PORT", "8765"))
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"小刘工坊  http://127.0.0.1:{port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
