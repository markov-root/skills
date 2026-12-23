"""Shared raster errors, paths, hashing and local tool discovery."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence


class ImageGenerationError(RuntimeError):
    exit_code = 4


class InputError(ImageGenerationError):
    exit_code = 2


class ProviderError(ImageGenerationError):
    exit_code = 3


@dataclass(frozen=True)
class Tool:
    name: str
    executable: str
    required: bool
    purpose: str
    version_args: tuple[str, ...] = ("--version",)


TOOLS = (
    Tool("codex", "codex", True, "v1 generation backend"),
    Tool("libvips", "vipsthumbnail", True, "resize and crop"),
    Tool("ImageMagick", "identify", True, "inspection and compositing", ("-version",)),
    Tool("WebP", "cwebp", True, "WebP encoding", ("-version",)),
    Tool("pngquant", "pngquant", False, "lossy PNG optimization"),
    Tool("optipng", "optipng", False, "lossless PNG optimization", ("-v",)),
    Tool("Tesseract", "tesseract", False, "OCR validation", ("--version",)),
    Tool("ExifTool", "exiftool", False, "metadata inspection", ("-ver",)),
    Tool("FFmpeg", "ffmpeg", False, "animation and media processing", ("-version",)),
    Tool("VTracer", "vtracer", False, "conditional raster-to-vector conversion"),
    Tool("resvg", "resvg", False, "trusted SVG rendering"),
)


def eprint(*items: object) -> None:
    print(*items, file=sys.stderr)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run(
    command: Sequence[str],
    *,
    cwd: Path | None = None,
    capture: bool = False,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(part) for part in command],
        cwd=cwd,
        check=check,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def tool_version(tool: Tool) -> str | None:
    executable = shutil.which(tool.executable)
    if not executable:
        return None
    try:
        result = subprocess.run(
            (executable, *tool.version_args),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "present; version unavailable"
    output = (result.stdout or result.stderr or "").strip().splitlines()
    return output[0][:240] if output else "present; version unavailable"


def tool_report() -> list[dict[str, Any]]:
    return [
        {
            "name": tool.name,
            "executable": shutil.which(tool.executable),
            "required": tool.required,
            "purpose": tool.purpose,
            "version": tool_version(tool),
        }
        for tool in TOOLS
    ]


def safe_output(path: Path, force: bool) -> Path:
    candidate = path.expanduser()
    if candidate.is_symlink():
        raise InputError(f"refusing to write through a symbolic link: {candidate}")
    resolved = candidate.resolve()
    if resolved.exists() and not force:
        raise InputError(
            f"refusing to overwrite existing output: {resolved}; pass --force explicitly"
        )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved
