import argparse
from pathlib import Path

from PIL import Image, ImageOps


def create_asset(source: Path, destination: Path, size: int) -> None:
    with Image.open(source) as image:
        image = ImageOps.fit(
            image.convert("RGBA"),
            (size, size),
            method=Image.Resampling.LANCZOS,
        )
        image.save(destination, format="PNG")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    args.output.mkdir(parents=True, exist_ok=True)
    for filename, size in (
        ("StoreLogo.png", 50),
        ("Square44x44Logo.png", 44),
        ("Square150x150Logo.png", 150),
    ):
        create_asset(args.source, args.output / filename, size)


if __name__ == "__main__":
    main()
