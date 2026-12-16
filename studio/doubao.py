import asyncio
import os
import re
import sys
from datetime import timedelta
from pathlib import Path


def bundled_service():
    directory = Path(__file__).resolve().parents[1] / "integrations" / "doubao-web-mcp"
    environment = directory / ".venv"
    executable = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return directory / "direct_server.py", executable


def local_account_file():
    base = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else Path.home() / ".config"
    return base / "SceneStudio" / "Doubao" / "accounts.json"


def stdio_parameters(config, work, require_login=True):
    from mcp import StdioServerParameters

    default_entry, default_python = bundled_service()
    custom = config.get("doubao_server")
    entry = Path(custom).expanduser().resolve() if custom else default_entry
    python = config.get("doubao_python") or (sys.executable if custom else str(default_python))
    if not entry.is_file():
        raise ValueError("找不到豆包 MCP 服务脚本，请检查本地安装或设置中的服务脚本路径。")
    if not custom and not default_python.is_file() and not config.get("doubao_python"):
        raise ValueError("找不到豆包 MCP 的 Python 环境。")

    environment = {**os.environ, "DOUBAO_OUT_DIR": str(work.resolve()), "PYTHONUTF8": "1"}
    environment["DOUBAO_AUTO_DELETE_CONV"] = "false"
    if entry == default_entry:
        accounts = local_account_file()
        if require_login and not accounts.is_file():
            raise ValueError("豆包尚未登录。请双击项目目录里的 doubao-login.cmd 完成授权。")
        environment.pop("DOUBAO_ACCOUNTS", None)
        environment.pop("DOUBAO_LEGACY_ACCOUNTS", None)
        environment["DOUBAO_ACCOUNTS_FILE"] = str(accounts)
    return StdioServerParameters(command=python, args=[str(entry)], env=environment, cwd=str(entry.parent))


async def generate(config, media_kind, prompt, work, reference=None, seconds=5):
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client

    server = stdio_parameters(config, work)
    work.mkdir(parents=True, exist_ok=False)
    tool = "doubao_image" if media_kind == "image" else "doubao_video"
    arguments = {"prompt": prompt, "ratio": "9:16"}
    if reference:
        arguments["image_path"] = str(reference)
    if media_kind == "image" and config.get("doubao_image_model"):
        arguments["image_model"] = config["doubao_image_model"]
    if media_kind == "video":
        arguments.update(duration=seconds, wait=600)
        if config.get("doubao_video_model"):
            arguments["video_model"] = config["doubao_video_model"]

    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool, arguments,
                                             read_timeout_seconds=timedelta(minutes=13))
            response = "\n".join(item.text for item in result.content if item.type == "text")
    expected = {"image": {".jpg", ".jpeg", ".png", ".webp"}, "video": {".mp4"}}[media_kind]
    match = re.search(r"^✅ (?:图片|视频)已保存：(.+?\.(?:jpeg|jpg|png|webp|mp4))(?=\s|$|[（(])",
                      response, re.M | re.I)
    if result.isError or not match:
        raise ValueError(response[:700] or "豆包没有返回可用素材。")
    path = Path(match.group(1)).resolve()
    if work.resolve() not in path.parents or path.suffix.lower() not in expected or not path.is_file():
        raise ValueError("豆包返回的文件不在本次任务的输出目录。")
    return path


def run(*args, **kwargs):
    return asyncio.run(generate(*args, **kwargs))
