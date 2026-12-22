import argparse
import csv
import hashlib
import json
import sys
import zipfile
from pathlib import Path, PurePosixPath


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_member(archive: zipfile.ZipFile, name: str) -> str:
    digest = hashlib.sha256()
    with archive.open(name) as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_source_roots(values: list[str]) -> dict[str, Path]:
    roots: dict[str, Path] = {}
    for value in values:
        name, separator, raw_path = value.partition("=")
        if not separator or not name or not raw_path:
            raise RuntimeError(f"Invalid source root; expected NAME=PATH: {value}")
        if name in roots:
            raise RuntimeError(f"Duplicate source root name: {name}")
        roots[name] = Path(raw_path).resolve(strict=True)
    return roots


def iter_source_files(path: Path):
    if path.is_file():
        yield path, path.name
        return
    for source in sorted(path.rglob("*")):
        if source.is_file() and not source.is_symlink():
            yield source, source.relative_to(path).as_posix()


def source_hash_index(roots: dict[str, Path], sizes: set[int]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    for name, root in roots.items():
        for source, relative in iter_source_files(root):
            try:
                if source.stat().st_size not in sizes:
                    continue
                digest = sha256_file(source)
            except OSError as error:
                raise RuntimeError(f"Could not inspect source input {source}: {error}") from error
            index.setdefault(digest, []).append(f"{name}:{relative}")
    return {digest: sorted(matches) for digest, matches in index.items()}


def component_family(
    package_path: str,
    source_matches: list[str],
) -> str:
    lower_path = package_path.lower()
    lower_matches = " ".join(source_matches).lower()
    if lower_path.startswith("licenses/vlc"):
        return "VLC license and notice files"
    if lower_path.startswith("licenses/ffmpeg"):
        return "FFmpeg license and notice files"
    if lower_path.startswith("vlc/") or "vlc-runtime:" in lower_matches:
        return "VLC"
    if "ffmpeg-runtime:" in lower_matches or lower_path in {
        "ffmpeg.exe",
        "ffprobe.exe",
    }:
        return "FFmpeg"
    if lower_path == "node.exe" or "node:" in lower_matches:
        return "Node.js"
    if lower_path.startswith("youtube_webview/publish/"):
        return ".NET / WebView2 host"
    if lower_path == "kielplay.exe":
        return "KielPlay application / PyInstaller"
    if (
        lower_path.startswith(("pyside6/", "shiboken6/"))
        or "python-packages:pyside6/" in lower_matches
        or "python-packages:shiboken6/" in lower_matches
    ):
        return "Qt for Python"
    if lower_path.startswith("licenses/python/"):
        return "Python package license files"
    if lower_path.startswith("licenses/pythonruntime/"):
        return "CPython runtime license"
    if lower_path.startswith("licenses/dotnetruntime/"):
        return ".NET runtime license files"
    if lower_path.startswith("licenses/microsoft.web.webview2/"):
        return "WebView2 license files"
    if lower_path.startswith("assets/"):
        return "Generated Store assets"
    if lower_path in {"appxmanifest.xml", "[content_types].xml", "appxblockmap.xml"}:
        return "MSIX package metadata"
    if Path(lower_path).name.startswith("python3") and lower_path.endswith(".dll"):
        return "CPython runtime"
    if lower_path.endswith((".dll", ".exe", ".pyd")):
        return "Native runtime or extension (unresolved)"
    return "Application or bundled Python content (unresolved)"


def read_pe_versions(path: Path | None) -> dict[str, dict[str, str]]:
    if path is None:
        return {}
    if not path.is_file():
        raise FileNotFoundError(f"PE version metadata is missing: {path}")
    versions = {}
    with path.open(newline="", encoding="utf-8-sig") as source:
        for row in csv.DictReader(source):
            package_path = row.get("package_path", "").replace("\\", "/")
            if not package_path or package_path in versions:
                raise RuntimeError(
                    f"Invalid or duplicate PE version metadata path: {package_path}"
                )
            versions[package_path] = {
                key: row.get(key, "")
                for key in ("file_version", "product_version", "company_name", "original_filename")
            }
    return versions


def create_inventory(
    msix: Path,
    inventory_path: Path,
    component_path: Path,
    source_roots: dict[str, Path],
    build_metadata_path: Path,
    pe_versions_path: Path | None,
) -> None:
    try:
        build_metadata = json.loads(build_metadata_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not read build component metadata: {error}") from error
    if not isinstance(build_metadata, dict):
        raise RuntimeError("Build component metadata must be a JSON object.")

    try:
        with zipfile.ZipFile(msix) as archive:
            members = [
                info for info in archive.infolist()
                if not info.is_dir()
            ]
            names = [info.filename for info in members]
            if len(names) != len(set(names)):
                raise RuntimeError("The MSIX contains duplicate file paths.")
            for name in names:
                path = PurePosixPath(name)
                if path.is_absolute() or ".." in path.parts or "\\" in name:
                    raise RuntimeError(f"Unsafe package path in MSIX: {name}")

            sizes = {info.file_size for info in members}
            sources = source_hash_index(source_roots, sizes)
            pe_versions = read_pe_versions(pe_versions_path)
            inventory_path.parent.mkdir(parents=True, exist_ok=True)
            file_count = 0
            matched_count = 0
            with inventory_path.open("w", newline="", encoding="utf-8") as output:
                writer = csv.writer(output)
                writer.writerow(
                    (
                        "package_path",
                        "size_bytes",
                        "sha256",
                        "component_family",
                        "file_version",
                        "product_version",
                        "company_name",
                        "original_filename",
                        "exact_build_reference_matches",
                    )
                )
                for info in sorted(members, key=lambda member: member.filename):
                    digest = sha256_member(archive, info.filename)
                    matches = sources.get(digest, [])
                    if matches:
                        matched_count += 1
                    versions = pe_versions.get(info.filename, {})
                    writer.writerow(
                        (
                            info.filename,
                            info.file_size,
                            digest,
                            component_family(info.filename, matches),
                            versions.get("file_version", ""),
                            versions.get("product_version", ""),
                            versions.get("company_name", ""),
                            versions.get("original_filename", ""),
                            ";".join(matches),
                        )
                    )
                    file_count += 1
    except (OSError, zipfile.BadZipFile) as error:
        raise RuntimeError(f"Could not inventory MSIX package {msix}: {error}") from error

    component_path.parent.mkdir(parents=True, exist_ok=True)
    result = {
        "schema_version": 1,
        "msix": {
            "file": msix.name,
            "sha256": sha256_file(msix),
            "package_file_count": file_count,
        },
        "inventory": {
            "csv_file": inventory_path.name,
            "csv_sha256": sha256_file(inventory_path),
            "files_with_exact_source_hash_match": matched_count,
            "files_without_exact_source_hash_match": file_count - matched_count,
            "note": (
                "A hash match proves byte identity with the named source or "
                "intermediate build-output reference only. It does not establish "
                "complete source provenance or license applicability. No match "
                "means this inventory did not trace that file to a reference."
            ),
        },
        "build_component_metadata": build_metadata,
    }
    component_path.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    versions = build_metadata.get("versions", [])
    version_summary = ", ".join(
        f"{item.get('name')}={item.get('version')}"
        for item in versions
        if isinstance(item, dict)
    )
    print(
        f"MSIX SHA-256: {result['msix']['sha256']}; "
        f"files: {file_count}; exact source/build-reference matches: "
        f"{matched_count}; unmatched: {file_count - matched_count}"
    )
    if version_summary:
        print(f"Component versions: {version_summary}")
    distributions = build_metadata.get("build_environment_distributions", [])
    if isinstance(distributions, list):
        print(
            "Python build-environment distributions recorded: "
            f"{len(distributions)} (not proof all are packaged)"
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--msix", type=Path, required=True)
    parser.add_argument("--inventory-csv", type=Path, required=True)
    parser.add_argument("--component-json", type=Path, required=True)
    parser.add_argument("--build-metadata-json", type=Path, required=True)
    parser.add_argument("--pe-versions-csv", type=Path)
    parser.add_argument("--source-root", action="append", default=[])
    args = parser.parse_args()

    create_inventory(
        args.msix.resolve(strict=True),
        args.inventory_csv.resolve(),
        args.component_json.resolve(),
        parse_source_roots(args.source_root),
        args.build_metadata_json.resolve(strict=True),
        args.pe_versions_csv.resolve(strict=True) if args.pe_versions_csv else None,
    )
    print(f"Created exact MSIX package inventory at {args.inventory_csv}")


if __name__ == "__main__":
    try:
        main()
    except (FileNotFoundError, RuntimeError) as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
