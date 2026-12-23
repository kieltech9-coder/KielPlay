import csv
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from urllib.parse import quote
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PREPARE_SCRIPT = ROOT / "packaging" / "prepare_media_artifact.py"
VERIFY_SCRIPT = ROOT / "packaging" / "verify_msix_media.py"
INVENTORY_SCRIPT = ROOT / "packaging" / "create_msix_component_inventory.py"
COLLECT_SCRIPT = ROOT / "packaging" / "collect_source_notice_candidates.py"
BUILD_CHECKS_PATH = ROOT / "packaging" / "verify_proprietary_build.py"
BUILD_CHECKS_SPEC = importlib.util.spec_from_file_location(
    "verify_proprietary_build",
    BUILD_CHECKS_PATH,
)
BUILD_CHECKS = importlib.util.module_from_spec(BUILD_CHECKS_SPEC)
BUILD_CHECKS_SPEC.loader.exec_module(BUILD_CHECKS)


def write_build_manifest(root: Path) -> None:
    files = sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.name != "SHA256SUMS"
    )
    lines = [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  "
        f"./{path.relative_to(root).as_posix()}"
        for path in files
    ]
    (root / "SHA256SUMS").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )


class MediaArtifactPackagingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ffmpeg_artifact = (
            self.root / "ffmpeg-artifact" / "artifacts" / "ffmpeg-output"
        )
        ffmpeg_bin = self.ffmpeg_artifact / "bin"
        ffmpeg_bin.mkdir(parents=True)
        (ffmpeg_bin / "ffmpeg.exe").write_bytes(b"ffmpeg")
        (ffmpeg_bin / "ffprobe.exe").write_bytes(b"ffprobe")
        (ffmpeg_bin / "avcodec.dll").write_bytes(b"codec")
        (ffmpeg_bin / "unneeded.txt").write_text("not packaged", encoding="utf-8")
        (self.ffmpeg_artifact / "LICENSE.txt").write_text(
            "FFmpeg license",
            encoding="utf-8",
        )
        ffmpeg_source = self.ffmpeg_artifact / "build-materials" / "ffmpeg-source.tar.gz"
        ffmpeg_source.parent.mkdir(parents=True)
        ffmpeg_source_notice = self.root / "ffmpeg-source-license.txt"
        ffmpeg_source_notice.write_text("FFmpeg source license", encoding="utf-8")
        with tarfile.open(ffmpeg_source, "w:gz") as archive:
            archive.add(ffmpeg_source_notice, arcname="ffmpeg/COPYING.GPLv3")
        write_build_manifest(self.ffmpeg_artifact)
        ffmpeg_recipe = (
            self.ffmpeg_artifact.parents[1]
            / "packaging"
            / "source-build"
            / "ffmpeg-builds"
        )
        ffmpeg_cache = ffmpeg_recipe / ".cache" / "downloads"
        ffmpeg_cache.mkdir(parents=True)
        (ffmpeg_recipe / "RECIPE_REVISION").write_text(
            "a" * 40,
            encoding="utf-8",
        )
        source_notice = self.root / "source-notice.txt"
        source_notice.write_text("Dependency license", encoding="utf-8")
        ffmpeg_archive = ffmpeg_cache / f"10-test_{'e' * 64}.tar.xz"
        with tarfile.open(ffmpeg_archive, "w:xz") as archive:
            archive.add(source_notice, arcname="libsample/LICENSE")
            for unsafe_name in ("../escaped/LICENSE", "C:/escaped/LICENSE"):
                member = tarfile.TarInfo(unsafe_name)
                member.size = source_notice.stat().st_size
                with source_notice.open("rb") as content:
                    archive.addfile(member, content)

        self.vlc_artifact = self.root / "vlc-artifact"
        self.vlc_source_runtime = self.vlc_artifact / "vlc-runtime"
        plugin_dir = self.vlc_source_runtime / "plugins" / "audio"
        plugin_dir.mkdir(parents=True)
        (self.vlc_source_runtime / "libvlc.dll").write_bytes(b"libvlc")
        (self.vlc_source_runtime / "libvlccore.dll").write_bytes(b"libvlccore")
        (self.vlc_source_runtime / "COPYING.txt").write_text(
            "VLC license",
            encoding="utf-8",
        )
        (plugin_dir / "audio.dll").write_bytes(b"audio")
        localized_dir = self.vlc_source_runtime / "locale" / "ca@valencia" / "LC_MESSAGES"
        localized_dir.mkdir(parents=True)
        (localized_dir / "vlc.mo").write_bytes(b"localized catalog")
        self.vlc_notices = self.vlc_artifact / "vlc-source-notices"
        notice_files = self.vlc_notices / "files" / "sample"
        notice_files.mkdir(parents=True)
        (self.vlc_notices / "README.txt").write_text(
            "Overinclusive candidate notices",
            encoding="utf-8",
        )
        (self.vlc_notices / "VLC-SOURCE-NOTICE-CANDIDATES.csv").write_text(
            "source_archive,sha256\n",
            encoding="utf-8",
        )
        (notice_files / "LICENSE.txt").write_text(
            "Candidate license",
            encoding="utf-8",
        )
        write_build_manifest(self.vlc_artifact)

        self.ffmpeg_runtime = self.root / "staged-ffmpeg"
        self.ffmpeg_notices_runtime = self.root / "staged-ffmpeg-notices"
        self.vlc_runtime = self.root / "staged-vlc"
        self.vlc_notices_runtime = self.root / "staged-vlc-notices"
        self._run(
            sys.executable,
            "-B",
            str(PREPARE_SCRIPT),
            "--component",
            "ffmpeg",
            "--artifact-root",
            str(self.ffmpeg_artifact.parents[1]),
            "--output-dir",
            str(self.ffmpeg_runtime),
            "--notices-output-dir",
            str(self.ffmpeg_notices_runtime),
        )
        self._run(
            sys.executable,
            "-B",
            str(PREPARE_SCRIPT),
            "--component",
            "vlc",
            "--artifact-root",
            str(self.vlc_artifact),
            "--output-dir",
            str(self.vlc_runtime),
            "--notices-output-dir",
            str(self.vlc_notices_runtime),
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _run(self, *command: str, expected: int = 0) -> subprocess.CompletedProcess:
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(
            result.returncode,
            expected,
            msg=f"Command failed: {command}\n{result.stdout}\n{result.stderr}",
        )
        return result

    def _make_msix(
        self,
        path: Path,
        changed_ffmpeg_notice: bool = False,
        changed_vlc_plugin: bool = False,
        changed_vlc_notice: bool = False,
    ) -> None:
        with zipfile.ZipFile(path, "w") as archive:
            for file in (self.ffmpeg_runtime / "bin").iterdir():
                if file.is_file():
                    archive.write(file, file.name)
            archive.write(
                self.ffmpeg_runtime / "LICENSE.txt",
                "licenses/FFmpeg/LICENSE.txt",
            )
            for file in self.ffmpeg_notices_runtime.rglob("*"):
                if file.is_file():
                    data = file.read_bytes()
                    if changed_ffmpeg_notice and file.name == "LICENSE":
                        data = b"changed notice"
                    relative = file.relative_to(self.ffmpeg_notices_runtime).as_posix()
                    archive.writestr(
                        f"licenses/FFmpeg-Source-Candidates/{quote(relative, safe='/')}",
                        data,
                    )
        build_metadata = self.root / "build-components.json"
        build_metadata.write_text("{}", encoding="utf-8")
        self._run(
            sys.executable,
            "-B",
            str(INVENTORY_SCRIPT),
            "--msix",
            str(path),
            "--inventory-csv",
            str(self.root / "MSIX-PACKAGE-FILE-INVENTORY.csv"),
            "--component-json",
            str(self.root / "MSIX-COMPONENT-INVENTORY.json"),
            "--build-metadata-json",
            str(build_metadata),
            "--source-root",
            f"FFmpeg-runtime={self.ffmpeg_runtime / 'bin'}",
            "--source-root",
            f"FFmpeg-license={self.ffmpeg_runtime / 'LICENSE.txt'}",
            "--source-root",
            f"FFmpeg-notices={self.ffmpeg_notices_runtime}",
        )

    def test_build_inputs_are_staged_and_hash_verified_in_msix(self) -> None:
        staged_bin = self.ffmpeg_runtime / "bin"
        self.assertEqual(
            {path.name for path in staged_bin.iterdir()},
            {"ffmpeg.exe", "ffprobe.exe", "avcodec.dll"},
        )
        self.assertTrue((self.ffmpeg_runtime / "LICENSE.txt").is_file())
        self.assertTrue(
            any(
                path.name == "COPYING.GPLv3"
                for path in self.ffmpeg_notices_runtime.rglob("*")
            )
        )
        ffmpeg_notice_files = list(
            (self.ffmpeg_notices_runtime / "files").rglob("LICENSE")
        )
        self.assertEqual(len(ffmpeg_notice_files), 1)
        self.assertEqual(
            ffmpeg_notice_files[0].read_text(encoding="utf-8"),
            "Dependency license",
        )
        msix = self.root / "candidate.msix"
        self._make_msix(msix)
        evidence = self.root / "verification.txt"
        self._run(
            sys.executable,
            "-B",
            str(VERIFY_SCRIPT),
            "--msix",
            str(msix),
            "--ffmpeg-bin",
            str(staged_bin),
            "--ffmpeg-license",
            str(self.ffmpeg_runtime / "LICENSE.txt"),
            "--ffmpeg-notices",
            str(self.ffmpeg_notices_runtime),
            "--output",
            str(evidence),
            "--ffmpeg-run-id",
            "101",
        )
        report = evidence.read_text(encoding="utf-8")
        self.assertIn("FFmpeg runtime files hash-verified: 3", report)
        self.assertIn("FFmpeg license file hash-verified: 1", report)
        self.assertIn("FFmpeg notice-candidate files hash-verified: 4", report)
        self.assertIn("VLC runtime and notice-candidate files: not included", report)

    def test_component_inventory_hashes_package_and_matches_exact_inputs(self) -> None:
        msix = self.root / "inventory.msix"
        ffmpeg_input = self.root / "ffmpeg-input"
        ffmpeg_input.mkdir()
        (ffmpeg_input / "ffmpeg.exe").write_bytes(b"exact ffmpeg")
        metadata = self.root / "build-components.json"
        metadata.write_text(
            json.dumps(
                {
                    "versions": [
                        {"name": "FFmpeg", "version": "test-version"}
                    ]
                }
            ),
            encoding="utf-8",
        )
        with zipfile.ZipFile(msix, "w") as package:
            package.writestr("ffmpeg.exe", b"exact ffmpeg")
            package.writestr("generated.dat", b"generated content")

        inventory_csv = self.root / "MSIX-PACKAGE-FILE-INVENTORY.csv"
        component_json = self.root / "MSIX-COMPONENT-INVENTORY.json"
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(INVENTORY_SCRIPT),
                "--msix",
                str(msix),
                "--inventory-csv",
                str(inventory_csv),
                "--component-json",
                str(component_json),
                "--build-metadata-json",
                str(metadata),
                "--source-root",
                f"FFmpeg-runtime={ffmpeg_input}",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn(
            "files: 2; exact source/build-reference matches: 1; unmatched: 1",
            result.stdout,
        )
        self.assertIn("Component versions: FFmpeg=test-version", result.stdout)
        with inventory_csv.open(newline="", encoding="utf-8") as source:
            rows = {row["package_path"]: row for row in csv.DictReader(source)}
        self.assertEqual(
            set(rows),
            {"ffmpeg.exe", "generated.dat"},
        )
        self.assertEqual(rows["ffmpeg.exe"]["component_family"], "FFmpeg")
        self.assertIn(
            "FFmpeg-runtime:ffmpeg.exe",
            rows["ffmpeg.exe"]["exact_build_reference_matches"],
        )
        self.assertEqual(
            rows["generated.dat"]["exact_build_reference_matches"],
            "",
        )
        result_data = json.loads(component_json.read_text(encoding="utf-8"))
        self.assertEqual(
            result_data["msix"]["sha256"],
            hashlib.sha256(msix.read_bytes()).hexdigest(),
        )
        self.assertEqual(result_data["msix"]["package_file_count"], 2)
        self.assertEqual(
            result_data["inventory"]["files_without_exact_source_hash_match"],
            1,
        )

    def test_staging_rejects_build_manifest_mismatch(self) -> None:
        (self.ffmpeg_artifact / "bin" / "ffmpeg.exe").write_bytes(b"tampered")
        output = self.root / "rejected-ffmpeg"
        result = self._run(
            sys.executable,
            "-B",
            str(PREPARE_SCRIPT),
            "--component",
            "ffmpeg",
            "--artifact-root",
            str(self.ffmpeg_artifact.parents[1]),
            "--output-dir",
            str(output),
            "--notices-output-dir",
            str(self.root / "rejected-ffmpeg-notices"),
            expected=1,
        )
        self.assertIn("Build checksum mismatch", result.stderr)

    def test_msix_verification_rejects_vlc_runtime(self) -> None:
        msix = self.root / "with-vlc.msix"
        self._make_msix(msix)
        with zipfile.ZipFile(msix, "a") as archive:
            archive.writestr("vlc/libvlc.dll", b"prohibited runtime")
        result = self._run(
            sys.executable,
            "-B",
            str(VERIFY_SCRIPT),
            "--msix",
            str(msix),
            "--ffmpeg-bin",
            str(self.ffmpeg_runtime / "bin"),
            "--ffmpeg-license",
            str(self.ffmpeg_runtime / "LICENSE.txt"),
            "--ffmpeg-notices",
            str(self.ffmpeg_notices_runtime),
            "--output",
            str(self.root / "rejected.txt"),
            "--ffmpeg-run-id",
            "101",
            expected=1,
        )
        self.assertIn("must not contain VLC runtime", result.stderr)

    def test_msix_verification_rejects_vlc_notice_directory(self) -> None:
        msix = self.root / "with-vlc-notice.msix"
        self._make_msix(msix)
        with zipfile.ZipFile(msix, "a") as archive:
            archive.writestr(
                "licenses/VLC-Source-Candidates/README.txt",
                b"obsolete VLC notices",
            )
        result = self._run(
            sys.executable,
            "-B",
            str(VERIFY_SCRIPT),
            "--msix",
            str(msix),
            "--ffmpeg-bin",
            str(self.ffmpeg_runtime / "bin"),
            "--ffmpeg-license",
            str(self.ffmpeg_runtime / "LICENSE.txt"),
            "--ffmpeg-notices",
            str(self.ffmpeg_notices_runtime),
            "--output",
            str(self.root / "rejected-notices.txt"),
            "--ffmpeg-run-id",
            "101",
            expected=1,
        )
        self.assertIn("must not contain VLC runtime", result.stderr)

    def test_msix_verification_rejects_changed_ffmpeg_notice_candidate(self) -> None:
        msix = self.root / "tampered-ffmpeg-notices.msix"
        self._make_msix(msix, changed_ffmpeg_notice=True)
        result = self._run(
            sys.executable,
            "-B",
            str(VERIFY_SCRIPT),
            "--msix",
            str(msix),
            "--ffmpeg-bin",
            str(self.ffmpeg_runtime / "bin"),
            "--ffmpeg-license",
            str(self.ffmpeg_runtime / "LICENSE.txt"),
            "--ffmpeg-notices",
            str(self.ffmpeg_notices_runtime),
            "--output",
            str(self.root / "rejected-ffmpeg-notices.txt"),
            "--ffmpeg-run-id",
            "101",
            expected=1,
        )
        self.assertIn("FFmpeg notice-candidate file hash mismatch", result.stderr)

    def test_notice_collector_scans_additional_sources_and_aliases(self) -> None:
        archives = self.root / "vlc-source-inputs"
        archives.mkdir()
        dependency_archive = archives / "dependency.tar.gz"
        with tarfile.open(dependency_archive, "w:gz") as archive:
            data = b"dependency license"
            member = tarfile.TarInfo("dependency/LICENSE")
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        (archives / "dependency-alias.tar.gz").write_bytes(
            dependency_archive.read_bytes()
        )
        (archives / "d3d9.h").write_text(
            "/* GNU Lesser General Public\n"
            " * License, version 2.1\n"
            " */\n",
            encoding="utf-8",
        )
        (archives / "d3d11_1.h").write_text(
            "/* Autogenerated by WIDL - Do not edit */\n",
            encoding="utf-8",
        )
        (archives / "fetch-results.json").write_text(
            '{"status":"downloaded"}\n',
            encoding="utf-8",
        )

        vlc_source = self.root / "vlc-source.tar.gz"
        with tarfile.open(vlc_source, "w:gz") as archive:
            for name, data in (
                ("COPYING.LIB", b"root LGPL license"),
                ("vlc/COPYING.LIB", b"LGPL license"),
                ("vlc/COPYING3", b"GPLv3 license"),
                ("vlc/UNLICENSE", b"Unlicense"),
                ("vlc/docs/third_party/license-qt.txt", b"Qt license"),
            ):
                member = tarfile.TarInfo(name)
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))

        output = self.root / "vlc-source-notices"
        self._run(
            sys.executable,
            "-B",
            str(COLLECT_SCRIPT),
            "--archives-dir",
            str(archives),
            "--output-dir",
            str(output),
            "--component",
            "vlc",
            "--additional-archive",
            str(vlc_source),
        )
        index = (output / "VLC-SOURCE-NOTICE-CANDIDATES.csv").read_text(
            encoding="utf-8"
        )
        index_rows = list(csv.DictReader(index.splitlines()))
        readme = (output / "README.txt").read_text(encoding="utf-8")
        self.assertIn("additional/vlc-source.tar.gz", index)
        root_vlc_licenses = [
            row
            for row in index_rows
            if row["source_archive"] == "additional/vlc-source.tar.gz"
            and row["archive_path"] == "COPYING.LIB"
        ]
        self.assertEqual(len(root_vlc_licenses), 1)
        self.assertRegex(
            root_vlc_licenses[0]["collected_path"],
            r"^files/[0-9a-f]{16}/COPYING\.LIB$",
        )
        self.assertIn("Duplicate archive contents skipped: 1", readme)
        self.assertIn("Scanned unique source archives: 2", readme)
        self.assertIn("Loose inputs scanned: 3", readme)
        self.assertIn("Loose input notice candidates: 1", readme)
        self.assertIn("Loose inputs without recognized notice markers: 2", readme)
        self.assertEqual(
            {
                path.name
                for path in (output / "files").rglob("*")
                if path.is_file()
            },
            {
                "LICENSE",
                "COPYING.LIB",
                "COPYING3",
                "UNLICENSE",
                "license-qt.txt",
                "d3d9.h",
            },
        )

    def test_notice_collector_keeps_packaged_paths_short(self) -> None:
        archives = self.root / "long-source-inputs"
        archives.mkdir()
        source_archive = archives / f"{'a' * 48}.tar.gz"
        notice_path = f"source-root-{'x' * 80}/deep/path/NOTICE"
        with tarfile.open(source_archive, "w:gz") as archive:
            data = b"license notice"
            member = tarfile.TarInfo(notice_path)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))

        output = self.root / "short-source-notices"
        self._run(
            sys.executable,
            "-B",
            str(COLLECT_SCRIPT),
            "--archives-dir",
            str(archives),
            "--output-dir",
            str(output),
            "--component",
            "ffmpeg",
        )

        with (output / "FFMPEG-SOURCE-NOTICE-CANDIDATES.csv").open(
            newline="",
            encoding="utf-8",
        ) as index_file:
            row = next(csv.DictReader(index_file))
        package_path = (
            "licenses/FFmpeg-Source-Candidates/" + row["collected_path"]
        )
        self.assertLessEqual(len(package_path), 180)
        self.assertEqual(row["source_archive"], source_archive.name)
        self.assertEqual(
            (output / row["collected_path"]).read_bytes(),
            b"license notice",
        )


