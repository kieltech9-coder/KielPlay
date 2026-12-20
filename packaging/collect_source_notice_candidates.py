import argparse
import csv
import hashlib
import re
import tarfile
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath


NOTICE_NAME = re.compile(
    r"(?:^|[._ -])"
    r"(?:LICENSES?|LICENCES?|LICENSING|COPYING|NOTICE|COPYRIGHT|PATENTS?|UNLICENSE|LEGAL)"
    r"(?:$|[._ -]|\d)",
    re.IGNORECASE,
)
ARCHIVE_SUFFIXES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".zip")
HASHED_TAR_XZ = re.compile(r"_[0-9a-f]{64}\.tar\.xz$", re.IGNORECASE)


def safe_member_path(name: str) -> Path | None:
    normalized_name = name.replace("\\", "/")
    normalized = PurePosixPath(normalized_name)
    windows_path = PureWindowsPath(normalized_name)
    if (
        normalized.is_absolute()
        or windows_path.is_absolute()
        or windows_path.drive
        or ".." in normalized.parts
    ):
        return None
    parts = [part for part in normalized.parts if part not in ("", ".")]
    if not parts:
        return None
    return Path(*parts)


def archive_members(archive: Path):
    try:
        with tarfile.open(archive, mode="r:*") as source:
            for member in source:
                if member.isfile():
                    yield member.name, member.size, source.extractfile(member)
        return
    except tarfile.ReadError:
        pass

    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as source:
            for member in source.infolist():
                if not member.is_dir():
                    yield member.filename, member.file_size, source.open(member)
        return

    raise ValueError(f"Unsupported source archive: {archive.name}")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def collect_notice_candidates(
    archives_dir: Path,
    output_dir: Path,
    component: str,
    additional_archives: tuple[Path, ...] = (),
) -> int:
    archives_dir = archives_dir.resolve(strict=True)
    output_dir = output_dir.resolve()
    files_dir = output_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    inputs = sorted(path for path in archives_dir.rglob("*") if path.is_file())
    supported = [
        path for path in inputs if path.name.lower().endswith(ARCHIVE_SUFFIXES)
    ]
    skipped_inputs = len(inputs) - len(supported)
    supported.sort(
        key=lambda path: (
            0 if HASHED_TAR_XZ.search(path.name) else 1,
            path.as_posix(),
        )
    )
    archives = [
        (path, path.relative_to(archives_dir).as_posix()) for path in supported
    ]
    for path in additional_archives:
        resolved = path.resolve(strict=True)
        if (
            not resolved.is_file()
            or not resolved.name.lower().endswith(ARCHIVE_SUFFIXES)
        ):
            raise ValueError(f"Unsupported additional source archive: {path}")
        archives.append((resolved, f"additional/{resolved.name}"))
    if not archives:
        raise FileNotFoundError(
            f"No supported source archives found in {archives_dir}"
        )
    component_title = component.upper()
    index_name = (
        "VLC-SOURCE-NOTICE-CANDIDATES.csv"
        if component == "vlc"
        else "FFMPEG-SOURCE-NOTICE-CANDIDATES.csv"
    )

    index_path = output_dir / index_name
    notice_count = 0
    duplicate_archives = 0
    seen_archive_hashes = set()
    with index_path.open("w", newline="", encoding="utf-8") as index_file:
        writer = csv.writer(index_file)
        writer.writerow(
            [
                "source_archive",
                "archive_path",
                "collected_path",
                "size_bytes",
                "sha256",
            ]
        )

        for archive, archive_identity in archives:
            archive_hash = sha256_file(archive)
            if archive_hash in seen_archive_hashes:
                duplicate_archives += 1
                continue
            seen_archive_hashes.add(archive_hash)
            archive_key = hashlib.sha256(
                archive_identity.encode("utf-8")
            ).hexdigest()[:12]
            source_key = f"{archive.stem[:48]}-{archive_key}"
            for member_name, size, content in archive_members(archive):
                member_path = safe_member_path(member_name)
                if member_path is None or not NOTICE_NAME.match(member_path.name):
                    if content is not None:
                        content.close()
                    continue
                if content is None:
                    continue

                collected_path = Path("files") / source_key / member_path
                destination = output_dir / collected_path
                destination.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                with content, destination.open("wb") as target:
                    while chunk := content.read(1024 * 1024):
                        digest.update(chunk)
                        target.write(chunk)
                writer.writerow(
                    [
                        archive_identity,
                        member_name,
                        collected_path.as_posix(),
                        size,
                        digest.hexdigest(),
                    ]
                )
                notice_count += 1

    if notice_count == 0:
        raise RuntimeError(
            "No license or notice files found in "
            f"{len(seen_archive_hashes)} unique source archives"
        )

    (output_dir / "README.txt").write_text(
        f"Candidate notice files extracted from source archives retained by "
        f"this {component_title} build.\n"
        f"Scanned unique source archives: {len(seen_archive_hashes)}\n"
        f"Additional source archives: {len(additional_archives)}\n"
        f"Duplicate archive contents skipped: {duplicate_archives}\n"
        f"Unsupported input files skipped: {skipped_inputs}\n"
        f"Collected files: {notice_count}\n"
        "This set is intentionally inclusive. Confirm the built runtime's "
        "module and dependency closure before treating it as the final "
        "applicable notice set.\n",
        encoding="utf-8",
    )
    print(
        f"Scanned {len(seen_archive_hashes)} unique "
        f"{component_title} source archives; "
        f"skipped {duplicate_archives} duplicate archives and "
        f"{skipped_inputs} unsupported inputs; "
        f"collected {notice_count} candidate notice files."
    )
    return notice_count


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archives-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--component", choices=("ffmpeg", "vlc"), required=True)
    parser.add_argument(
        "--additional-archive",
        action="append",
        type=Path,
        default=[],
    )
    args = parser.parse_args()
    collect_notice_candidates(
        args.archives_dir,
        args.output_dir,
        args.component,
        tuple(args.additional_archive),
    )


if __name__ == "__main__":
    main()
