import argparse
import hashlib
import re
import shutil
import sys
from pathlib import Path

from collect_source_notice_candidates import collect_notice_candidates


def verify_build_manifest(root: Path) -> set[Path]:
    manifest = root / "SHA256SUMS"
    if not manifest.is_file():
        raise FileNotFoundError(f"Build checksum manifest is missing: {manifest}")
    expected = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        if line.startswith("\\") or len(line) < 67 or line[64:66] != "  ":
            raise RuntimeError(f"Unsupported checksum entry in {manifest}: {line}")
        digest, name = line[:64], line[66:]
        if not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise RuntimeError(f"Invalid SHA-256 digest in {manifest}: {line}")
        relative = Path(name.removeprefix("./"))
        if relative.is_absolute() or ".." in relative.parts:
            raise RuntimeError(f"Unsafe checksum path in {manifest}: {name}")
        path = (root / relative).resolve(strict=True)
        if not path.is_file() or root.resolve() not in path.parents:
            raise RuntimeError(f"Invalid checksum target in {manifest}: {name}")
        if relative in expected:
            raise RuntimeError(f"Duplicate checksum target in {manifest}: {name}")
        expected[relative] = digest.lower()

    for relative, digest in expected.items():
        if sha256(root / relative) != digest:
            raise RuntimeError(f"Build checksum mismatch: {relative}")
    return set(expected)


def require_manifest_entries(
    root: Path,
    required_files: list[Path],
    manifest_entries: set[Path],
) -> None:
    missing = [
        path.relative_to(root).as_posix()
        for path in required_files
        if path.relative_to(root) not in manifest_entries
    ]
    if missing:
        raise RuntimeError(
            "Build checksum manifest does not cover required runtime files: "
            f"{missing[:10]}."
        )


def find_ffmpeg_root(artifact_root: Path) -> tuple[Path, Path]:
    candidates = []
    for executable in artifact_root.rglob("ffmpeg.exe"):
        bin_dir = executable.parent
        if (
            bin_dir.name.lower() == "bin"
            and (bin_dir / "ffprobe.exe").is_file()
            and (bin_dir.parent / "LICENSE.txt").is_file()
        ):
            candidates.append((bin_dir.parent, bin_dir))
    if len(candidates) != 1:
        raise RuntimeError(
            "Expected one FFmpeg output directory containing bin/ffmpeg.exe, "
            f"bin/ffprobe.exe, and LICENSE.txt; found {len(candidates)}."
        )
    return candidates[0]


def find_vlc_runtime(artifact_root: Path) -> Path:
    candidates = [
        path.parent
        for path in artifact_root.rglob("libvlc.dll")
        if path.parent.name == "vlc-runtime"
        and (path.parent / "libvlccore.dll").is_file()
        and (path.parent / "COPYING.txt").is_file()
        and (path.parent / "plugins").is_dir()
    ]
    if len(candidates) != 1:
        raise RuntimeError(
            "Expected one complete vlc-runtime directory in the source "
            f"artifact; found {len(candidates)}."
        )
    return candidates[0]


def find_vlc_notices(artifact_root: Path) -> Path:
    candidates = [
        path
        for path in artifact_root.rglob("vlc-source-notices")
        if path.is_dir()
        and (path / "README.txt").is_file()
        and (path / "VLC-SOURCE-NOTICE-CANDIDATES.csv").is_file()
        and (path / "files").is_dir()
    ]
    if len(candidates) != 1:
        raise RuntimeError(
            "Expected one complete VLC contrib notice candidate directory "
            f"in the source artifact; found {len(candidates)}."
        )
    return candidates[0]


