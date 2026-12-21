#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨平台控制台启动器：按 Python 版本创建隔离环境并启动 Streamlit。"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Mapping, Sequence

MINIMUM_PYTHON = (3, 11)
REQUIRED_IMPORTS = (
    "streamlit",
    "pandas",
    "sklearn",
    "numpy",
    "altair",
    "PIL",
    "starlette",
    "uvicorn",
)


def python_supported(version_info: Sequence[int]) -> bool:
    return tuple(version_info[:2]) >= MINIMUM_PYTHON


def lock_file_name(version_info: Sequence[int]) -> str:
    return (
        "requirements-py311.lock"
        if tuple(version_info[:2]) == (3, 11)
        else "requirements.lock"
    )


def venv_directory(
    project_dir: Path,
    version_info: Sequence[int],
) -> Path:
    major, minor = version_info[:2]
    return project_dir / f".venv-{major}{minor}"


def venv_python_path(
    venv_dir: Path,
    *,
    platform_name: str | None = None,
) -> Path:
    current_platform = os.name if platform_name is None else platform_name
    if current_platform == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def validate_port(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("端口必须是整数") from exc
    if not 1 <= port <= 65_535:
        raise argparse.ArgumentTypeError("端口必须在 1 到 65535 之间")
    return port


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _environment() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _run(
    command: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    quiet: bool = False,
) -> int:
    return subprocess.run(
        list(command),
        cwd=cwd,
        env=dict(env),
        check=False,
        stdout=subprocess.DEVNULL if quiet else None,
        stderr=subprocess.DEVNULL if quiet else None,
    ).returncode


def _dependencies_ready(
    python_path: Path,
    marker_path: Path,
    requirements_hash: str,
    *,
    project_dir: Path,
    env: Mapping[str, str],
) -> bool:
    if not marker_path.exists():
        return False
    try:
        if marker_path.read_text(encoding="ascii").strip() != requirements_hash:
            return False
    except OSError:
        return False
    return _dependencies_healthy(
        python_path,
        project_dir=project_dir,
        env=env,
    )


def _dependencies_healthy(
    python_path: Path,
    *,
    project_dir: Path,
    env: Mapping[str, str],
) -> bool:
    import_code = "import " + ",".join(REQUIRED_IMPORTS)
    if _run(
        [str(python_path), "-c", import_code],
        cwd=project_dir,
        env=env,
        quiet=True,
    ) != 0:
        return False
    return _run(
        [str(python_path), "-m", "pip", "check"],
        cwd=project_dir,
        env=env,
        quiet=True,
    ) == 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动网络运维智能诊断控制台")
    parser.add_argument(
        "--port",
        type=validate_port,
        default=8501,
        help="监听端口，默认 8501",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="不自动打开浏览器",
    )
    args = parser.parse_args(argv)
    if not python_supported(sys.version_info):
        print(
            f"启动失败：需要 Python {MINIMUM_PYTHON[0]}.{MINIMUM_PYTHON[1]} "
            f"或更高版本，当前为 {sys.version.split()[0]}。",
            file=sys.stderr,
        )
        return 2

    project_dir = Path(__file__).resolve().parent.parent
    requirements_path = project_dir / lock_file_name(sys.version_info)
    if not requirements_path.exists():
        print(f"启动失败：缺少锁定依赖文件 {requirements_path.name}", file=sys.stderr)
        return 2
    venv_dir = venv_directory(project_dir, sys.version_info)
    python_path = venv_python_path(venv_dir)
    marker_path = venv_dir / ".deps_ready"
    env = _environment()

    if not python_path.exists():
        print(f"正在创建 Python {sys.version_info.major}.{sys.version_info.minor} 虚拟环境：{venv_dir.name}")
        result = _run(
            [sys.executable, "-m", "venv", str(venv_dir)],
            cwd=project_dir,
            env=env,
        )
        if result != 0 or not python_path.exists():
            print("启动失败：无法创建虚拟环境，请确认已安装 venv 组件。", file=sys.stderr)
            return 1

    requirements_hash = file_sha256(requirements_path)
    if not _dependencies_ready(
        python_path,
        marker_path,
        requirements_hash,
        project_dir=project_dir,
        env=env,
    ):
        print(f"正在安装锁定依赖：{requirements_path.name}")
        result = _run(
            [
                str(python_path),
                "-m",
                "pip",
                "install",
                "-r",
                str(requirements_path),
            ],
            cwd=project_dir,
            env=env,
        )
        if result != 0:
            print("启动失败：依赖安装失败，请检查网络连接。", file=sys.stderr)
            return 1
        if not _dependencies_healthy(
            python_path,
            project_dir=project_dir,
            env=env,
        ):
            print(
                "启动失败：依赖安装完成但导入或一致性检查未通过。",
                file=sys.stderr,
            )
            return 1
        marker_path.write_text(requirements_hash, encoding="ascii")

    command = [
        str(python_path),
        "-m",
        "streamlit",
        "run",
        str(project_dir / "app.py"),
        f"--server.port={args.port}",
        "--server.address=127.0.0.1",
        f"--server.headless={'true' if args.headless else 'false'}",
        "--browser.gatherUsageStats=false",
        "--server.showEmailPrompt=false",
    ]
    print(f"控制台地址：http://localhost:{args.port}")
    print("按 Ctrl+C 停止服务。")
    return _run(command, cwd=project_dir, env=env)


if __name__ == "__main__":
    sys.exit(main())
