"""工具白名单、模型可见的参数描述和工作区调用分发。"""

from dataclasses import dataclass

from .workspace import Workspace

_SPECS = {
    "read_file": ("读取工作区内的 UTF-8 文件", ("path",)),
    "write_file": ("在工作区内新建 UTF-8 文件，需要审批", ("path", "content")),
}


@dataclass(frozen=True)
class ToolCall:
    """模型选定的工具及其参数，执行前须通过白名单校验。"""

    name: str
    arguments: dict[str, str]


class ToolError(ValueError):
    """可以作为工具观察返回给模型的失败。"""


class Tools:
    """向模型公开并执行工作区工具，审批由运行时完成。"""

    def schemas(self) -> list[dict]:
        """每次生成独立的 JSON Schema 描述，供模型选择工具。"""
        return [
            {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": {key: {"type": "string"} for key in keys},
                    "required": list(keys),
                    "additionalProperties": False,
                },
            }
            for name, (description, keys) in _SPECS.items()
        ]

    def validate(self, call: ToolCall) -> None:
        """拒绝未知工具、缺失或多余参数，以及非字符串值。"""
        if not isinstance(call.name, str) or call.name not in _SPECS:
            raise ToolError("工具未注册")
        _, keys = _SPECS[call.name]
        if (
            not isinstance(call.arguments, dict)
            or call.arguments.keys() != set(keys)
            or any(not isinstance(value, str) for value in call.arguments.values())
        ):
            raise ToolError("工具参数与 schema 不匹配")

    def requires_approval(self, name: str) -> bool:
        """写入会改变工作区，必须先经运行时审批。"""
        return name == "write_file"

    def call(self, call: ToolCall, workspace: Workspace) -> str:
        """调用已注册工具，将预期的文件错误转为可展示信息。"""
        self.validate(call)
        try:
            return getattr(workspace, call.name)(**call.arguments)
        except FileExistsError as exc:
            raise ToolError("文件已存在，不能覆盖") from exc
        except PermissionError as exc:
            raise ToolError("文件路径越界或无访问权限") from exc
        except UnicodeError as exc:
            raise ToolError("文件内容必须是有效的 UTF-8") from exc
        except OSError as exc:
            raise ToolError("工作区文件操作失败") from exc
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
