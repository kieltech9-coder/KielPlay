import argparse
import csv
import hashlib
import json
import re
import shutil
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

from prepare_media_artifact import (
    find_ffmpeg_root,
    find_vlc_runtime,
    sha256,
    verify_build_manifest,
)
from collect_source_notice_candidates import collect_notice_candidates
from verify_msix_media import verify_ffmpeg_license, verify_notice_candidates


VERSION = "1.0.0.0"
MSIX_NAME = f"KielPlay-{VERSION}-x64.msix"
VLC_REQUIRED_FILES = (
    "VLC-BUILD-PROVENANCE.txt",
    "VLC-COMPILER-TARGET.txt",
    "VLC-CONTRIB-INPUT-SHA256SUMS",
    "VLC-CONTRIB-PACKAGE-LIST.txt",
    "VLC-PACKAGING.txt",
    "VLC-SOURCE-COMMIT.txt",
    "VLC-SUBMODULES.txt",
    "VLC-TOOLCHAIN-PACKAGES.tsv",
    "VLC-TOOLCHAIN.txt",
    "vlc-contrib-source-inputs.tar.gz",
    "vlc-generated-build-config.tar.gz",
)


def find_unique_file(root: Path, name: str) -> Path:
    matches = [path for path in root.rglob(name) if path.is_file()]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one {name} under {root}; found {len(matches)}.")
    return matches[0]


def find_unique_dir(root: Path, name: str) -> Path:
    matches = [path for path in root.rglob(name) if path.is_dir()]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one {name} directory under {root}; found {len(matches)}.")
    return matches[0]


def copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def copy_from_source_archive(
    source_archive: Path,
    member_name: str,
    destination: Path,
) -> None:
    with tarfile.open(source_archive, mode="r:gz") as archive:
        try:
            member = archive.getmember(member_name)
        except KeyError as error:
            raise RuntimeError(
                f"Expected {member_name} in KielPlay source archive."
            ) from error
        if not member.isfile():
            raise RuntimeError(f"Source archive member is not a regular file: {member_name}")
        source = archive.extractfile(member)
        if source is None:
            raise RuntimeError(f"Cannot read source archive member: {member_name}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with source, destination.open("wb") as target:
            shutil.copyfileobj(source, target, length=1024 * 1024)


def copy_tree_without_generated(
    source: Path,
    destination: Path,
    excluded_names: set[str],
) -> None:
    def ignore(directory: str, names: list[str]) -> set[str]:
        del directory
        return {name for name in names if name in excluded_names}

    shutil.copytree(source, destination, ignore=ignore, symlinks=False)


def collect_ffmpeg(
    artifact_root: Path,
    candidate_root: Path,
) -> tuple[str, int, int]:
    build_root, _ = find_ffmpeg_root(artifact_root)
    build_manifest = verify_build_manifest(build_root)
    materials = build_root / "build-materials"
    required_materials = (
        "ffmpeg-source.tar.gz",
        "crosstool-ng-source.tar.gz",
        "crosstool-ng-inputs.tar.gz",
        "build-environment-packages.txt",
        "build-environment-versions.txt",
    )
    for name in required_materials:
        if not (materials / name).is_file():
            raise RuntimeError(f"FFmpeg build material is missing: {materials / name}")
    if not (materials / "ffmpeg-config").is_dir():
        raise RuntimeError("FFmpeg generated configuration is missing.")

    recipe_revision_file = find_unique_file(artifact_root, "RECIPE_REVISION")
    recipe_root = recipe_revision_file.parent
    revision = recipe_revision_file.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise RuntimeError(f"Invalid FFmpeg recipe revision: {revision}")
    if (recipe_root / "FFMPEG_REVISION").is_file():
        ffmpeg_revision = (recipe_root / "FFMPEG_REVISION").read_text(
            encoding="utf-8"
        ).strip()
    else:
        raise RuntimeError("Pinned FFMPEG_REVISION is missing from the recipe artifact.")
    if not re.fullmatch(r"[0-9a-f]{40}", ffmpeg_revision):
        raise RuntimeError(f"Invalid FFmpeg source revision: {ffmpeg_revision}")

    download_cache = recipe_root / ".cache" / "downloads"
    if not download_cache.is_dir():
        raise RuntimeError(
            "FFmpeg source artifact does not contain .cache/downloads; "
            "exact downloaded source inputs cannot be assembled."
        )
    cache_files = sorted(
        (
            path
            for path in download_cache.rglob("*")
            if path.is_file() and not path.is_symlink()
        ),
        key=lambda path: (
            0 if re.search(r"_[0-9a-f]{64}\.tar\.xz$", path.name) else 1,
            path.as_posix(),
        ),
    )
    if not any(
        re.search(r"_[0-9a-f]{64}\.tar\.xz$", path.name)
        for path in cache_files
    ):
        raise RuntimeError("FFmpeg source download cache is empty.")

    ffmpeg_root = candidate_root / "build-inputs" / "ffmpeg"
    recipe_destination = ffmpeg_root / "recipe"
    copy_tree_without_generated(
        recipe_root,
        recipe_destination,
        {".cache", "artifacts", ".git"},
    )
    cache_destination = ffmpeg_root / "download-cache"
    cache_destination.mkdir(parents=True, exist_ok=True)
    seen_hashes: dict[str, str] = {}
    included_count = 0
    with (ffmpeg_root / "DOWNLOAD-CACHE-MAP.csv").open(
        "w", newline="", encoding="utf-8"
    ) as mapping_file:
        writer = csv.writer(mapping_file)
        writer.writerow(("original_path", "included_path", "sha256", "status"))
        for source in cache_files:
            digest = sha256(source)
            relative = source.relative_to(download_cache).as_posix()
            is_hashed_archive = bool(
                re.search(r"_[0-9a-f]{64}\.tar\.xz$", source.name)
            )
            if digest in seen_hashes and not is_hashed_archive:
                writer.writerow(
                    (relative, seen_hashes[digest], digest, "duplicate-content")
                )
                continue
            included = f"download-cache/{relative}"
            destination = cache_destination / relative
            if destination.exists():
                destination = destination.with_name(f"{digest}-{destination.name}")
                included = destination.relative_to(ffmpeg_root).as_posix()
            copy_file(source, destination)
            seen_hashes.setdefault(digest, included)
            included_count += 1
            writer.writerow((relative, included, digest, "included"))

    materials_destination = ffmpeg_root / "build-materials"
    shutil.copytree(materials, materials_destination, symlinks=False)
    copy_file(build_root / "LICENSE.txt", ffmpeg_root / "LICENSE.txt")
    copy_file(build_root / "SHA256SUMS", ffmpeg_root / "BUILD-OUTPUT-SHA256SUMS.txt")
    build_log = find_unique_file(artifact_root, "ffmpeg-build.log")
    copy_file(build_log, ffmpeg_root / "ffmpeg-build.log")

    notice_count = collect_notice_candidates(
        download_cache,
        ffmpeg_root / "ffmpeg-source-notice-candidates",
        "ffmpeg",
        (materials / "ffmpeg-source.tar.gz",),
    )
    return ffmpeg_revision, included_count, len(build_manifest), notice_count


def collect_vlc(
    artifact_root: Path,
    candidate_root: Path,
) -> tuple[str, int, int]:
    runtime = find_vlc_runtime(artifact_root)
    build_root = runtime.parent
    build_manifest = verify_build_manifest(build_root)
    source_commit = find_unique_file(artifact_root, "VLC-SOURCE-COMMIT.txt")
    commit_text = source_commit.read_text(encoding="utf-8")
    commit_match = re.search(r"^commit\s+([0-9a-f]{40})$", commit_text, re.MULTILINE)
    if not commit_match:
        raise RuntimeError("VLC source commit record does not contain a full commit ID.")
    revision = commit_match.group(1)

    vlc_root = candidate_root / "build-inputs" / "vlc"
    vlc_root.mkdir(parents=True, exist_ok=True)
    for name in VLC_REQUIRED_FILES:
        copy_file(find_unique_file(artifact_root, name), vlc_root / name)
    source_archive = find_unique_file(artifact_root, f"vlc-source-{revision}.tar.gz")
    copy_file(source_archive, vlc_root / source_archive.name)
    build_log = find_unique_file(artifact_root, "vlc-build.log")
    copy_file(build_log, vlc_root / "vlc-build.log")
    config_archive = find_unique_file(artifact_root, "vlc-generated-build-config.tar.gz")
    copy_file(config_archive, vlc_root / config_archive.name)
    copy_file(build_root / "SHA256SUMS", vlc_root / "BUILD-OUTPUT-SHA256SUMS.txt")
    contrib_notices = find_unique_file(artifact_root, "VLC-SOURCE-NOTICE-CANDIDATES.csv")
    copy_file(contrib_notices, vlc_root / contrib_notices.name)
    notices_dir = find_unique_dir(artifact_root, "vlc-source-notices")
    shutil.copytree(notices_dir, vlc_root / "vlc-source-notices", symlinks=False)

    return revision, len(build_manifest), sum(
        1 for path in (runtime / "plugins").rglob("*.dll") if path.is_file()
    )


def read_msix_identity(
    artifact_root: Path,
    expected_ffmpeg_run: str,
    expected_vlc_run: str,
    expected_source_commit: str,
) -> tuple[Path, str, Path, Path, Path, Path]:
    msix = find_unique_file(artifact_root, MSIX_NAME)
    verification = find_unique_file(artifact_root, "MSIX-RUNTIME-VERIFICATION.txt")
    validation_only = find_unique_file(artifact_root, "VALIDATION-ONLY.txt")
    file_inventory = find_unique_file(
        artifact_root, "MSIX-PACKAGE-FILE-INVENTORY.csv"
    )
    component_inventory = find_unique_file(
        artifact_root, "MSIX-COMPONENT-INVENTORY.json"
    )
    report = verification.read_text(encoding="utf-8")
    actual_msix_hash = sha256(msix)
    if f"MSIX SHA-256: {actual_msix_hash}" not in report:
        raise RuntimeError("MSIX hash does not match the recorded verification report.")
    if f"FFmpeg source workflow run: {expected_ffmpeg_run}" not in report:
        raise RuntimeError("The MSIX verification report references a different FFmpeg run.")
    if f"VLC source workflow run: {expected_vlc_run}" not in report:
        raise RuntimeError("The MSIX verification report references a different VLC run.")
    if "FFmpeg license file hash-verified: 1" not in report:
        raise RuntimeError(
            "The MSIX verification report does not verify the FFmpeg license."
        )
    if "FFmpeg notice-candidate files hash-verified: " not in report:
        raise RuntimeError(
            "The MSIX verification report does not verify FFmpeg notice candidates."
        )
    if "VLC notice-candidate files hash-verified: " not in report:
        raise RuntimeError(
            "The MSIX verification report does not verify the VLC notice candidates."
        )
    if "validation" not in validation_only.read_text(encoding="utf-8").lower():
        raise RuntimeError("The MSIX artifact is not explicitly marked validation-only.")
    verify_package_inventory(
        msix,
        file_inventory,
        component_inventory,
        actual_msix_hash,
        expected_ffmpeg_run,
        expected_vlc_run,
        expected_source_commit,
    )
    return (
        msix,
        actual_msix_hash,
        verification,
        validation_only,
        file_inventory,
        component_inventory,
    )


def verify_package_inventory(
    msix: Path,
    file_inventory: Path,
    component_inventory: Path,
    expected_msix_hash: str,
    expected_ffmpeg_run: str,
    expected_vlc_run: str,
    expected_source_commit: str,
) -> None:
    try:
        component_data = json.loads(component_inventory.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"MSIX component inventory is invalid: {error}") from error
    if not isinstance(component_data, dict):
        raise RuntimeError("MSIX component inventory must contain a JSON object.")
    msix_data = component_data.get("msix", {})
    inventory_data = component_data.get("inventory", {})
    if not isinstance(msix_data, dict):
        raise RuntimeError("MSIX component inventory has an invalid package record.")
    if not isinstance(inventory_data, dict):
        raise RuntimeError("MSIX component inventory has an invalid file inventory record.")
    if (
        msix_data.get("sha256") != expected_msix_hash
        or msix_data.get("file") != msix.name
    ):
        raise RuntimeError("MSIX component inventory does not identify this exact package.")

    with file_inventory.open(newline="", encoding="utf-8-sig") as source:
        rows = list(csv.DictReader(source))
    if inventory_data.get("csv_sha256") != sha256(file_inventory):
        raise RuntimeError("MSIX package file inventory checksum does not match its metadata.")
    build_metadata = component_data.get("build_component_metadata", {})
    if not isinstance(build_metadata, dict):
        raise RuntimeError("MSIX component inventory has invalid build metadata.")
    source_runs = build_metadata.get("source_workflow_runs", {})
    if not isinstance(source_runs, dict):
        raise RuntimeError("MSIX component inventory has invalid source run metadata.")
    if (
        source_runs.get("ffmpeg") != expected_ffmpeg_run
        or source_runs.get("vlc") != expected_vlc_run
        or build_metadata.get("source_commit") != expected_source_commit
    ):
        raise RuntimeError(
            "MSIX component inventory references different source workflow runs "
            "or a different application commit."
        )
    paths = [row.get("package_path", "") for row in rows]
    if not paths or len(paths) != len(set(paths)):
        raise RuntimeError("MSIX package file inventory is empty or has duplicate paths.")
    if len(paths) != msix_data.get("package_file_count"):
        raise RuntimeError("MSIX package file inventory count does not match its metadata.")

    with zipfile.ZipFile(msix) as package:
        expected_paths = {
            info.filename for info in package.infolist() if not info.is_dir()
        }
        if set(paths) != expected_paths:
            missing = sorted(expected_paths - set(paths))
            unexpected = sorted(set(paths) - expected_paths)
            raise RuntimeError(
                "MSIX file inventory does not cover the exact package contents. "
                f"Missing: {missing[:10]}; unexpected: {unexpected[:10]}."
            )
        for row in rows:
            name = row["package_path"]
            if row.get("sha256") != sha256_zip_member(package, name):
                raise RuntimeError(f"MSIX package file inventory hash mismatch: {name}")
            try:
                size = int(row["size_bytes"])
            except (TypeError, ValueError) as error:
                raise RuntimeError(f"Invalid file size in MSIX inventory: {name}") from error
            if size != package.getinfo(name).file_size:
                raise RuntimeError(f"MSIX package file inventory size mismatch: {name}")


def sha256_zip_member(archive: zipfile.ZipFile, member: str) -> str:
    digest = hashlib.sha256()
    with archive.open(member) as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_candidate_readme(
    path: Path,
    *,
    ffmpeg_run: str,
    vlc_run: str,
    msix_run: str,
    source_commit: str,
    ffmpeg_builder_commit: str,
    ffmpeg_revision: str,
    ffmpeg_recipe_revision: str,
    vlc_builder_commit: str,
    vlc_revision: str,
    msix_hash: str,
    ffmpeg_cache_count: int,
    ffmpeg_notice_count: int,
    ffmpeg_manifest_count: int,
    vlc_manifest_count: int,
    vlc_plugin_count: int,
    ffmpeg_artifact_digest: str,
    vlc_artifact_digest: str,
    msix_artifact_digest: str,
) -> None:
    path.write_text(
        f"""KielPlay {VERSION} corresponding-source candidate

STATUS: UNPUBLISHED VALIDATION CANDIDATE. NOT A PUBLIC SOURCE OFFER OR RELEASE.
The MSIX associated with this candidate is validation-only and must not be
distributed or submitted to the Store.

This archive collects the KielPlay source snapshot and build materials from
the exact FFmpeg and VLC source-build artifacts used by the validation MSIX.
The build manifests were verified, and the MSIX verification report records
matching FFmpeg and VLC workflow run IDs and the MSIX SHA-256 below.

KielPlay source commit: {source_commit}
FFmpeg source workflow run: {ffmpeg_run}
FFmpeg builder repository commit: {ffmpeg_builder_commit}
FFmpeg builder repository source revision: {ffmpeg_recipe_revision}
FFmpeg source commit: {ffmpeg_revision}
FFmpeg source cache objects retained: {ffmpeg_cache_count}
FFmpeg source notice candidates included: {ffmpeg_notice_count}
FFmpeg build manifest entries verified: {ffmpeg_manifest_count}
FFmpeg workflow artifact digest: {ffmpeg_artifact_digest}
VLC source workflow run: {vlc_run}
VLC builder repository commit: {vlc_builder_commit}
VLC source commit: {vlc_revision}
VLC build manifest entries verified: {vlc_manifest_count}
VLC plugin DLLs in source-built runtime: {vlc_plugin_count}
VLC workflow artifact digest: {vlc_artifact_digest}
Validation MSIX workflow run: {msix_run}
Validation MSIX SHA-256: {msix_hash}
Validation MSIX artifact digest: {msix_artifact_digest}

The package's current THIRD_PARTY_NOTICES.txt and source-offer draft explicitly
record unresolved license-notice applicability and source-closure review. The
included draft predates these source-build runs and is not an offer for this
candidate.
Although this candidate retains the source-build inputs and generated build
records, those records have not yet been independently reviewed to establish
complete applicable notices for every distributed component. Do not publish
this archive or use it as a completed corresponding-source offer until that
review and the exact-package release checks are complete.
The retained build-output manifests also reference runtime files intentionally
omitted from this source-only archive; those files were present and hashed in
the original build artifacts during candidate assembly.

FFmpeg build materials include the pinned recipe, downloaded source-cache
archives, FFmpeg source, generated configuration, crosstool-ng source and
inputs, build-environment records, and the extracted source notice candidates.
Duplicate non-hash aliases are stored once and recorded in
DOWNLOAD-CACHE-MAP.csv. To reuse the
downloaded inputs with the build recipe, copy the files from download-cache
into recipe/.cache/downloads and run the recipe's download.sh; it recreates
the stage aliases from the retained hash-named archives.

VLC build materials include the pinned VLC source, fetched contrib source
inputs, generated build configuration, build provenance and toolchain records,
and the collected candidate notice corpus. Both FFmpeg and VLC candidate
notice sets are over-inclusive and do not determine which notices apply.

This candidate has no public URL and no public-availability period. No source
offer is made by this archive.
""",
        encoding="utf-8",
    )


def create_deterministic_zip(source_root: Path, output_zip: Path) -> None:
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    if output_zip.exists():
        raise FileExistsError(f"Refusing to overwrite source candidate: {output_zip}")
    root_name = f"KielPlay-source-candidate-{VERSION}"
    with zipfile.ZipFile(
        output_zip,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=1,
        allowZip64=True,
    ) as archive:
        for source in sorted(path for path in source_root.rglob("*") if path.is_file()):
            relative = source.relative_to(source_root).as_posix()
            info = zipfile.ZipInfo(f"{root_name}/{relative}", date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            with source.open("rb") as input_file, archive.open(
                info, "w", force_zip64=True
            ) as output_file:
                shutil.copyfileobj(input_file, output_file, length=1024 * 1024)


def write_sha256(path: Path) -> str:
    digest = sha256(path)
    path.with_suffix(path.suffix + ".sha256").write_text(
        f"{digest}  {path.name}\n",
        encoding="utf-8",
    )
    return digest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ffmpeg-artifact-root", type=Path, required=True)
    parser.add_argument("--vlc-artifact-root", type=Path, required=True)
    parser.add_argument("--msix-artifact-root", type=Path, required=True)
    parser.add_argument("--app-source-archive", type=Path, required=True)
    parser.add_argument("--output-zip", type=Path, required=True)
    parser.add_argument("--ffmpeg-run-id", required=True)
    parser.add_argument("--vlc-run-id", required=True)
    parser.add_argument("--msix-run-id", required=True)
    parser.add_argument("--ffmpeg-builder-commit", required=True)
    parser.add_argument("--vlc-builder-commit", required=True)
    parser.add_argument("--app-source-commit", required=True)
    parser.add_argument("--ffmpeg-artifact-digest", required=True)
    parser.add_argument("--vlc-artifact-digest", required=True)
    parser.add_argument("--msix-artifact-digest", required=True)
    parser.add_argument("--ffmpeg-builder-source-archive", type=Path, required=True)
    parser.add_argument("--vlc-builder-source-archive", type=Path, required=True)
    args = parser.parse_args()

    for name in ("ffmpeg_builder_commit", "vlc_builder_commit", "app_source_commit"):
        if not re.fullmatch(r"[0-9a-f]{40}", getattr(args, name)):
            raise RuntimeError(f"Invalid commit ID for {name}.")
    if not args.app_source_archive.is_file():
        raise FileNotFoundError(f"KielPlay source archive is missing: {args.app_source_archive}")
    for name in ("ffmpeg_builder_source_archive", "vlc_builder_source_archive"):
        if not getattr(args, name).is_file():
            raise FileNotFoundError(f"Builder source archive is missing: {getattr(args, name)}")

    with tempfile.TemporaryDirectory(
        prefix="kielplay-source-candidate-",
        dir=args.output_zip.parent.resolve(),
    ) as temp_dir:
        candidate_root = Path(temp_dir) / f"KielPlay-source-candidate-{VERSION}"
        candidate_root.mkdir()
        source_root = candidate_root / "source"
        source_root.mkdir()
        copy_file(args.app_source_archive, source_root / args.app_source_archive.name)
        copy_from_source_archive(
            args.app_source_archive,
            "packaging/THIRD_PARTY_NOTICES.txt",
            source_root / "THIRD_PARTY_NOTICES.txt",
        )
        copy_from_source_archive(
            args.app_source_archive,
            "packaging/SOURCE-OFFER-DRAFT.txt",
            source_root / "SOURCE-OFFER-DRAFT.txt",
        )
        builders_root = candidate_root / "build-recipes"
        copy_file(
            args.ffmpeg_builder_source_archive,
            builders_root / args.ffmpeg_builder_source_archive.name,
        )
        copy_file(
            args.vlc_builder_source_archive,
            builders_root / args.vlc_builder_source_archive.name,
        )

        (
            ffmpeg_revision,
            cache_count,
            ffmpeg_manifest_count,
            ffmpeg_notice_count,
        ) = collect_ffmpeg(
            args.ffmpeg_artifact_root.resolve(strict=True), candidate_root
        )
        recipe_revision = find_unique_file(
            args.ffmpeg_artifact_root.resolve(strict=True), "RECIPE_REVISION"
        ).read_text(encoding="utf-8").strip()
        vlc_revision, vlc_manifest_count, vlc_plugin_count = collect_vlc(
            args.vlc_artifact_root.resolve(strict=True),
            candidate_root,
        )
        (
            msix,
            msix_hash,
            verification,
            validation_only,
            file_inventory,
            component_inventory,
        ) = read_msix_identity(
            args.msix_artifact_root.resolve(strict=True),
            args.ffmpeg_run_id,
            args.vlc_run_id,
            args.app_source_commit,
        )
        with zipfile.ZipFile(msix) as package:
            verify_ffmpeg_license(
                package,
                candidate_root / "build-inputs" / "ffmpeg" / "LICENSE.txt",
            )
            verify_notice_candidates(
                package,
                candidate_root
                / "build-inputs"
                / "ffmpeg"
                / "ffmpeg-source-notice-candidates",
                "licenses/FFmpeg-Source-Candidates/",
                "FFmpeg",
            )
            verify_notice_candidates(
                package,
                candidate_root
                / "build-inputs"
                / "vlc"
                / "vlc-source-notices",
                "licenses/VLC-Source-Candidates/",
                "VLC",
            )
        evidence = candidate_root / "evidence"
        copy_file(verification, evidence / verification.name)
        copy_file(validation_only, evidence / validation_only.name)
        copy_file(file_inventory, evidence / file_inventory.name)
        copy_file(component_inventory, evidence / component_inventory.name)
        write_candidate_readme(
            candidate_root / "CANDIDATE-STATUS.txt",
            ffmpeg_run=args.ffmpeg_run_id,
            vlc_run=args.vlc_run_id,
            msix_run=args.msix_run_id,
            source_commit=args.app_source_commit,
            ffmpeg_builder_commit=args.ffmpeg_builder_commit,
            ffmpeg_revision=ffmpeg_revision,
            ffmpeg_recipe_revision=recipe_revision,
            vlc_builder_commit=args.vlc_builder_commit,
            vlc_revision=vlc_revision,
            msix_hash=msix_hash,
            ffmpeg_cache_count=cache_count,
            ffmpeg_notice_count=ffmpeg_notice_count,
            ffmpeg_manifest_count=ffmpeg_manifest_count,
            vlc_manifest_count=vlc_manifest_count,
            vlc_plugin_count=vlc_plugin_count,
            ffmpeg_artifact_digest=args.ffmpeg_artifact_digest,
            vlc_artifact_digest=args.vlc_artifact_digest,
            msix_artifact_digest=args.msix_artifact_digest,
        )
        create_deterministic_zip(candidate_root, args.output_zip)

    digest = write_sha256(args.output_zip)
    print(
        f"Created unpublished validation candidate {args.output_zip} "
        f"(SHA-256 {digest}); the associated MSIX SHA-256 is {msix_hash}."
    )


if __name__ == "__main__":
    try:
        main()
    except (
        FileNotFoundError,
        FileExistsError,
        RuntimeError,
        zipfile.BadZipFile,
    ) as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
