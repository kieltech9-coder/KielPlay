import argparse
import hashlib
import json
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from packaging.requirements import Requirement


LICENSE_MARKERS = ("license", "copying", "notice")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def requirement_names(requirements_path: Path) -> list[str]:
    names = []
    for line in requirements_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        requirement = Requirement(line)
        names.append(requirement.name)
    return names


def package_record(name: str) -> dict:
    try:
        installed = distribution(name)
    except PackageNotFoundError as error:
        raise RuntimeError(
            f"Required Python distribution is not installed: {name}"
        ) from error

    license_files = []
    for package_file in installed.files or ():
        filename = Path(package_file).name.lower()
        if not any(marker in filename for marker in LICENSE_MARKERS):
            continue
        source = Path(installed.locate_file(package_file))
        if source.is_file():
            license_files.append({
                "path": str(package_file).replace("\\", "/"),
                "sha256": sha256_file(source),
            })

    return {
        "name": installed.metadata["Name"],
        "version": installed.version,
        "license_expression": installed.metadata.get("License-Expression", ""),
        "license_metadata": installed.metadata.get("License", ""),
        "license_classifiers": [
            value
            for value in (installed.metadata.get_all("Classifier") or ())
            if value.startswith("License ::")
        ],
        "license_files": sorted(
            license_files,
            key=lambda item: item["path"],
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requirements", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    requirements_path = args.requirements.resolve(strict=True)
    packages = [
        package_record(name)
        for name in requirement_names(requirements_path)
    ]
    inventory = {
        "schema_version": 1,
        "requirements_file": requirements_path.name,
        "requirements_sha256": sha256_file(requirements_path),
        "python_packages": packages,
        "status": (
            "Technical inventory of the pinned Python distributions. "
            "The exact final MSIX and corresponding source materials require "
            "separate release verification."
        ),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(inventory, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        f"Wrote third-party inventory for {len(packages)} Python packages "
        f"to {args.output}."
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        print(error, file=__import__("sys").stderr)
        raise SystemExit(1) from error