class ProprietaryBuildVerificationTests(unittest.TestCase):
    def test_qt_and_shiboken_modules_are_checked_as_replaceable_dlls(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for module_name, dll_name in BUILD_CHECKS.QT_MODULE_IMPORTS.items():
                (root / module_name).write_bytes(b"module")
                (root / dll_name).write_bytes(b"library")
            for dll_name in BUILD_CHECKS.QT_MULTIMEDIA_FFMPEG_IMPORTS:
                (root / dll_name).write_bytes(b"library")
            (root / "pyside6.abi3.dll").write_bytes(b"library")
            shiboken_directory = root / "shiboken6"
            shiboken_directory.mkdir()
            (shiboken_directory / "Shiboken.pyd").write_bytes(b"module")
            (shiboken_directory / "shiboken6.abi3.dll").write_bytes(b"library")
            plugin = root / "plugins" / "multimedia" / "ffmpegmediaplugin.dll"
            plugin.parent.mkdir(parents=True)
            plugin.write_bytes(b"plugin")

            def imports_for(path):
                name = path.name.lower()
                if name == "ffmpegmediaplugin.dll":
                    return BUILD_CHECKS.QT_MULTIMEDIA_FFMPEG_IMPORTS
                if name == "shiboken.pyd":
                    return {"shiboken6.abi3.dll"}
                return (
                    BUILD_CHECKS.PYSIDE_BINDING_DLLS
                    | {BUILD_CHECKS.QT_MODULE_IMPORTS[name]}
                )

            with patch.object(
                BUILD_CHECKS,
                "pe_imports",
                side_effect=imports_for,
            ):
                checked = BUILD_CHECKS.validate_qt_dynamic_linking(root)

            self.assertIn("shiboken.pyd", checked)
            self.assertIn("qtmultimediawidgets.pyd", checked)
            (root / "QtAxContainer.pyd").write_bytes(b"unreviewed module")
            with self.assertRaisesRegex(RuntimeError, "outside the reviewed"):
                BUILD_CHECKS.validate_qt_dynamic_linking(root)

    def test_ffmpeg_build_check_rejects_gpl_and_nonfree_flags(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("ffmpeg.exe", "ffprobe.exe"):
                (root / name).write_bytes(b"executable")
            license_file = root / "LICENSE.txt"
            license_file.write_text(
                "GNU Lesser General Public License",
                encoding="utf-8",
            )
            for name in ("avcodec-63.dll", "avformat-63.dll", "avutil-61.dll"):
                (root / name).write_bytes(b"library")

            for prohibited_flag in ("--enable-gpl", "--enable-nonfree"):
                result = subprocess.CompletedProcess(
                    args=[],
                    returncode=0,
                    stdout=(
                        "--enable-shared --disable-static "
                        f"{prohibited_flag}\n"
                    ),
                    stderr="",
                )
                with self.subTest(flag=prohibited_flag), patch.object(
                    BUILD_CHECKS.subprocess,
                    "run",
                    return_value=result,
                ), self.assertRaisesRegex(RuntimeError, "prohibited"):
                    BUILD_CHECKS.validate_ffmpeg_build(root, license_file)

    def test_ffmpeg_build_check_can_run_windows_executables_through_wine(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("ffmpeg.exe", "ffprobe.exe"):
                (root / name).write_bytes(b"executable")
            license_file = root / "LICENSE.txt"
            license_file.write_text(
                "GNU Lesser General Public License",
                encoding="utf-8",
            )
            for name in ("avcodec-63.dll", "avformat-63.dll", "avutil-61.dll"):
                (root / name).write_bytes(b"library")
            result = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout="--enable-shared --disable-static\n",
                stderr="",
            )
            with patch.object(
                BUILD_CHECKS.subprocess,
                "run",
                return_value=result,
            ) as run:
                BUILD_CHECKS.validate_ffmpeg_build(
                    root,
                    license_file,
                    wine=True,
                )

            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(
                commands,
                [
                    ["wine", str(root / "ffmpeg.exe"), "-buildconf"],
                    ["wine", str(root / "ffprobe.exe"), "-buildconf"],
                ],
            )


if __name__ == "__main__":
    unittest.main()
