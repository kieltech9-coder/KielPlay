import argparse
import re
import struct
import subprocess
import sys
from pathlib import Path


QT_MODULE_IMPORTS = {
    "qtcore.pyd": "qt6core.dll",
    "qtgui.pyd": "qt6gui.dll",
    "qtnetwork.pyd": "qt6network.dll",
    "qtwidgets.pyd": "qt6widgets.dll",
    "qtmultimedia.pyd": "qt6multimedia.dll",
    "qtmultimediawidgets.pyd": "qt6multimediawidgets.dll",
}
SHIBOKEN_IMPORTS = {
    "shiboken.pyd": "shiboken6.abi3.dll",
}
PYSIDE_BINDING_DLLS = {
    "pyside6.abi3.dll",
    "shiboken6.abi3.dll",
}
QT_MULTIMEDIA_FFMPEG_IMPORTS = {
    "avcodec-63.dll",
    "avformat-63.dll",
    "avutil-61.dll",
    "swresample-7.dll",
    "swscale-10.dll",
}


def _read_c_string(data: bytes, offset: int) -> str:
    end = data.find(b"\0", offset)
    if end < 0:
        raise RuntimeError("The PE import table contains an unterminated name.")
    return data[offset:end].decode("ascii").lower()


def pe_imports(path: Path) -> set[str]:
    data = path.read_bytes()
    if data[:2] != b"MZ" or len(data) < 0x40:
        raise RuntimeError(f"Not a valid PE file: {path}")
    pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe_offset : pe_offset + 4] != b"PE\0\0":
        raise RuntimeError(f"Invalid PE signature: {path}")
    section_count = struct.unpack_from("<H", data, pe_offset + 6)[0]
    optional_size = struct.unpack_from("<H", data, pe_offset + 20)[0]
    optional_offset = pe_offset + 24
    magic = struct.unpack_from("<H", data, optional_offset)[0]
    if magic == 0x20B:
        directory_offset = optional_offset + 112
    elif magic == 0x10B:
        directory_offset = optional_offset + 96
    else:
        raise RuntimeError(f"Unsupported PE optional-header format: {path}")
    import_rva = struct.unpack_from("<I", data, directory_offset + 8)[0]
    section_offset = optional_offset + optional_size
    sections = []
    for index in range(section_count):
        offset = section_offset + index * 40
        virtual_size, virtual_address, raw_size, raw_offset = struct.unpack_from(
            "<IIII", data, offset + 8
        )
        sections.append((virtual_address, max(virtual_size, raw_size), raw_offset))

    def rva_to_offset(rva: int) -> int:
        for address, size, raw_offset in sections:
            if address <= rva < address + size:
                file_offset = raw_offset + rva - address
                if file_offset >= len(data):
                    break
                return file_offset
        raise RuntimeError(f"PE RVA is outside its sections in {path}")

    if import_rva == 0:
        return set()
    imports = set()
    descriptor_offset = rva_to_offset(import_rva)
    while descriptor_offset + 20 <= len(data):
        original_thunk, timestamp, forwarder, name_rva, first_thunk = (
            struct.unpack_from("<IIIII", data, descriptor_offset)
        )
        if not (original_thunk or timestamp or forwarder or name_rva or first_thunk):
            return imports
        imports.add(_read_c_string(data, rva_to_offset(name_rva)))
        descriptor_offset += 20
    raise RuntimeError(f"Unterminated PE import table in {path}")


def validate_qt_dynamic_linking(package_root: Path) -> dict[str, set[str]]:
    files = [path for path in package_root.rglob("*") if path.is_file()]
    by_name = {}
    for path in files:
        by_name.setdefault(path.name.lower(), []).append(path)
    checked_imports = {}
    for module_name, required_dll in QT_MODULE_IMPORTS.items():
        modules = by_name.get(module_name, [])
        if len(modules) != 1:
            raise RuntimeError(
                f"Expected exactly one packaged {module_name}; found {len(modules)}."
            )

    qt_extensions = [
        path
        for path in files
        if path.suffix.lower() == ".pyd"
        and path.stem.lower().startswith("qt")
    ]
    unexpected_extensions = {
        path.name.lower() for path in qt_extensions
    } - set(QT_MODULE_IMPORTS)
    if unexpected_extensions:
        raise RuntimeError(
            "The package contains Qt modules outside the reviewed application "
            f"module set: {sorted(unexpected_extensions)}."
        )
    for module in qt_extensions:
        module_name = module.name.lower()
        required_dll = f"qt6{module.stem[2:]}.dll".lower()
        imports = pe_imports(module)
        if required_dll not in imports:
            raise RuntimeError(
                f"{module} does not dynamically import {required_dll}."
            )
        missing_bindings = PYSIDE_BINDING_DLLS - imports
        if missing_bindings:
            raise RuntimeError(
                f"{module} does not dynamically import the PySide/Shiboken "
                f"binding libraries: {sorted(missing_bindings)}."
            )
        if required_dll not in by_name:
            raise RuntimeError(
                f"The replaceable Qt shared library {required_dll} is missing."
            )
        missing_binding_files = PYSIDE_BINDING_DLLS - set(by_name)
        if missing_binding_files:
            raise RuntimeError(
                "The replaceable PySide/Shiboken shared libraries are missing: "
                f"{sorted(missing_binding_files)}."
            )
        checked_imports[module_name] = imports

    for module_name, required_dll in SHIBOKEN_IMPORTS.items():
        modules = by_name.get(module_name, [])
        if len(modules) != 1:
            raise RuntimeError(
                f"Expected exactly one packaged {module_name}; found {len(modules)}."
            )
        imports = pe_imports(modules[0])
        if required_dll not in imports or required_dll not in by_name:
            raise RuntimeError(
                f"{modules[0]} does not dynamically import the replaceable "
                f"Shiboken library {required_dll}."
            )
        checked_imports[module_name] = imports

    plugins = [
        path
        for path in by_name.get("ffmpegmediaplugin.dll", [])
        if "plugins" in {part.lower() for part in path.parts}
    ]
    if len(plugins) != 1:
        raise RuntimeError(
            "Expected exactly one Qt FFmpeg multimedia backend plugin."
        )
    plugin_imports = pe_imports(plugins[0])
    missing = QT_MULTIMEDIA_FFMPEG_IMPORTS - plugin_imports
    if missing:
        raise RuntimeError(
            "The Qt multimedia backend is not dynamically linked to the "
            f"expected FFmpeg libraries: {sorted(missing)}."
        )
    missing_files = QT_MULTIMEDIA_FFMPEG_IMPORTS - set(by_name)
    if missing_files:
        raise RuntimeError(
            "Qt Multimedia FFmpeg shared libraries are missing: "
            f"{sorted(missing_files)}."
        )
    checked_imports["ffmpegmediaplugin.dll"] = plugin_imports
    return checked_imports


