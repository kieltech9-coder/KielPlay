import argparse
import re
import shutil
from importlib.metadata import distribution
from pathlib import Path


PACKAGES = (
    "PySide6",
    "PySide6_Addons",
    "PySide6_Essentials",
    "PySide6_Pdf",
    "PySide6_WebEngine",
    "shiboken6",
    "Pillow",
    "requests",
    "certifi",
    "charset-normalizer",
    "idna",
    "urllib3",
    "yt-dlp",
    "yt-dlp-ejs",
    "brotli",
    "pycryptodomex",
    "websockets",
    "python-vlc",
    "mutagen",
    "PyInstaller",
)
LICENSE_FILE_MARKERS = ("license", "copying", "notice")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    copied = 0
    for package in PACKAGES:
        installed = distribution(package)
        package_name = re.sub(r"[^A-Za-z0-9._-]+", "_", installed.metadata["Name"])
        package_directory = args.output / f"{package_name}-{installed.version}"
        package_files = installed.files or ()
        license_files = [
            installed.locate_file(file)
            for file in package_files
            if any(marker in Path(file).name.lower() for marker in LICENSE_FILE_MARKERS)
        ]
        existing_files = [Path(file) for file in license_files if Path(file).is_file()]
        if not existing_files:
            raise RuntimeError(f"No license/notice files found for {package_name}.")

        package_directory.mkdir(parents=True, exist_ok=True)
        for source in existing_files:
            shutil.copy2(source, package_directory / source.name)
            copied += 1

    print(f"Copied {copied} Python dependency license/notice files to {args.output}.")


if __name__ == "__main__":
    main()
