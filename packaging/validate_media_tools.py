import argparse
import re
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ffmpeg", type=Path, required=True)
    parser.add_argument("--ffprobe", type=Path, required=True)
    parser.add_argument("--project-root", type=Path, required=True)
    args = parser.parse_args()

    sys.path.insert(0, str(args.project_root.resolve()))
    import kielplay_services

    checks = (
        (args.ffmpeg, ["-bsfs"], r"(?m)^\s*ffmpeg version ([^\s]+)"),
        (args.ffprobe, ["-version"], r"(?m)^\s*ffprobe version ([^\s]+)"),
    )
    versions = []
    for executable, arguments, pattern in checks:
        result = kielplay_services.run_media_tool(
            [str(executable), *arguments],
            timeout=10,
        )
        output = (result.stdout or "") + (result.stderr or "")
        match = re.search(pattern, output)
        if result.returncode != 0 or match is None:
            print(output[:2000], file=sys.stderr)
            raise RuntimeError(f"Media tool failed validation: {executable}")
        versions.append(match.group(1))

    if versions[0] != versions[1]:
        raise RuntimeError(
            f"FFmpeg ({versions[0]}) and ffprobe ({versions[1]}) versions differ."
        )
    print(f"Validated matching FFmpeg/ffprobe version {versions[0]}.")


if __name__ == "__main__":
    main()