def validate_ffmpeg_build(
    ffmpeg_bin: Path,
    ffmpeg_license: Path,
    *,
    wine: bool = False,
) -> tuple[str, set[str]]:
    ffmpeg = ffmpeg_bin / "ffmpeg.exe"
    ffprobe = ffmpeg_bin / "ffprobe.exe"
    for executable in (ffmpeg, ffprobe):
        if not executable.is_file():
            raise FileNotFoundError(f"Required FFmpeg executable is missing: {executable}")
    license_text = ffmpeg_license.read_text(encoding="utf-8", errors="replace")
    if "lesser general public license" not in license_text.lower():
        raise RuntimeError("The supplied FFmpeg license is not an LGPL license.")
    configuration = []
    for executable in (ffmpeg, ffprobe):
        command = (
            ["wine", str(executable), "-buildconf"]
            if wine
            else [str(executable), "-buildconf"]
        )
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        output = result.stdout + result.stderr
        if result.returncode:
            raise RuntimeError(
                f"Could not inspect build configuration for {executable.name}: "
                f"{output.strip()}"
            )
        if re.search(r"--enable-(?:gpl|nonfree)(?:\s|$)", output):
            raise RuntimeError(
                f"{executable.name} enables a prohibited GPL or nonfree feature."
            )
        if "--enable-shared" not in output or "--disable-static" not in output:
            raise RuntimeError(
                f"{executable.name} is not built as shared-only FFmpeg."
            )
        configuration.append(output)
    library_names = {
        path.name.lower()
        for path in ffmpeg_bin.glob("*.dll")
        if path.is_file()
    }
    required = {
        name for name in library_names
        if name.startswith(("avcodec-", "avformat-", "avutil-"))
    }
    if not all(
        any(name.startswith(prefix) for name in required)
        for prefix in ("avcodec-", "avformat-", "avutil-")
    ):
        raise RuntimeError(
            "The FFmpeg build does not provide the required shared codec, "
            "format, and utility DLLs."
        )
    return "\n".join(configuration), library_names


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ffmpeg-bin", type=Path, required=True)
    parser.add_argument("--ffmpeg-license", type=Path, required=True)
    parser.add_argument("--qt-package-root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--wine",
        action="store_true",
        help="Run Windows FFmpeg executables through Wine.",
    )
    args = parser.parse_args()

    configuration, ffmpeg_dlls = validate_ffmpeg_build(
        args.ffmpeg_bin.resolve(strict=True),
        args.ffmpeg_license.resolve(strict=True),
        wine=args.wine,
    )
    summary = [
        "Proprietary-distribution build checks",
        "FFmpeg: LGPL license text, no --enable-gpl/nonfree, shared-only.",
        f"FFmpeg shared DLLs: {', '.join(sorted(ffmpeg_dlls))}",
    ]
    if args.qt_package_root is not None:
        imports = validate_qt_dynamic_linking(
            args.qt_package_root.resolve(strict=True)
        )
        summary.extend(
            [
                "Qt Multimedia modules and Qt FFmpeg backend: dynamic imports verified.",
                "PE import modules:",
            ]
        )
        summary.extend(
            f"{module}: {', '.join(sorted(names))}"
            for module, names in sorted(imports.items())
        )
    summary.append("FFmpeg build configurations:")
    summary.extend(configuration.splitlines())
    output = "\n".join(summary) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    print(output, end="")


if __name__ == "__main__":
    try:
        main()
    except (FileNotFoundError, OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
