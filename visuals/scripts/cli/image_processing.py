"""Raster inspection, deterministic delivery recipes and vector checks."""

from __future__ import annotations

import mimetypes
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from image_common import ImageGenerationError, InputError, run, safe_output, sha256


SVG_ALLOWED_ELEMENTS = {
    "svg",
    "g",
    "path",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "defs",
    "linearGradient",
    "radialGradient",
    "stop",
    "clipPath",
    "mask",
    "title",
    "desc",
}


def image_info(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise InputError(f"image not found: {path}")
    identify = shutil.which("identify")
    if not identify:
        raise ImageGenerationError("identify is required for image inspection")
    fmt = "%m\n%w\n%h\n%z\n%[colorspace]\n%[channels]"
    result = run(
        (identify, "-quiet", "-format", fmt, str(path)), capture=True, check=False
    )
    if result.returncode != 0:
        raise ImageGenerationError(
            f"cannot decode image: {path}: {result.stderr.strip()}"
        )
    parts = result.stdout.splitlines()
    if len(parts) != 6:
        raise ImageGenerationError(f"unexpected identify output for {path}")
    format_name, width, height, depth, colorspace, channels = parts
    return {
        "path": str(path.resolve()),
        "format": format_name,
        "mime": mimetypes.guess_type(path.name)[0],
        "width": int(width),
        "height": int(height),
        "aspect_ratio": round(int(width) / int(height), 6),
        "bit_depth": int(depth),
        "colorspace": colorspace,
        "channels": channels,
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
    }


def validate_svg(path: Path) -> list[str]:
    warnings: list[str] = []
    if path.stat().st_size > 10 * 1024 * 1024:
        raise ImageGenerationError("SVG exceeds the 10 MiB validation limit")
    source = path.read_text(encoding="utf-8")
    if "<!DOCTYPE" in source.upper() or "<!ENTITY" in source.upper():
        raise ImageGenerationError("SVG document types and entities are rejected")
    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        raise ImageGenerationError(f"invalid SVG XML: {exc}") from exc
    for element in root.iter():
        local = element.tag.rsplit("}", 1)[-1]
        if local not in SVG_ALLOWED_ELEMENTS:
            raise ImageGenerationError(f"unsafe or unsupported SVG element: {local}")
        for name, value in element.attrib.items():
            attr = name.rsplit("}", 1)[-1].lower()
            normalized = value.strip().lower()
            if attr.startswith("on"):
                raise ImageGenerationError(f"event handler rejected in SVG: {attr}")
            if attr in {"href", "src"} and (
                normalized.startswith(("http:", "https:", "//", "data:", "file:"))
                or local == "image"
            ):
                raise ImageGenerationError(
                    f"external or embedded resource rejected in SVG: {value}"
                )
            if "url(" in normalized and "url(#" not in normalized:
                raise ImageGenerationError(
                    f"external CSS resource rejected in SVG: {value}"
                )
    if root.tag.rsplit("}", 1)[-1] != "svg":
        raise ImageGenerationError("SVG root element is missing")
    if not root.get("viewBox") and not (root.get("width") and root.get("height")):
        warnings.append("SVG has neither viewBox nor explicit width and height")
    return warnings


def process_web(
    source: Path, out_dir: Path, widths: list[int], force: bool
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = source.stem
    outputs: list[Path] = []
    for width in widths:
        if width <= 0:
            raise InputError("web widths must be positive")
        with tempfile.TemporaryDirectory(prefix="visuals-image-") as temporary:
            temp_png = Path(temporary) / f"{stem}-{width}.png"
            run(
                (
                    "vipsthumbnail",
                    str(source),
                    "--size",
                    str(width),
                    "--output",
                    str(temp_png),
                )
            )
            for extension in ("png", "webp", "avif"):
                target = out_dir / f"{stem}-{width}.{extension}"
                safe_output(target, force)
                if extension == "png":
                    shutil.copy2(temp_png, target)
                    if shutil.which("optipng"):
                        run(("optipng", "-quiet", "-o3", str(target)), check=False)
                elif extension == "webp":
                    run(
                        (
                            "cwebp",
                            "-quiet",
                            "-q",
                            "82",
                            str(temp_png),
                            "-o",
                            str(target),
                        )
                    )
                else:
                    run(("convert", str(temp_png), "-quality", "55", str(target)))
                image_info(target)
                outputs.append(target)
    return outputs


def color_count(path: Path) -> int:
    result = run(
        ("identify", "-quiet", "-format", "%k", str(path)), capture=True, check=False
    )
    if result.returncode != 0 or not result.stdout.strip().isdigit():
        raise ImageGenerationError(f"could not measure source color count: {path}")
    return int(result.stdout.strip())


def compare_vector_render(source: Path, svg: Path) -> float:
    info = image_info(source)
    with tempfile.TemporaryDirectory(prefix="visuals-image-svg-") as temporary:
        rendered = Path(temporary) / "rendered.png"
        if shutil.which("resvg"):
            result = run(
                (
                    "resvg",
                    "--width",
                    str(info["width"]),
                    "--height",
                    str(info["height"]),
                    str(svg),
                    str(rendered),
                ),
                capture=True,
                check=False,
            )
        else:
            result = run(
                (
                    "convert",
                    "-background",
                    "none",
                    str(svg),
                    "-resize",
                    f"{info['width']}x{info['height']}!",
                    str(rendered),
                ),
                capture=True,
                check=False,
            )
        if result.returncode != 0 or not rendered.is_file():
            raise ImageGenerationError(
                f"could not independently render SVG: {result.stderr.strip()}"
            )
        comparison = run(
            ("compare", "-metric", "RMSE", str(source), str(rendered), "null:"),
            capture=True,
            check=False,
        )
        match = re.search(r"\(([\d.]+)\)", comparison.stderr)
        if not match:
            raise ImageGenerationError("could not calculate SVG raster comparison")
        return float(match.group(1))


def process_vector(source: Path, target: Path, force: bool) -> tuple[Path, float]:
    if not shutil.which("vtracer"):
        raise ImageGenerationError(
            "VTracer is not installed; run doctor for the optional vector capability"
        )
    colors = color_count(source)
    if colors > 512:
        raise InputError(
            f"source has {colors} colors and is not suitable for automatic vectorization "
            "(limit: 512); deliver it as raster"
        )
    target = safe_output(target, force)
    run(
        (
            "vtracer",
            "--input",
            str(source),
            "--output",
            str(target),
            "--preset",
            "poster",
        )
    )
    validate_svg(target)
    difference = compare_vector_render(source, target)
    if difference > 0.25:
        target.unlink(missing_ok=True)
        raise ImageGenerationError(
            f"vector render differs too much from source (normalized RMSE {difference:.4f})"
        )
    return target, difference
