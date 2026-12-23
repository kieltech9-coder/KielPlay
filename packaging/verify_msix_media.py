import argparse
import hashlib
import json
import sys
from urllib.parse import unquote
import zipfile
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_zip_member(archive: zipfile.ZipFile, member: str) -> str:
    digest = hashlib.sha256()
    with archive.open(member) as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def runtime_files(root: Path):
    return sorted(path for path in root.rglob("*") if path.is_file())


def reject_vlc_runtime(archive: zipfile.ZipFile) -> None:
    forbidden = []
    for member in archive.namelist():
        parts = [part.lower() for part in member.split("/") if part]
        filename = parts[-1] if parts else ""
        if (
            any(part == "vlc" or part.startswith("vlc-") for part in parts)
            or filename.startswith(("libvlc", "vlc-cache"))
            or filename.startswith(("python_vlc-", "python-vlc-"))
        ):
            forbidden.append(member)
    if forbidden:
        raise RuntimeError(
            "The proprietary MSIX must not contain VLC runtime or obsolete "
            f"VLC paths: {forbidden[:10]}."
        )


def verify_ffmpeg(archive: zipfile.ZipFile, bin_dir: Path) -> int:
    selected = [
        path
        for path in sorted(bin_dir.iterdir())
        if path.is_file()
        and (
            path.name.lower() in {"ffmpeg.exe", "ffprobe.exe"}
            or path.suffix.lower() == ".dll"
        )
    ]
    if not {"ffmpeg.exe", "ffprobe.exe"}.issubset(
        {path.name.lower() for path in selected}
    ):
        raise RuntimeError("The staged FFmpeg runtime is missing ffmpeg.exe or ffprobe.exe.")

    packaged_names = {
        name.lower(): name
        for name in archive.namelist()
        if "/" not in name.rstrip("/")
    }
    for source in selected:
        member = packaged_names.get(source.name.lower())
        if member is None:
            raise RuntimeError(f"FFmpeg runtime file is missing from MSIX: {source.name}")
        if sha256_file(source) != sha256_zip_member(archive, member):
            raise RuntimeError(f"FFmpeg runtime hash mismatch in MSIX: {source.name}")
    return len(selected)


def verify_ffmpeg_license(archive: zipfile.ZipFile, license_path: Path) -> None:
    member = "licenses/FFmpeg/LICENSE.txt"
    if member not in archive.namelist():
        raise RuntimeError(f"FFmpeg license file is missing from MSIX: {member}")
    if sha256_file(license_path) != sha256_zip_member(archive, member):
        raise RuntimeError(f"FFmpeg license hash mismatch in MSIX: {member}")


def verify_notice_candidates(
    archive: zipfile.ZipFile,
    notices_root: Path,
    prefix: str,
    component: str,
) -> int:
    expected = {
        path.relative_to(notices_root).as_posix(): path
        for path in runtime_files(notices_root)
    }
    packaged = {}
    for name in archive.namelist():
        if not name.startswith(prefix) or name.endswith("/"):
            continue
        relative = unquote(name[len(prefix) :])
        if relative in packaged:
            raise RuntimeError(
                f"Multiple {component} notice MSIX entries decode to the same path: "
                f"{relative}"
            )
        packaged[relative] = name
    if set(expected) != set(packaged):
        missing = sorted(set(expected) - set(packaged))
        unexpected = sorted(set(packaged) - set(expected))
        raise RuntimeError(
            f"{component} notice-candidate file set differs from the staged source. "
            f"Missing: {missing[:10]}; unexpected: {unexpected[:10]}."
        )

    for relative, source in expected.items():
        member = packaged[relative]
        if sha256_file(source) != sha256_zip_member(archive, member):
            raise RuntimeError(
                f"{component} notice-candidate file hash mismatch in MSIX: "
                f"{prefix}{relative}"
            )
    return len(expected)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--msix", type=Path, required=True)
    parser.add_argument("--ffmpeg-bin", type=Path, required=True)
    parser.add_argument("--ffmpeg-license", type=Path, required=True)
    parser.add_argument("--ffmpeg-notices", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ffmpeg-run-id", required=True)
    args = parser.parse_args()

    msix = args.msix.resolve(strict=True)
    ffmpeg_bin = args.ffmpeg_bin.resolve(strict=True)
    ffmpeg_license = args.ffmpeg_license.resolve(strict=True)
    ffmpeg_notices = args.ffmpeg_notices.resolve(strict=True)
    with zipfile.ZipFile(msix) as archive:
        reject_vlc_runtime(archive)
        ffmpeg_count = verify_ffmpeg(archive, ffmpeg_bin)
        verify_ffmpeg_license(archive, ffmpeg_license)
        ffmpeg_notice_count = verify_notice_candidates(
            archive,
            ffmpeg_notices,
            "licenses/FFmpeg-Source-Candidates/",
            "FFmpeg",
        )

    msix_hash = sha256_file(msix)
    inventory_path = args.output.parent / "MSIX-PACKAGE-FILE-INVENTORY.csv"
    component_path = args.output.parent / "MSIX-COMPONENT-INVENTORY.json"
    if not inventory_path.is_file() or not component_path.is_file():
        raise RuntimeError("The exact MSIX component inventory is missing.")
    try:
        component_data = json.loads(component_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"The MSIX component inventory is invalid: {error}") from error
    if not isinstance(component_data, dict):
        raise RuntimeError("The MSIX component inventory must contain a JSON object.")
    msix_inventory = component_data.get("msix", {})
    inventory_summary = component_data.get("inventory", {})
    if not isinstance(msix_inventory, dict) or not isinstance(inventory_summary, dict):
        raise RuntimeError("The MSIX component inventory has invalid metadata records.")
    if (
        msix_inventory.get("file") != msix.name
        or msix_inventory.get("sha256") != msix_hash
        or msix_inventory.get("package_file_count", 0) <= 0
        or inventory_summary.get("csv_file") != inventory_path.name
        or inventory_summary.get("csv_sha256") != sha256_file(inventory_path)
    ):
        raise RuntimeError(
            "The exact MSIX component inventory does not identify this package."
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = (
        "Store submission candidate MSIX media runtime verification\n"
        f"MSIX: {msix.name}\n"
        f"MSIX SHA-256: {msix_hash}\n"
        f"FFmpeg source workflow run: {args.ffmpeg_run_id}\n"
        f"FFmpeg runtime files hash-verified: {ffmpeg_count}\n"
        "FFmpeg license file hash-verified: 1\n"
        f"FFmpeg notice-candidate files hash-verified: {ffmpeg_notice_count}\n"
        "VLC runtime and notice-candidate files: not included\n"
        f"MSIX package file inventory: {inventory_path.name}\n"
        f"MSIX component/version inventory: {component_path.name}\n"
        f"MSIX package files inventoried: {msix_inventory['package_file_count']}\n"
    )
    args.output.write_text(report, encoding="utf-8")
    print(
        f"Verified {ffmpeg_count} FFmpeg files "
        f"against {msix.name} (SHA-256 {msix_hash}). "
        f"Also verified the FFmpeg license plus {ffmpeg_notice_count} "
        "FFmpeg notice-candidate files."
    )


if __name__ == "__main__":
    try:
        main()
    except (FileNotFoundError, RuntimeError, zipfile.BadZipFile) as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
