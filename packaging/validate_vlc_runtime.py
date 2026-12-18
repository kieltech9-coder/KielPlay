import argparse
import os
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-dir", type=Path, required=True)
    args = parser.parse_args()

    runtime = args.runtime_dir.resolve()
    library = runtime / "libvlc.dll"
    plugins = runtime / "plugins"
    if not library.is_file() or not (runtime / "libvlccore.dll").is_file():
        raise FileNotFoundError(f"Incomplete VLC runtime: {runtime}")
    if not plugins.is_dir():
        raise FileNotFoundError(f"VLC plugins directory is missing: {plugins}")

    os.environ["PYTHON_VLC_LIB_PATH"] = str(library)
    os.environ["PYTHON_VLC_MODULE_PATH"] = str(runtime)
    os.environ["VLC_PLUGIN_PATH"] = str(plugins)

    import vlc

    instance = vlc.Instance("--no-osd")
    if instance is None:
        raise RuntimeError(f"VLC could not initialize from {runtime}.")
    instance.release()
    print(f"Validated VLC runtime at {runtime}.")


if __name__ == "__main__":
    main()
