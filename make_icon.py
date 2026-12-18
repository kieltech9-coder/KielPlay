from pathlib import Path

from PIL import Image, ImageDraw, ImageOps


def create_kiel_icon():
    base_dir = Path(__file__).resolve().parent
    source_path = base_dir / "kielplay.jpg"
    icon_path = base_dir / "icon.ico"
    with Image.open(source_path) as source:
        image = ImageOps.pad(
            source.convert("RGBA"),
            (512, 512),
            method=Image.Resampling.LANCZOS,
        )
    mask_size = 512 * 4
    mask = Image.new("L", (mask_size, mask_size), 0)
    ImageDraw.Draw(mask).ellipse(
        (4, 4, mask_size - 5, mask_size - 5),
        fill=255,
    )
    image.putalpha(mask.resize((512, 512), Image.Resampling.LANCZOS))
    image.save(
        icon_path,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Generated app icon from {source_path.name}: {icon_path}")


if __name__ == "__main__":
    create_kiel_icon()
