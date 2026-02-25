#!/usr/bin/env python3
"""Export all ComputeShader kernel DXBC blobs from an AssetRipper output folder."""

from __future__ import annotations

import argparse
import json
import re
import struct
from pathlib import Path


RESOURCE_KEYS = ("cbs", "textures", "builtinSamplers", "inBuffers", "outBuffers")
SCAN_EXTENSIONS = {".asset", ".shader", ".compute", ".txt", ".yaml", ".yml"}


def parse_thread_group(hex_str: str) -> list[int] | None:
    try:
        data = bytes.fromhex(hex_str)
    except ValueError:
        return None
    if len(data) < 12:
        return None
    x, y, z = struct.unpack("<III", data[:12])
    return [x, y, z]


def _new_kernel() -> dict:
    return {
        "name": None,
        "code_hex": None,
        "thread_group_size": None,
        "resources": {k: [] for k in RESOURCE_KEYS},
    }


def parse_compute_shader_file(file_path: Path, root_dir: Path) -> list[dict]:
    kernels: list[dict] = []

    in_compute_shader = False
    in_kernel_block = False
    in_compilation_context = False

    shader_name: str | None = None
    current_kernel: dict | None = None
    current_section: str | None = None
    section_indent = -1

    def flush_kernel() -> None:
        nonlocal current_kernel
        if current_kernel is not None and current_kernel.get("code_hex"):
            kernels.append(current_kernel)
        current_kernel = None

    with file_path.open("r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.rstrip("\n")
            stripped = line.strip()
            indent = len(line) - len(line.lstrip(" "))

            # New Unity object boundary.
            if stripped.startswith("--- !u!"):
                if in_compute_shader:
                    flush_kernel()
                in_compute_shader = False
                in_kernel_block = False
                in_compilation_context = False
                shader_name = None
                current_section = None
                section_indent = -1
                continue

            if stripped == "ComputeShader:":
                in_compute_shader = True
                in_kernel_block = False
                in_compilation_context = False
                shader_name = None
                current_section = None
                section_indent = -1
                continue

            if not in_compute_shader:
                continue

            if indent == 2 and stripped.startswith("m_Name: "):
                shader_name = stripped.split(": ", 1)[1] or None
                continue

            if stripped == "m_CompilationContext:":
                in_compilation_context = True
                in_kernel_block = False
                flush_kernel()
                current_section = None
                section_indent = -1
                continue

            if in_compilation_context:
                continue

            if stripped == "kernels:" and indent == 4:
                in_kernel_block = True
                continue

            if not in_kernel_block:
                continue

            if indent == 4 and re.match(r"^-\s+serializedVersion:\s+\d+$", stripped):
                flush_kernel()
                current_kernel = _new_kernel()
                current_section = None
                section_indent = -1
                continue

            if current_kernel is None:
                continue

            if current_section is not None and indent <= section_indent and not stripped.startswith("- name: "):
                current_section = None
                section_indent = -1

            if indent == 6 and stripped.startswith("name: "):
                current_kernel["name"] = stripped.split(": ", 1)[1]
                continue

            section_match = re.match(
                r"^(cbs|textures|builtinSamplers|inBuffers|outBuffers):(\s*\[\])?$",
                stripped,
            )
            if section_match:
                sec = section_match.group(1)
                if section_match.group(2):
                    current_section = None
                    section_indent = -1
                else:
                    current_section = sec
                    section_indent = indent
                continue

            if current_section is not None and indent >= section_indent and stripped.startswith("- name: "):
                resource_name = stripped.split(": ", 1)[1]
                current_kernel["resources"][current_section].append(resource_name)
                continue

            if stripped.startswith("code: "):
                current_kernel["code_hex"] = stripped.split(": ", 1)[1].strip()
                continue

            if stripped.startswith("threadGroupSize: "):
                tg_hex = stripped.split(": ", 1)[1].strip()
                current_kernel["thread_group_size"] = parse_thread_group(tg_hex)
                continue

    if in_compute_shader:
        flush_kernel()

    rel = file_path.relative_to(root_dir).as_posix()
    for idx, kernel in enumerate(kernels):
        if not kernel.get("name"):
            kernel["name"] = f"kernel_{idx}"
        kernel["source_asset"] = rel
        kernel["compute_name"] = shader_name if shader_name else file_path.stem

    return kernels


def find_candidate_files(root_dir: Path) -> list[Path]:
    if root_dir.is_file():
        return [root_dir]

    assets_dir = root_dir / "ExportedProject" / "Assets"
    scan_root = assets_dir if assets_dir.is_dir() else root_dir

    candidates: list[Path] = []
    for path in scan_root.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() not in SCAN_EXTENSIONS:
            continue
        candidates.append(path)
    return sorted(candidates)


def collect_all_kernels(root_dir: Path) -> list[dict]:
    all_kernels: list[dict] = []
    for file_path in find_candidate_files(root_dir):
        try:
            text_head = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "ComputeShader:" not in text_head:
            continue
        all_kernels.extend(parse_compute_shader_file(file_path, root_dir))
    return all_kernels


def export_kernels(kernels: list[dict], output_dir: Path) -> list[dict]:
    output_dir.mkdir(parents=True, exist_ok=True)

    summary: list[dict] = []
    for idx, kernel in enumerate(kernels):
        kernel_name = str(kernel.get("name") or f"kernel_{idx}")
        compute_name = str(kernel.get("compute_name") or "ComputeShader")

        safe_compute = re.sub(r"[^A-Za-z0-9_.-]", "_", compute_name)
        safe_kernel = re.sub(r"[^A-Za-z0-9_.-]", "_", kernel_name)
        dxbc_name = f"{idx:04d}_{safe_compute}_{safe_kernel}.dxbc"
        dxbc_path = output_dir / dxbc_name

        code_hex = str(kernel.get("code_hex") or "")
        try:
            dxbc_bytes = bytes.fromhex(code_hex)
        except ValueError as exc:
            source = kernel.get("source_asset", "unknown")
            raise ValueError(f"Invalid hex code in {source} / {kernel_name}") from exc

        with dxbc_path.open("wb") as f:
            f.write(dxbc_bytes)

        entry = {
            "index": idx,
            "name": kernel_name,
            "compute_name": compute_name,
            "source_asset": kernel.get("source_asset"),
            "dxbc_file": dxbc_path.name,
            "dxbc_size": len(dxbc_bytes),
            "thread_group_size": kernel.get("thread_group_size"),
            "resources": kernel.get("resources", {}),
        }
        summary.append(entry)

    return summary


def write_summary_files(summary: list[dict], output_dir: Path) -> None:
    json_path = output_dir / "kernels_summary.json"
    txt_path = output_dir / "kernels_summary.txt"

    with json_path.open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    lines: list[str] = []
    for item in summary:
        tg = item.get("thread_group_size")
        tg_text = "unknown" if tg is None else f"{tg[0]} x {tg[1]} x {tg[2]}"

        lines.append(f"[{item['index']}] {item['name']}")
        lines.append(f"  compute_name: {item.get('compute_name', 'unknown')}")
        lines.append(f"  source_asset: {item.get('source_asset', 'unknown')}")
        lines.append(f"  dxbc: {item['dxbc_file']} ({item['dxbc_size']} bytes)")
        lines.append(f"  thread_group_size: {tg_text}")

        resources = item.get("resources", {})
        for key in RESOURCE_KEYS:
            vals = resources.get(key, [])
            val_text = ", ".join(vals) if vals else "(none)"
            lines.append(f"  {key}: {val_text}")
        lines.append("")

    with txt_path.open("w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip() + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export all ComputeShader kernel DXBC blobs from AssetRipper output"
    )
    parser.add_argument(
        "input",
        nargs="?",
        default=".",
        help="AssetRipper output folder (or a single .asset file)",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default=None,
        help="Directory for exported .dxbc and summaries (default: <input>/ExtractedKernels)",
    )
    args = parser.parse_args()

    input_path = Path(args.input).resolve()
    if not input_path.exists():
        raise FileNotFoundError(f"input path not found: {input_path}")

    if args.output_dir:
        output_dir = Path(args.output_dir).resolve()
    else:
        default_base = input_path.parent if input_path.is_file() else input_path
        output_dir = (default_base / "ExtractedKernels").resolve()

    kernels = collect_all_kernels(input_path)
    if not kernels:
        raise RuntimeError("No ComputeShader kernels with DXBC code found")

    summary = export_kernels(kernels, output_dir)
    write_summary_files(summary, output_dir)

    print(f"Found {len(summary)} kernels")
    print(f"Output: {output_dir}")
    print(f"Summary JSON: {output_dir / 'kernels_summary.json'}")
    print(f"Summary TXT : {output_dir / 'kernels_summary.txt'}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
