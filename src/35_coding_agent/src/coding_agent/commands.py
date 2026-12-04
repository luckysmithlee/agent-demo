"""用系统沙箱在隔离工作区运行测试。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter


def child_env(scratch: Path) -> dict[str, str]:
    """使用独立的临时目录并关闭测试插件自动加载。

    不继承 PYTHONPATH、PYTEST_ADDOPTS 等变量，防止工作区外的路径或配置悄悄进入子进程。
    """
    env = {key: os.environ[key] for key in ("LANG", "LC_ALL", "LC_CTYPE") if key in os.environ}
    env.update(HOME=str(scratch), TMPDIR=str(scratch), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", NO_COLOR="1", TERM="dumb")
    return env


def sandbox_command(command: list[str], cwd: Path, scratch: Path, report: Path | None) -> list[str]:
    """用 macOS 沙箱限制读写和网络；没有可用后端时抛出 OSError。"""
    launcher = Path("/usr/bin/sandbox-exec")
    if sys.platform != "darwin" or not launcher.is_file():
        raise OSError("运行测试需要可用的 macOS sandbox-exec")
    # 只挂靠解释器及已安装依赖，不给子进程读取整个用户目录的权限。
    python = Path(sys.executable)
    executables = {python.resolve()}
    link = python
    while link not in executables:
        executables.add(link)
        if not link.is_symlink():
            break
        link = Path(os.path.abspath(link.parent / link.readlink()))
    install = sysconfig.get_paths()
    readable = [cwd, Path("/System/Library"), Path("/usr/lib"), Path("/usr/share/zoneinfo"), Path("/usr/share/terminfo")]
    readable.extend(Path(install[key]) for key in ("stdlib", "platstdlib", "purelib", "platlib"))
    literals = [
        Path("/"), *sorted(executables), Path(sys.prefix) / "pyvenv.cfg",
        Path("/dev/null"), Path("/dev/urandom"), Path("/private/etc/localtime"),
    ]
    libdir, library = sysconfig.get_config_vars("LIBDIR", "LDLIBRARY")
    if libdir and library:
        literals.append(Path(libdir) / library)

    files = " ".join(f"(subpath {json.dumps(str(path.resolve()), ensure_ascii=False)})" for path in readable)
    files += " " + " ".join(
        f"(literal {json.dumps(str(entry), ensure_ascii=False)})"
        for path in literals for entry in (path, path.resolve())
    )
    writable = f"(subpath {json.dumps(str(scratch), ensure_ascii=False)})"
    if report is not None:
        writable += f" (literal {json.dumps(str(report.resolve()), ensure_ascii=False)})"
    executable_rules = " ".join(
        f"(literal {json.dumps(str(path), ensure_ascii=False)})" for path in sorted(executables)
    )
    # 启动解释器和定位 pytest 根目录需要查询沿途目录，但无需读取其中的文件。
    ancestors = {ancestor for binary in executables for ancestor in (binary, *binary.parents)}
    ancestors.update(cwd.resolve().parents)
    metadata = " ".join(
        f"(literal {json.dumps(str(path), ensure_ascii=False)})"
        for path in sorted(ancestors)
    )
    profile = f"""(version 1)
(deny default)
(allow process-exec {executable_rules})
(allow sysctl-read)
(allow file-read-metadata {metadata})
(allow file-read* {files})
(allow file-map-executable {files})
(allow file-write* {writable} (literal "/dev/null"))
"""
    return [str(launcher), "-p", profile, *command]


def run_child(command: list[str], cwd: Path, *, timeout: float, report: Path | None = None) -> dict:
    """在工作区内运行子进程，stdin 关闭、stdout 与 stderr 合并后捕获。

    子进程只能写入临时目录和验收器指定的 JUnit 报告。沙箱无法初始化时返回 error。
    """
    started = perf_counter()
    try:
        if command[:3] != [sys.executable, "-m", "pytest"]:
            raise OSError("隔离子进程只允许运行 pytest")
        cwd = cwd.resolve()
        if report is not None and report.resolve() != cwd / ".junit.xml":
            raise OSError("JUnit 报告必须写入工作区的 .junit.xml")
        # 先用受信解释器加载 pytest，避免工作区中的同名模块接管启动。
        isolated_command = [sys.executable, "-I", "-B", "-u", *command[1:]]
        with TemporaryDirectory(prefix=".coding-agent-pytest-", dir=cwd) as directory:
            scratch = Path(directory).resolve()
            process = subprocess.run(
                sandbox_command(isolated_command, cwd, scratch, report), cwd=cwd, env=child_env(scratch),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, errors="replace", timeout=timeout,
            )
        code, output = process.returncode, process.stdout or ""
        status = "ok" if code >= 0 and not output.startswith("sandbox-exec:") else "error"
    except subprocess.TimeoutExpired as exc:
        # 超时时 subprocess 返回的输出仍是字节串
        output = exc.stdout or ""
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        status, code = "timeout", None
    except OSError as exc:
        status, code, output = "error", None, f"无法启动命令：{exc.strerror or exc}"
    return {"status": status, "exit_code": code, "output": output,
            "duration_ms": round((perf_counter() - started) * 1000)}
