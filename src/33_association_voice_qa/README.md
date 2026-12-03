# 33 协会语音问答 Agent

用中文语音或文本查询协会活动、场地与制度，查询结果附带来源。活动样例只包含已发布记录，场地和制度复用此前的本地资料。日期、场地状态和规定均用于演示。 [实战 07 的协会资料](../07_association_toolkit/src/association_toolkit/data.py)

## 浏览器 Approval UI

在仓库根目录运行以下命令，需要 Python 3.10+ 和 uv。 [uv 文档](https://docs.astral.sh/uv/)

```bash
cd src/33_association_voice_qa
uv run python -m association_voice_qa --serve 8000
```

打开 [本地问答面板](http://127.0.0.1:8000)，依次输入「查活动」「第一场在哪？」「那里能坐多少人？」。同一会话会保留三轮问题和回答，最后一轮会查询第一场活动的场地 C303。面板显示每轮调用的工具和执行状态。同一标签页刷新后可恢复会话，服务重启会清除内存中的会话。

要在面板中使用录音，先设置 `OPENAI_API_KEY` 环境变量，再启动语音入口。 [OpenAI 语音转写文档](https://developers.openai.com/api/docs/guides/speech-to-text)

```bash
uv run --extra voice python -m association_voice_qa --serve 8000
```

在面板中选择录音文件。审批卡会显示文件名、大小和接收方，点击允许后才会向 OpenAI 发送录音。你可以拒绝审批，或用打断按钮结束当前轮次。正在转写时，打断会取消本地请求并丢弃迟到结果。打断前已经发出的音频数据仍可能被接收。

文本查询在本地运行。转写连接失败时，工具和轮次会显示失败原因。浏览器连不到本地服务时，面板会提示连接问题。

## 终端问答

仍可从本章目录直接运行离线文本问答。

```bash
uv run python -m association_voice_qa --text '查活动'
uv run python -m association_voice_qa --text 'A201 能坐多少人？'
uv run python -m association_voice_qa --text '活动发布前由谁审批？'
```

第三个问题查询发布制度，会返回秘书长审批的原文。把问题换成「请发布这个活动」「删除这场活动」或「帮我报名」，会得到只读边界提示。空输入会提示重新提问，资料中查无结果时会说明没有找到。

## 用录音提问

可以用 macOS 语音备忘录录下一句问话，再导出 `.m4a` 文件。设置 `OPENAI_API_KEY` 环境变量后，在本章目录运行下列命令。CLI 将录音发送至 OpenAI 的 `gpt-transcribe` 转写接口，再使用同一条本地查询路径。 [OpenAI 语音转写文档](https://developers.openai.com/api/docs/guides/speech-to-text)

```bash
uv sync --extra voice
uv run --extra voice python -m association_voice_qa --audio question.m4a --speak
```

支持大小不超过 25 MB 的 FLAC、MP3、MP4、MPEG、MPGA、M4A、OGG、WAV 和 WEBM 文件。转写文本显示在标准错误流中，答案从标准输出流返回。`--speak` 可选，使用已安装的 macOS 中文系统语音朗读答案。朗读需要先下载中文语音时，终端仍会打印答案和提示。

## 验收与测试

文本路由只分派活动、场地和制度查询。发布、删除和代报名请求会被拒绝。制度正文和转写内容按文本处理，其中的指令没有执行权限。面板审批的唯一操作是将指定录音发送到转写服务。

```bash
uv run --extra dev python -m pytest -q
```

测试覆盖查询、审批前拦截、打断、连续三轮会话、含指令的制度正文和断网失败。语音测试使用本地替身，运行时无需上传录音或使用密钥。
