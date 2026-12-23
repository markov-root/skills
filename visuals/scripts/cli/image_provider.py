"""Fail-closed Codex adapter for the raster workflows."""

from __future__ import annotations

import json
import math
import os
import signal
import stat
import subprocess
import tempfile
from pathlib import Path

from image_common import InputError, ProviderError

DEFAULT_TIMEOUT = 600
BACKEND = "codex-built-in-image-gen"


class ProviderTimeout(ProviderError):
    exit_code = 6


def timeout_seconds(value: str | float | None) -> float:
    raw = (
        value
        if value is not None
        else os.environ.get("VISUALS_IMAGE_TIMEOUT", DEFAULT_TIMEOUT)
    )
    try:
        seconds = float(raw)
        if math.isfinite(seconds) and seconds > 0:
            return seconds
    except (TypeError, ValueError):
        pass
    raise InputError("provider timeout must be a positive finite number of seconds")


def _command(output: Path, prompt: str, refs: list[dict[str, str]]) -> list[str]:
    instruction = (
        "Use the built-in image_gen tool, not an API-key fallback. Generate exactly one image.\n"
        "Use any attached images in the roles described by the prompt.\n\n"
        f"{prompt}\n\n"
        f"Save the final PNG to exactly: {output}\nReport the saved path."
    )
    command = [
        "codex",
        "exec",
        "-C",
        str(output.parent),
        "-s",
        "workspace-write",
        "--skip-git-repo-check",
    ]
    for ref in refs:
        command.extend(("--image", ref["path"]))
    # `--image` takes several values; `--` stops it swallowing the prompt (else codex reads stdin).
    return [*command, "--", instruction]


def _run(command: list[str], seconds: float) -> None:
    try:
        with subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as proc:
            try:
                stdout, stderr = proc.communicate(timeout=seconds)
            except subprocess.TimeoutExpired as exc:
                # Terminate the whole invocation, not only the parent holding the pipes.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                tail = (
                    (exc.stderr or exc.output or b"")[-1000:]
                    .decode(errors="replace")
                    .strip()
                )
                raise ProviderTimeout(
                    f"Codex timed out after {seconds:g}s"
                    + (f": {tail}" if tail else "")
                ) from None
    except OSError as exc:
        raise ProviderError(f"cannot start Codex: {exc}") from exc
    if proc.returncode:
        tail = (stderr or stdout)[-1000:].decode(errors="replace").strip()
        raise ProviderError(
            f"Codex failed (exit {proc.returncode})" + (f": {tail}" if tail else "")
        )


def codex_generate(
    output: Path,
    prompt: str,
    refs: list[dict[str, str]],
    *,
    dry_run: bool,
    timeout: str | float | None = None,
    force: bool = False,
    transparent: bool = False,
) -> str:
    seconds = timeout_seconds(timeout)
    if transparent:
        prompt += "\nReturn an isolated cutout on a genuinely transparent background with PNG alpha; do not draw a checkerboard."
    if dry_run:
        command = _command(output.parent / "<invocation>" / "result.png", prompt, refs)
        print(
            json.dumps(
                {
                    "command": [*command[:-1], "<compiled prompt>"],
                    "prompt": prompt,
                    "output": str(output),
                    "timeout_seconds": seconds,
                },
                indent=2,
            )
        )
        return prompt

    from PIL import Image

    output = output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".visuals-image-", dir=output.parent
    ) as scratch:
        candidate = Path(scratch) / "result.png"
        _run(_command(candidate, prompt, refs), seconds)
        if not candidate.exists() or not stat.S_ISREG(candidate.lstat().st_mode):
            raise ProviderError("Codex did not produce the requested invocation PNG")
        try:
            with Image.open(candidate) as image:
                if image.format != "PNG":
                    raise ProviderError("Codex output is not a PNG")
                image.load()
                if transparent:
                    low, high = image.convert("RGBA").getchannel("A").getextrema()
                    if low != 0 or high == 0:
                        raise ProviderError(
                            "cutout has no transparent background or no visible foreground"
                        )
        except (OSError, ValueError) as exc:
            raise ProviderError(f"Codex output is not a readable PNG: {exc}") from exc
        if force:
            candidate.replace(output)
        else:
            try:
                os.link(candidate, output)
            except FileExistsError:
                raise InputError(
                    f"refusing to overwrite existing output: {output}"
                ) from None
    return prompt
