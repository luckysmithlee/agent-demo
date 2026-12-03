"""把录音转为问题文本，并通过 macOS 的系统语音朗读回答。"""

import asyncio
import os
import re
import subprocess
from pathlib import Path
from threading import Event


MAX_AUDIO_BYTES = 25_000_000
_AUDIO_EXTENSIONS = {".flac", ".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".ogg", ".wav", ".webm"}
_OPENAI_URL = "https://api.openai.com/v1"
_TRANSCRIBE_MODEL = "gpt-transcribe"
_UI_TIMEOUT = 30.0


class VoiceError(RuntimeError):
    """语音输入或朗读失败时，可直接展示给用户的错误。"""


def _validate_filename(filename: str) -> None:
    if not (1 <= len(filename) <= 200 and filename.isprintable()) or any(char in filename for char in '/\\"'):
        raise VoiceError("录音文件名须为 1 至 200 个可显示字符，且不能包含路径或双引号。")
    if Path(filename).suffix.lower() not in _AUDIO_EXTENSIONS:
        raise VoiceError("录音格式不受支持，请使用 M4A、MP3 或 WAV 等音频文件。")


def validate_audio(filename: str, size: int) -> None:
    """检查录音基本信息。文件名只接受文件本名，大小以字节计。"""
    _validate_filename(filename)
    if not 0 < size <= MAX_AUDIO_BYTES:
        raise VoiceError("录音文件须大于 0 字节且不超过 25 MB。")


def _api_key() -> str:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise VoiceError("请先设置 OpenAI 官方 API 密钥 OPENAI_API_KEY。")
    return api_key


def _question(text: str) -> str:
    question = text.strip()
    if not question:
        raise VoiceError("录音中没有识别到问题，请录一段更清晰的语音。")
    return question


def transcribe(path: Path) -> str:
    """用 OpenAI 将指定录音转成原语言文本。空转写或音频服务失败时抛出 VoiceError。"""
    if not path.is_file():
        _validate_filename(path.name)
        raise VoiceError("请指定一个已有的录音文件。")
    validate_audio(path.name, path.stat().st_size)
    try:
        from openai import OpenAI, OpenAIError
    except ImportError as error:
        raise VoiceError("请先在实战目录运行 uv sync --extra voice 安装语音依赖。") from error

    try:
        # 录音只送往官方端点，避免复用仓库里用于文本模型的代理配置。
        with OpenAI(api_key=_api_key(), base_url=_OPENAI_URL, timeout=60.0) as client:
            with path.open("rb") as audio:
                result = client.audio.transcriptions.create(model=_TRANSCRIBE_MODEL, file=audio)
    except OpenAIError as error:
        raise VoiceError("录音转写失败，请检查网络、API 密钥和模型访问权限。") from error
    return _question(result.text)


def transcribe_audio(filename: str, audio: bytes, cancelled: Event) -> str:
    """在同步工作线程转写已获批准的内存录音，可用 cancelled 中止本地请求。"""
    validate_audio(filename, len(audio))
    return asyncio.run(_transcribe_audio(filename, audio, cancelled))


async def _transcribe_audio(filename: str, audio: bytes, cancelled: Event) -> str:
    if cancelled.is_set():
        raise VoiceError("录音转写已中止。")
    try:
        from openai import (
            APIConnectionError, AsyncOpenAI, AuthenticationError, DefaultAsyncHttpxClient,
            OpenAIError, PermissionDeniedError,
        )
    except ImportError as error:
        raise VoiceError("请先在实战目录运行 uv sync --extra voice 安装语音依赖。") from error

    try:
        # 审批只授权发送到显示的域名，转写客户端拒绝跟随重定向。
        async with AsyncOpenAI(
            api_key=_api_key(), base_url=_OPENAI_URL, timeout=_UI_TIMEOUT, max_retries=0,
            http_client=DefaultAsyncHttpxClient(follow_redirects=False),
        ) as client:
            if cancelled.is_set():
                raise VoiceError("录音转写已中止。")
            # SDK 的网络超时按阶段计时，外层期限同时限制整次上传与转写。
            request = asyncio.create_task(asyncio.wait_for(
                client.audio.transcriptions.create(model=_TRANSCRIBE_MODEL, file=(filename, audio)),
                timeout=_UI_TIMEOUT,
            ))
            try:
                while not cancelled.is_set():
                    done, _ = await asyncio.wait((request,), timeout=0.05)
                    if done and not cancelled.is_set():
                        return _question(request.result().text)
                raise VoiceError("录音转写已中止。")
            finally:
                if not request.done():
                    request.cancel()
                await asyncio.gather(request, return_exceptions=True)
    except (APIConnectionError, asyncio.TimeoutError) as error:
        raise VoiceError("录音转写失败，网络连接中断或请求超时。") from error
    except (AuthenticationError, PermissionDeniedError) as error:
        raise VoiceError("录音转写失败，请检查 OpenAI API 密钥和模型访问权限。") from error
    except OpenAIError as error:
        raise VoiceError("OpenAI 转写服务未能处理这段录音。") from error


def speak(answer: str) -> None:
    """用 macOS 已安装的普通话语音朗读文本。无法朗读时抛出 VoiceError。"""
    try:
        voices = subprocess.run(["/usr/bin/say", "-v", "?"], capture_output=True, text=True, check=True).stdout
        voice = re.search(r"^(.+?)[ \t]+zh_(?:CN|TW)[ \t]+#", voices, re.MULTILINE)
        if voice is None:
            raise VoiceError("请在 macOS 系统设置中安装普通话语音后重试。")
        subprocess.run(
            ["/usr/bin/say", "-v", voice[1], "-f", "-"],
            input=answer, capture_output=True, encoding="utf-8", check=True,
        )
    except FileNotFoundError as error:
        raise VoiceError("系统朗读需要 macOS。") from error
    except subprocess.CalledProcessError as error:
        raise VoiceError("系统语音朗读失败，请检查 macOS 的语音和音频设置。") from error
