"""Start and stop the loopback workers owned by a desktop session."""

from contextlib import ExitStack
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException
from importlib.util import find_spec
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from typing import Callable


class StartupError(Exception):
    pass


class StartupCancelled(Exception):
    pass


@dataclass(frozen=True)
class LocalSession:
    port: int
    token: str = field(repr=False)
    notice: str = ""


def _require(path: Path, label: str) -> Path:
    if not path.is_file():
        raise StartupError(f"{label} is missing. See the setup instructions in README.md.\n\n{path}")
    return path


def _available_ports(count: int) -> list[int]:
    with ExitStack() as sockets:
        listeners = [sockets.enter_context(socket.socket()) for _ in range(count)]
        for listener in listeners:
            listener.bind(("127.0.0.1", 0))
        return [listener.getsockname()[1] for listener in listeners]


def _stop(child: subprocess.Popen) -> None:
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


def _start(stack: ExitStack, label: str, command: list[str], cwd: Path, env: dict) -> subprocess.Popen:
    try:
        child = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        raise StartupError(f"Could not start {label}. Check the setup instructions in README.md.") from None
    stack.callback(_stop, child)
    return child


def _ready(child: subprocess.Popen, label: str, port: int, path: str, cancel: Event,
           accepts: Callable[[object], bool], token: str = "", timeout: float = 75) -> None:
    deadline = monotonic() + timeout
    while not cancel.is_set() and monotonic() < deadline:
        code = child.poll()
        if code is not None:
            raise StartupError(f"{label} stopped during startup (exit code {code}). See README.md for setup.")
        connection = HTTPConnection("127.0.0.1", port, timeout=0.75)
        try:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            connection.request("GET", path, headers=headers)
            with connection.getresponse() as response:
                if response.status == 200 and accepts(json.loads(response.read(256 * 1024))):
                    if cancel.is_set():
                        raise StartupCancelled
                    return
        except (OSError, HTTPException, ValueError):
            pass
        finally:
            connection.close()
        cancel.wait(0.2)
    if cancel.is_set():
        raise StartupCancelled
    raise StartupError(f"{label} did not become ready in time. Check the setup instructions in README.md.")


def _language_ready(value: object) -> bool:
    return isinstance(value, list) and any(
        isinstance(language, dict) and language.get("longCode") == "en-US" for language in value
    )


def _healthy(value: object) -> bool:
    return isinstance(value, dict) and value.get("status") == "ok"


_QWEN_ALIAS = "qwen35-4b-original"


def _launch_qwen(stack: ExitStack, project: Path, port: int, cancel: Event, env: dict) -> str:
    model = _require(project / ".runtimes/models/Qwen3.5-4B-Q8_0.gguf", "The original Qwen model")
    backends = Path.home() / ".lmstudio/extensions/backends"
    llama = _require(backends / "llama.cpp-win-x86_64-nvidia-cuda12-avx2-2.67.0/llama-server.exe",
                     "The local llama.cpp CUDA backend")
    vendor = backends / "vendor/win-llama-cuda12-vendor-v2"
    _require(vendor / "cudart64_12.dll", "The local llama.cpp CUDA libraries")
    token = token_urlsafe(32)
    qwen_env = {**env, "PATH": str(vendor) + os.pathsep + env.get("PATH", "")}
    with TemporaryDirectory(prefix="grammar-checker-") as temp:
        key = Path(temp) / "qwen-key.txt"
        key.write_text(token + "\n", encoding="ascii")
        qwen = _start(stack, "Qwen", [str(llama), "--model", str(model), "--alias", _QWEN_ALIAS,
                      "--host", "127.0.0.1", "--port", str(port), "--device", "CUDA0", "--gpu-layers", "all",
                      "--ctx-size", "2048", "--parallel", "1", "--no-webui", "--no-cache-prompt",
                      "--reasoning", "off", "--api-key-file", str(key)], project, qwen_env)
        _ready(qwen, "Qwen", port, "/health", cancel, _healthy, token)
    return token


def launch_services(stack: ExitStack, project: Path, with_qwen: bool | None, cancel: Event,
                    announce: Callable[[str], None]) -> LocalSession:
    if cancel.is_set():
        raise StartupCancelled
    if any(find_spec(package) is None for package in ("fastapi", "pydantic", "starlette", "uvicorn")):
        raise StartupError("Install requirements-api.txt in the project environment before opening the app.")

    runtime = project / ".runtimes"
    java = _require(runtime / "jdk-17.0.21.1+2-jre/bin/java.exe", "The portable Java runtime")
    lt_dir = runtime / "LanguageTool-6.6"
    jar = _require(lt_dir / "languagetool-server.jar", "LanguageTool 6.6")
    python = _require(Path(sys.executable).with_name("python.exe"), "The project Python interpreter")
    lt_port, api_port, *qwen_ports = _available_ports(2 if with_qwen is False else 3)
    env = {key: value for key, value in os.environ.items() if key not in {"GRAMMAR_API_TOKEN", "LM_API_TOKEN"}}
    api_env = {**env, "GRAMMAR_API_TOKEN": token_urlsafe(32)}

    announce("Starting LanguageTool…")
    lt = _start(stack, "LanguageTool", [str(java), "-Xmx1g", "-cp", str(jar),
                "org.languagetool.server.HTTPServer", "--port", str(lt_port)], lt_dir, env)
    _ready(lt, "LanguageTool", lt_port, "/v2/languages", cancel, _language_ready)

    api_command = [str(python), "-m", "grammar_checker.api", "--port", str(api_port),
                   "--lt", f"http://127.0.0.1:{lt_port}"]
    if cancel.is_set():
        raise StartupCancelled
    notice = ""
    if with_qwen is not False:
        announce("Starting the local Qwen model…")
        qwen_port = qwen_ports[0]
        with ExitStack() as qwen_worker:
            try:
                qwen_token = _launch_qwen(qwen_worker, project, qwen_port, cancel, env)
            except (StartupError, OSError):
                if with_qwen is True:
                    raise
                notice = "Qwen could not start. LanguageTool is available for this session."
            else:
                stack.enter_context(qwen_worker.pop_all())
                api_env["LM_API_TOKEN"] = qwen_token
                api_command.extend(["--llm", f"http://127.0.0.1:{qwen_port}", "--model", _QWEN_ALIAS])

    if cancel.is_set():
        raise StartupCancelled
    announce("Starting the local API…")
    api = _start(stack, "The local API", api_command, project, api_env)
    _ready(api, "The local API", api_port, "/health", cancel, _healthy, api_env["GRAMMAR_API_TOKEN"])
    return LocalSession(api_port, api_env["GRAMMAR_API_TOKEN"], notice)
