import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath


DEFAULT_PART_SIZE_BYTES = 1_900_000_000
COPY_CHUNK_SIZE = 4 * 1024 * 1024
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


def is_basename(name: str) -> bool:
    return (
        bool(name)
        and PurePosixPath(name).name == name
        and PureWindowsPath(name).name == name
    )


def split_archive(
    input_zip: Path,
    output_directory: Path,
    part_size_bytes: int = DEFAULT_PART_SIZE_BYTES,
) -> Path:
    input_zip = input_zip.resolve(strict=True)
    if not input_zip.is_file():
        raise ValueError(f"Source bundle is not a file: {input_zip}")
    if part_size_bytes <= 0:
        raise ValueError("Part size must be greater than zero.")

    output_directory.mkdir(parents=True, exist_ok=True)
    if any(output_directory.iterdir()):
        raise FileExistsError(
            f"Parts output directory must be empty: {output_directory}"
        )

    archive_digest = hashlib.sha256()
    archive_size = 0
    parts = []
    created_paths = []
    completed = False
    try:
        with input_zip.open("rb") as source:
            while True:
                first_chunk = source.read(min(COPY_CHUNK_SIZE, part_size_bytes))
                if not first_chunk:
                    break

                part_name = f"{input_zip.name}.part{len(parts) + 1:04d}"
                part_path = output_directory / part_name
                part_digest = hashlib.sha256()
                part_size = 0
                with part_path.open("xb") as destination:
                    created_paths.append(part_path)
                    chunk = first_chunk
                    while chunk:
                        destination.write(chunk)
                        part_digest.update(chunk)
                        archive_digest.update(chunk)
                        part_size += len(chunk)
                        archive_size += len(chunk)
                        if part_size == part_size_bytes:
                            break
                        chunk = source.read(
                            min(COPY_CHUNK_SIZE, part_size_bytes - part_size)
                        )

                parts.append(
                    {
                        "name": part_name,
                        "size_bytes": part_size,
                        "sha256": part_digest.hexdigest(),
                    }
                )

        if not parts:
            part_name = f"{input_zip.name}.part0001"
            part_path = output_directory / part_name
            part_path.touch(exist_ok=False)
            created_paths.append(part_path)
            parts.append(
                {
                    "name": part_name,
                    "size_bytes": 0,
                    "sha256": hashlib.sha256().hexdigest(),
                }
            )

        manifest = {
            "schema_version": 1,
            "archive": {
                "name": input_zip.name,
                "size_bytes": archive_size,
                "sha256": archive_digest.hexdigest(),
            },
            "parts": parts,
        }
        manifest_path = output_directory / f"{input_zip.name}.parts.json"
        with manifest_path.open("x", encoding="utf-8") as manifest_file:
            json.dump(manifest, manifest_file, indent=2)
            manifest_file.write("\n")
        created_paths.append(manifest_path)

        instructions_path = output_directory / "REASSEMBLE.txt"
        with instructions_path.open("x", encoding="utf-8") as instructions:
            instructions.write(
                "Keep all .part files and this manifest together. Reassemble and "
                "verify the source archive with:\n\n"
                f"python split_source_bundle.py join --manifest "
                f"{manifest_path.name} --output-zip {input_zip.name}\n\n"
                "The join command checks each part and the complete archive "
                "against the SHA-256 values in the manifest.\n"
            )
        created_paths.append(instructions_path)
        completed = True
    finally:
        if not completed:
            for path in created_paths:
                path.unlink(missing_ok=True)

    print(
        f"Split {input_zip.name} ({archive_size} bytes, "
        f"SHA-256 {archive_digest.hexdigest()}) into {len(parts)} parts."
    )
    return manifest_path


def join_archive(manifest_path: Path, output_zip: Path) -> None:
    manifest_path = manifest_path.resolve(strict=True)
    output_zip = output_zip.resolve()
    with manifest_path.open(encoding="utf-8") as manifest_file:
        manifest = json.load(manifest_file)

    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise ValueError("Unsupported source bundle parts manifest version.")
    archive = manifest.get("archive")
    parts = manifest.get("parts")
    if not isinstance(archive, dict) or not isinstance(parts, list) or not parts:
        raise ValueError("Invalid source bundle parts manifest.")
    archive_name = archive.get("name")
    archive_size = archive.get("size_bytes")
    archive_hash = archive.get("sha256")
    if (
        not isinstance(archive_name, str)
        or not is_basename(archive_name)
        or not isinstance(archive_size, int)
        or isinstance(archive_size, bool)
        or archive_size < 0
        or not isinstance(archive_hash, str)
        or not SHA256_PATTERN.fullmatch(archive_hash)
    ):
        raise ValueError("Invalid archive details in source bundle manifest.")
    if output_zip.exists():
        raise FileExistsError(f"Output archive already exists: {output_zip}")

    output_zip.parent.mkdir(parents=True, exist_ok=True)
    output_digest = hashlib.sha256()
    output_size = 0
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{output_zip.name}.",
            suffix=".tmp",
            dir=output_zip.parent,
            delete=False,
        ) as destination:
            temporary_path = Path(destination.name)
            for part in parts:
                if not isinstance(part, dict):
                    raise ValueError("Invalid part entry in source bundle manifest.")
                part_name = part.get("name")
                part_size = part.get("size_bytes")
                part_hash = part.get("sha256")
                if (
                    not isinstance(part_name, str)
                    or not is_basename(part_name)
                    or not isinstance(part_size, int)
                    or isinstance(part_size, bool)
                    or part_size < 0
                    or not isinstance(part_hash, str)
                    or not SHA256_PATTERN.fullmatch(part_hash)
                ):
                    raise ValueError("Invalid part details in source bundle manifest.")

                part_path = manifest_path.parent / part_name
                actual_part_size = 0
                part_digest = hashlib.sha256()
                with part_path.open("rb") as source:
                    while chunk := source.read(COPY_CHUNK_SIZE):
                        destination.write(chunk)
                        part_digest.update(chunk)
                        output_digest.update(chunk)
                        actual_part_size += len(chunk)
                        output_size += len(chunk)
                if actual_part_size != part_size:
                    raise ValueError(f"Part size mismatch: {part_name}")
                if part_digest.hexdigest() != part_hash:
                    raise ValueError(f"Part SHA-256 mismatch: {part_name}")

        if output_size != archive_size:
            raise ValueError(
                "Reassembled source archive size does not match the manifest."
            )
        if output_digest.hexdigest() != archive_hash:
            raise ValueError(
                "Reassembled source archive SHA-256 does not match the manifest."
            )
        os.replace(temporary_path, output_zip)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    print(f"Reassembled and verified {output_zip}.")


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    split_parser = commands.add_parser("split")
    split_parser.add_argument("--input-zip", type=Path, required=True)
    split_parser.add_argument("--output-directory", type=Path, required=True)
    split_parser.add_argument(
        "--part-size-bytes",
        type=int,
        default=DEFAULT_PART_SIZE_BYTES,
    )
    join_parser = commands.add_parser("join")
    join_parser.add_argument("--manifest", type=Path, required=True)
    join_parser.add_argument("--output-zip", type=Path, required=True)
    args = parser.parse_args()

    if args.command == "split":
        split_archive(args.input_zip, args.output_directory, args.part_size_bytes)
    else:
        join_archive(args.manifest, args.output_zip)


if __name__ == "__main__":
    main()