def find_ffmpeg_download_cache(artifact_root: Path) -> Path:
    recipes = [
        path.parent
        for path in artifact_root.rglob("RECIPE_REVISION")
        if path.is_file()
    ]
    if len(recipes) != 1:
        raise RuntimeError(
            "Expected one FFmpeg recipe directory in the source artifact; "
            f"found {len(recipes)}."
        )
    cache = recipes[0] / ".cache" / "downloads"
    if not cache.is_dir():
        raise FileNotFoundError(
            f"FFmpeg source artifact is missing its download cache: {cache}"
        )
    return cache


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_ffmpeg(
    artifact_root: Path,
    output_dir: Path,
    notices_output_dir: Path,
) -> None:
    build_root, bin_dir = find_ffmpeg_root(artifact_root)
    manifest_entries = verify_build_manifest(build_root)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_bin = output_dir / "bin"
    output_bin.mkdir()

    selected = sorted(
        path
        for path in bin_dir.iterdir()
        if path.is_file()
        and (
            path.name.lower() in {"ffmpeg.exe", "ffprobe.exe"}
            or path.suffix.lower() == ".dll"
        )
    )
    selected_names = [path.name.lower() for path in selected]
    if len(selected_names) != len(set(selected_names)):
        raise RuntimeError("FFmpeg output contains case-insensitive filename collisions.")
    if not {"ffmpeg.exe", "ffprobe.exe"}.issubset(selected_names):
        raise RuntimeError("FFmpeg and ffprobe executables are required.")

    require_manifest_entries(
        build_root,
        [
            build_root / "LICENSE.txt",
            build_root / "build-materials" / "ffmpeg-source.tar.gz",
            *selected,
        ],
        manifest_entries,
    )
    for source in selected:
        shutil.copy2(source, output_bin / source.name)
    shutil.copy2(build_root / "LICENSE.txt", output_dir / "LICENSE.txt")
    write_runtime_manifest(output_dir)
    collect_notice_candidates(
        find_ffmpeg_download_cache(artifact_root),
        notices_output_dir,
        "ffmpeg",
        (build_root / "build-materials" / "ffmpeg-source.tar.gz",),
    )


def prepare_vlc(
    artifact_root: Path,
    output_dir: Path,
    notices_output_dir: Path,
) -> None:
    runtime = find_vlc_runtime(artifact_root)
    build_root = runtime.parent
    manifest_entries = verify_build_manifest(build_root)
    require_manifest_entries(
        build_root,
        [path for path in runtime.rglob("*") if path.is_file()],
        manifest_entries,
    )
    if any(
        path.name.lower() in {"axvlc.dll", "npvlc.dll"}
        for path in runtime.rglob("*")
        if path.is_file()
    ):
        raise RuntimeError("The VLC runtime unexpectedly contains browser plugin DLLs.")
    shutil.copytree(runtime, output_dir)
    notices = find_vlc_notices(artifact_root)
    require_manifest_entries(
        build_root,
        [path for path in notices.rglob("*") if path.is_file()],
        manifest_entries,
    )
    shutil.copytree(notices, notices_output_dir)


def write_runtime_manifest(root: Path) -> None:
    files = sorted(path for path in root.rglob("*") if path.is_file())
    if not files:
        raise RuntimeError(f"No runtime files were staged in {root}.")
    lines = [
        f"{sha256(path)}  {path.relative_to(root).as_posix()}"
        for path in files
    ]
    (root / "RUNTIME-SHA256SUMS").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--component", choices=("ffmpeg", "vlc"), required=True)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--notices-output-dir", type=Path, required=True)
    args = parser.parse_args()

    artifact_root = args.artifact_root.resolve(strict=True)
    output_dir = args.output_dir.resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError(f"Refusing to overwrite staged runtime: {output_dir}")
    notices_output_dir = args.notices_output_dir.resolve()
    if notices_output_dir.exists() and any(notices_output_dir.iterdir()):
        raise FileExistsError(
            f"Refusing to overwrite staged notice candidates: {notices_output_dir}"
        )
    if args.component == "ffmpeg":
        prepare_ffmpeg(artifact_root, output_dir, notices_output_dir)
    else:
        prepare_vlc(artifact_root, output_dir, notices_output_dir)
    print(f"Prepared {args.component} runtime at {output_dir}")


if __name__ == "__main__":
    try:
        main()
    except (FileNotFoundError, FileExistsError, RuntimeError) as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
