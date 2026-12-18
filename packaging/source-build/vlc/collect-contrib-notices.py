import argparse
import csv
import hashlib
import re
import tarfile
import zipfile
from pathlib import Path, PurePosixPath


NOTICE_NAME = re.compile(
    r"^(?:LICENSE|LICENCE|COPYING|NOTICE|COPYRIGHT|PATENTS)(?:$|[._ -].*)",
    re.IGNORECASE,
)
ARCHIVE_SUFFIXES = (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz", ".zip")


def safe_member_path(name: str) -> Path | None:
    normalized = PurePosixPath(name.replace("\\", "/"))
    if normalized.is_absolute() or ".." in normalized.parts:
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

    raise ValueError(f"Unsupported contrib source archive: {archive.name}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tarballs-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    tarballs_dir = args.tarballs_dir.resolve(strict=True)
    output_dir = args.output_dir.resolve()
    notices_dir = output_dir / "files"
    notices_dir.mkdir(parents=True, exist_ok=True)

    inputs = sorted(path for path in tarballs_dir.rglob("*") if path.is_file())
    archives = [
        path
        for path in inputs
        if path.name.lower().endswith(ARCHIVE_SUFFIXES)
    ]
    if not archives:
        raise FileNotFoundError(
            f"No supported contrib source archives found in {tarballs_dir}"
        )
    skipped_inputs = len(inputs) - len(archives)

    index_path = output_dir / "VLC-CONTRIB-NOTICE-CANDIDATES.csv"
    notice_count = 0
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

        for archive in archives:
            archive_identity = archive.relative_to(tarballs_dir).as_posix()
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
                        archive.name,
                        member_name,
                        collected_path.as_posix(),
                        size,
                        digest.hexdigest(),
                    ]
                )
                notice_count += 1

    if notice_count == 0:
        raise RuntimeError(
            f"No license or notice files found in {len(archives)} contrib inputs"
        )

    (output_dir / "README.txt").write_text(
        "Candidate notice files extracted from the contrib source archives "
        "fetched by this VLC build.\n"
        f"Scanned source archives: {len(archives)}\n"
        f"Skipped loose contrib inputs: {skipped_inputs}\n"
        f"Collected files: {notice_count}\n"
        "This set is intentionally inclusive. Confirm the built runtime's "
        "module and dependency closure before treating it as the final "
        "applicable notice set.\n",
        encoding="utf-8",
    )
    print(
        f"Scanned {len(archives)} source archives; "
        f"skipped {skipped_inputs} loose inputs; "
        f"collected {notice_count} candidate notice files."
    )


if __name__ == "__main__":
    main()
