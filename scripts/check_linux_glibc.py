"""Verify Linux ELF binaries/libraries do not require glibc newer than a target baseline."""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from collections.abc import Iterable, Sequence

ELF_MAGIC = b"\x7fELF"
GLIBC_VERSION_RE = re.compile(r"\bGLIBC_(\d+)\.(\d+)(?:\.(\d+))?\b")


def parse_version(version_str: str) -> tuple[int, ...]:
    parts = [int(part) for part in version_str.strip().split(".") if part != ""]
    if len(parts) < 2:
        raise ValueError(f"Invalid GLIBC version string: {version_str!r}")
    return tuple(parts)


def version_key(version: tuple[int, ...]) -> tuple[int, int, int]:
    major = version[0] if len(version) > 0 else 0
    minor = version[1] if len(version) > 1 else 0
    patch = version[2] if len(version) > 2 else 0
    return (major, minor, patch)


def format_version(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)


def extract_glibc_versions_from_readelf(output: str) -> list[tuple[int, ...]]:
    """Parse GLIBC_X.Y[.Z] versions from `readelf --version-info` output."""
    versions: set[tuple[int, ...]] = set()
    in_version_needs = False
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith("Version needs section"):
            in_version_needs = True
            continue
        if stripped.startswith("Version symbols section") or stripped.startswith(
            "Version definition section"
        ):
            in_version_needs = False
            continue
        if not in_version_needs:
            continue
        for match in GLIBC_VERSION_RE.finditer(line):
            major = int(match.group(1))
            minor = int(match.group(2))
            patch = match.group(3)
            if patch is not None:
                versions.add((major, minor, int(patch)))
            else:
                versions.add((major, minor))
    return sorted(versions, key=version_key)


def is_elf_file(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("rb") as fh:
            return fh.read(4) == ELF_MAGIC
    except OSError:
        return False


def iter_elf_files(paths: Sequence[Path]) -> Iterable[Path]:
    seen: set[Path] = set()
    for raw_path in paths:
        if raw_path.is_file():
            if is_elf_file(raw_path):
                resolved = raw_path.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    yield raw_path
            continue
        if raw_path.is_dir():
            for root, _dirs, files in os.walk(raw_path):
                for name in sorted(files):
                    candidate = Path(root) / name
                    if is_elf_file(candidate):
                        resolved = candidate.resolve()
                        if resolved not in seen:
                            seen.add(resolved)
                            yield candidate


def inspect_elf_glibc_versions(path: Path) -> list[tuple[int, ...]]:
    proc = subprocess.run(
        ["readelf", "--version-info", "-W", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        raise RuntimeError(f"readelf failed for {path} (exit={proc.returncode}): {stderr}")
    return extract_glibc_versions_from_readelf(proc.stdout)


def check_paths(
    paths: Sequence[Path],
    max_glibc: tuple[int, ...],
) -> tuple[int, tuple[int, ...] | None, list[tuple[Path, tuple[int, ...]]]]:
    checked_count = 0
    highest_seen: tuple[int, ...] | None = None
    violations: list[tuple[Path, tuple[int, ...]]] = []
    max_key = version_key(max_glibc)

    for elf_path in iter_elf_files(paths):
        checked_count += 1
        versions = inspect_elf_glibc_versions(elf_path)
        if not versions:
            continue
        file_max = max(versions, key=version_key)
        if highest_seen is None or version_key(file_max) > version_key(highest_seen):
            highest_seen = file_max
        if version_key(file_max) > max_key:
            violations.append((elf_path, file_max))

    return checked_count, highest_seen, violations


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify ELF binaries/libraries do not require GLIBC newer than --max-glibc."
    )
    parser.add_argument(
        "--max-glibc",
        default="2.35",
        help="Maximum allowed GLIBC version (default: 2.35 for Ubuntu 22.04 / Debian 12).",
    )
    parser.add_argument(
        "paths",
        nargs="+",
        type=Path,
        help="Files or directories to scan recursively for ELF binaries.",
    )
    args = parser.parse_args(argv)

    max_glibc = parse_version(args.max_glibc)
    missing = [p for p in args.paths if not p.exists()]
    if missing:
        print(
            "GLIBC check failed: missing path(s): " + ", ".join(str(p) for p in missing),
            file=sys.stderr,
        )
        return 1

    checked_count, highest_seen, violations = check_paths(args.paths, max_glibc)
    if checked_count == 0:
        print("GLIBC check failed: no ELF binaries found in target paths.", file=sys.stderr)
        return 1

    highest_label = format_version(highest_seen) if highest_seen else "none"
    if violations:
        print(
            f"GLIBC compatibility check FAILED: {len(violations)}/{checked_count} ELF file(s) "
            f"require GLIBC > {format_version(max_glibc)} (highest found: GLIBC_{highest_label}):",
            file=sys.stderr,
        )
        for path, ver in sorted(violations, key=lambda item: version_key(item[1]), reverse=True):
            print(f"  - {path}: GLIBC_{format_version(ver)}", file=sys.stderr)
        return 1

    print(
        f"GLIBC compatibility check PASSED: scanned {checked_count} ELF file(s), "
        f"highest required GLIBC is {highest_label} (limit: {format_version(max_glibc)})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
