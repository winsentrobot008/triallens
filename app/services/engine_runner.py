"""Run the isolated Node/Playwright engine and stream its progress."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from ..config import Settings

ProgressCallback = Callable[[int, str, str], None]


_active_processes: set[subprocess.Popen[str]] = set()
_process_lock = threading.Lock()


def shutdown_all() -> None:
    """Stop every running browser engine process (container SIGTERM path)."""
    with _process_lock:
        processes = list(_active_processes)
        _active_processes.clear()
    for process in processes:
        _kill_tree(process)


class EngineError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


STAGE_LABELS = {
    1: ("Reviewer enters and reads the first screen", "体验官入场与首屏感知"),
    2: ("Walks the main path and captures evidence", "核心路径实操与截图取证"),
    3: ("Checks visuals and friction points", "视觉与卡点诊断"),
    4: ("Writes the human trial report", "撰写真人试用报告"),
}


def stage_label(stage: int, language: str) -> str:
    en, zh = STAGE_LABELS.get(stage, ("Working", "处理中"))
    return zh if language == "zh" else en


def _kill_tree(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
        )
    else:
        process.kill()


def _validate_result(result: Any, report_dir: Path) -> dict[str, Any]:
    if not isinstance(result, dict) or result.get("schema") != "triallens.facts/1":
        raise EngineError("ENGINE_BAD_RESULT", "The browser engine returned an unexpected result.")
    pages = result.get("pages")
    if not isinstance(pages, list) or not pages:
        raise EngineError("ENGINE_NO_PAGES", "The browser engine could not review any page.")
    screenshots = result.get("screenshots")
    if not isinstance(screenshots, list) or not screenshots:
        raise EngineError("ENGINE_NO_SCREENSHOTS", "The browser engine captured no screenshots.")
    shots_dir = (report_dir / "screenshots").resolve()
    clean_shots = []
    for shot in screenshots:
        file_name = str(shot.get("file") or "")
        candidate = (shots_dir / file_name).resolve()
        if shots_dir not in candidate.parents or not candidate.exists():
            raise EngineError("ENGINE_BAD_SCREENSHOT", "The browser engine returned an invalid screenshot path.")
        clean_shots.append(
            {
                "file": candidate.name,
                "label": str(shot.get("label") or "")[:120],
                "caption": str(shot.get("caption") or "")[:180],
            }
        )
    result["screenshots"] = clean_shots
    return result


def _resolve_node_bin(configured: str) -> str:
    """Use the configured Node binary when it exists, else fall back to PATH.

    A portable deployment can inherit a TRIALLENS_NODE_BIN copied from another
    host, so an absolute path that no longer exists must not break the engine.
    """
    value = (configured or "").strip()
    if value and (value in {"node", "node.exe"} or Path(value).is_file()):
        return value
    found = shutil.which("node") or shutil.which("node.exe")
    if found:
        return found
    for program_files in (os.environ.get("ProgramFiles", r"C:\Program Files"), r"C:\Program Files (x86)"):
        candidate = Path(program_files) / "nodejs" / "node.exe"
        if candidate.is_file():
            return str(candidate)
    return value or "node"


def run_engine(
    settings: Settings,
    *,
    report_dir: Path,
    target_url: str,
    persona_id: str,
    language: str,
    custom_goal: str,
    max_pages: int,
    viewport: dict[str, Any],
    is_mobile: bool,
    patience_seconds: float,
    on_progress: ProgressCallback,
) -> dict[str, Any]:
    runner = settings.engine_dir / "run-trial.mjs"
    if not runner.exists():
        raise EngineError("ENGINE_MISSING", "The browser engine is not installed.")
    report_dir.mkdir(parents=True, exist_ok=True)
    command = [
        _resolve_node_bin(settings.node_bin),
        str(runner),
        "--url",
        target_url,
        "--persona",
        persona_id,
        "--out",
        str(report_dir),
        "--language",
        language,
        "--custom-goal",
        custom_goal[:200],
        "--max-pages",
        str(max_pages),
        "--viewport",
        f"{viewport.get('width', 1280)}x{viewport.get('height', 800)}",
        "--mobile",
        "1" if is_mobile else "0",
        "--patience",
        str(patience_seconds),
        "--headless",
        "1" if settings.engine_headless else "0",
    ]
    env = os.environ.copy()
    memory_flag = f"--max-old-space-size={max(256, settings.engine_memory_mb)}"
    env["NODE_OPTIONS"] = (env.get("NODE_OPTIONS", "") + " " + memory_flag).strip()
    try:
        process = subprocess.Popen(
            command,
            cwd=str(settings.engine_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except FileNotFoundError as exc:
        raise EngineError("ENGINE_NODE_MISSING", "The Node runtime is not available on this host.") from exc
    with _process_lock:
        _active_processes.add(process)
    stderr_tail: list[str] = []

    def read_stdout() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            stripped = line.strip()
            if stripped.startswith("TL_PROGRESS "):
                try:
                    event = json.loads(stripped[len("TL_PROGRESS ") :])
                    stage = int(event.get("stage", 1))
                    detail = str(event.get("detail", ""))[:200]
                    on_progress(stage, stage_label(stage, language), detail)
                except (ValueError, TypeError, json.JSONDecodeError):
                    continue

    def read_stderr() -> None:
        assert process.stderr is not None
        for line in process.stderr:
            stderr_tail.append(line.rstrip())
            if len(stderr_tail) > 40:
                del stderr_tail[: len(stderr_tail) - 40]

    threads = [
        threading.Thread(target=read_stdout, daemon=True),
        threading.Thread(target=read_stderr, daemon=True),
    ]
    for thread in threads:
        thread.start()
    try:
        return_code = process.wait(timeout=settings.engine_timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        _kill_tree(process)
        raise EngineError("ENGINE_TIMEOUT", "The browser review took too long and was stopped.") from exc
    finally:
        with _process_lock:
            _active_processes.discard(process)
        for thread in threads:
            thread.join(timeout=2)

    result_path = report_dir / "result.json"
    if return_code != 0:
        detail = " | ".join(stderr_tail[-3:])[:300] or f"engine exited with {return_code}"
        raise EngineError("ENGINE_FAILED", detail)
    if not result_path.exists():
        raise EngineError("ENGINE_NO_RESULT", "The browser engine produced no result file.")
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EngineError("ENGINE_BAD_RESULT", "The browser engine result could not be read.") from exc
    return _validate_result(result, report_dir)
