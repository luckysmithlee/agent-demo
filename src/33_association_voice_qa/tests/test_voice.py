import asyncio
import sys
from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace

import pytest

from association_voice_qa import __main__ as cli
from association_voice_qa.voice import MAX_AUDIO_BYTES, VoiceError, speak, transcribe, transcribe_audio, validate_audio


def test_audio_transcript_uses_same_query_path(monkeypatch, tmp_path, capsys):
    audio = tmp_path / "question.m4a"
    audio.write_bytes(b"sample-audio")

    def create(*, model, file):
        assert model == "gpt-transcribe"
        assert file.name == str(audio)
        assert file.read() == b"sample-audio"
        return SimpleNamespace(text=" 请查活动。 ")

    def openai(*, api_key, base_url, timeout):
        assert api_key == "test-key"
        assert base_url == "https://api.openai.com/v1"
        audio_api = SimpleNamespace(transcriptions=SimpleNamespace(create=create))
        return nullcontext(SimpleNamespace(audio=audio_api))

    def answer_question(question):
        assert question == "请查活动。"
        return "这是活动查询结果。"

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unrelated.example")
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=openai, OpenAIError=RuntimeError))
    monkeypatch.setattr(cli, "answer_question", answer_question)
    cli.main(["--audio", str(audio)])
    recorded = capsys.readouterr()
    cli.main(["--text", "请查活动。"])
    typed = capsys.readouterr()

    assert recorded.out == typed.out == "这是活动查询结果。\n"
    assert recorded.err == "识别结果：请查活动。\n"
    assert typed.err == ""
    assert audio.read_bytes() == b"sample-audio"


@pytest.mark.parametrize(("filename", "content", "error"), [
    ("question.txt", b"irrelevant", "录音格式不受支持"),
    ("missing.wav", None, "已有的录音文件"),
    ("empty.wav", b"", "不超过 25 MB"),
])
def test_transcribe_rejects_invalid_audio_before_cloud_import(monkeypatch, tmp_path, filename, content, error):
    audio = tmp_path / filename
    if content is not None:
        audio.write_bytes(content)
    monkeypatch.setitem(sys.modules, "openai", None)
    with pytest.raises(VoiceError, match=error):
        transcribe(audio)


def test_speak_uses_installed_mandarin_voice_and_stdin(monkeypatch):
    calls = []

    def run(command, **options):
        calls.append((command, options))
        return SimpleNamespace(stdout="Samantha en_US # Hello\n美佳 zh_TW # 你好\n")

    monkeypatch.setattr("association_voice_qa.voice.subprocess.run", run)
    answer = "协会制度的来源是《会员章程》。"
    speak(answer)

    assert calls[0][0] == ["/usr/bin/say", "-v", "?"]
    assert calls[1][0] == ["/usr/bin/say", "-v", "美佳", "-f", "-"]
    assert calls[1][1]["input"] == answer


def _mock_audio_client(monkeypatch, create):
    def client(**options):
        assert options == {
            "api_key": "test-key", "base_url": "https://api.openai.com/v1", "timeout": 30.0,
            "max_retries": 0, "http_client": {"follow_redirects": False},
        }
        audio = SimpleNamespace(transcriptions=SimpleNamespace(create=create))
        return nullcontext(SimpleNamespace(audio=audio))

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unrelated.example")
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(
        AsyncOpenAI=client, APIConnectionError=ConnectionError, AuthenticationError=PermissionError,
        PermissionDeniedError=PermissionError, OpenAIError=ValueError, DefaultAsyncHttpxClient=dict,
    ))


def test_approved_audio_uses_memory_upload(monkeypatch):
    async def create(*, model, file):
        assert model == "gpt-transcribe"
        assert file == ("问题.wav", b"audio")
        return SimpleNamespace(text=" 查场地。 ")

    _mock_audio_client(monkeypatch, create)
    assert transcribe_audio("问题.wav", b"audio", Event()) == "查场地。"


@pytest.mark.parametrize(("provider_error", "message"), [
    (ConnectionError, "网络连接中断"),
    (TimeoutError, "请求超时"),
    (PermissionError, "模型访问权限"),
    (ValueError, "转写服务未能处理"),
])
def test_transcribe_audio_surfaces_safe_error(monkeypatch, provider_error, message):
    async def create(**kwargs):
        raise provider_error("内部错误含敏感请求内容")

    _mock_audio_client(monkeypatch, create)
    with pytest.raises(VoiceError, match=message) as error:
        transcribe_audio("question.m4a", b"audio", Event())
    assert "敏感" not in str(error.value)


def test_interrupt_cancels_inflight_audio_request(monkeypatch):
    cancelled = Event()
    transport_cancelled = Event()

    async def create(**kwargs):
        cancelled.set()
        try:
            await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            transport_cancelled.set()
            raise

    _mock_audio_client(monkeypatch, create)
    with pytest.raises(VoiceError, match="已中止"):
        transcribe_audio("question.webm", b"audio", cancelled)
    assert transport_cancelled.is_set()


def test_interrupt_before_upload_does_not_load_sdk(monkeypatch):
    cancelled = Event()
    cancelled.set()
    monkeypatch.setitem(sys.modules, "openai", None)
    with pytest.raises(VoiceError, match="已中止"):
        transcribe_audio("question.wav", b"audio", cancelled)


def test_validation_rejects_paths_and_oversize_recordings():
    for filename in ("../question.wav", "docs\\question.wav", 'a"b.wav', "a\nb.wav", "长" * 200 + ".wav"):
        with pytest.raises(VoiceError, match="录音文件名"):
            validate_audio(filename, 1)
    validate_audio("问题.WAV", MAX_AUDIO_BYTES)
    with pytest.raises(VoiceError, match="不超过 25 MB"):
        validate_audio("问题.wav", MAX_AUDIO_BYTES + 1)
