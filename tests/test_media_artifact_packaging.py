import csv
import hashlib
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


ROOT = Path(__file__).resolve().parents[1]
PREPARE_SCRIPT = ROOT / "packaging" / "prepare_media_artifact.py"
VERIFY_SCRIPT = ROOT / "packaging" / "verify_msix_media.py"
INVENTORY_SCRIPT = ROOT / "packaging" / "create_msix_component_inventory.py"
COLLECT_SCRIPT = ROOT / "packaging" / "collect_source_notice_candidates.py"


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
            for file in self.vlc_runtime.rglob("*"):
                if file.is_file():
                    data = file.read_bytes()
                    if changed_vlc_plugin and file.name == "audio.dll":
                        data = b"changed"
                    relative = file.relative_to(self.vlc_runtime).as_posix()
                    archive.writestr(
                        f"vlc/{quote(relative, safe='/')}",
                        data,
                    )
            for file in self.vlc_notices_runtime.rglob("*"):
                if file.is_file():
                    data = file.read_bytes()
                    if changed_vlc_notice and file.name == "LICENSE.txt":
                        data = b"changed notice"
                    relative = file.relative_to(self.vlc_notices_runtime).as_posix()
                    archive.writestr(
                        f"licenses/VLC-Source-Candidates/{quote(relative, safe='/')}",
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
            "--source-root",
            f"VLC-runtime={self.vlc_runtime}",
            "--source-root",
            f"VLC-notices={self.vlc_notices_runtime}",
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
        self.assertTrue((self.vlc_notices_runtime / "README.txt").is_file())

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
            "--vlc-runtime",
            str(self.vlc_runtime),
            "--vlc-notices",
            str(self.vlc_notices_runtime),
            "--output",
            str(evidence),
            "--ffmpeg-run-id",
            "101",
            "--vlc-run-id",
            "202",
        )
        report = evidence.read_text(encoding="utf-8")
        self.assertIn("FFmpeg runtime files hash-verified: 3", report)
        self.assertIn("FFmpeg license file hash-verified: 1", report)
        self.assertIn("FFmpeg notice-candidate files hash-verified: 4", report)
        self.assertIn("VLC runtime files hash-verified: 5", report)
        self.assertIn("VLC notice-candidate files hash-verified: 3", report)

    def test_component_inventory_hashes_package_and_matches_exact_inputs(self) -> None:
        msix = self.root / "inventory.msix"
        ffmpeg_input = self.root / "ffmpeg-input"
        ffmpeg_input.mkdir()
        (ffmpeg_input / "ffmpeg.exe").write_bytes(b"exact ffmpeg")
        vlc_input = self.root / "vlc-input"
        vlc_input.mkdir()
        (vlc_input / "COPYING.txt").write_bytes(b"VLC license")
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
            package.writestr("licenses/VLC/COPYING.txt", b"VLC license")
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
                "--source-root",
                f"VLC-runtime={vlc_input}",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn(
            "files: 3; exact source/build-reference matches: 2; unmatched: 1",
            result.stdout,
        )
        self.assertIn("Component versions: FFmpeg=test-version", result.stdout)
        with inventory_csv.open(newline="", encoding="utf-8") as source:
            rows = {row["package_path"]: row for row in csv.DictReader(source)}
        self.assertEqual(
            set(rows),
            {"ffmpeg.exe", "licenses/VLC/COPYING.txt", "generated.dat"},
        )
        self.assertEqual(rows["ffmpeg.exe"]["component_family"], "FFmpeg")
        self.assertIn(
            "FFmpeg-runtime:ffmpeg.exe",
            rows["ffmpeg.exe"]["exact_build_reference_matches"],
        )
        self.assertEqual(
            rows["licenses/VLC/COPYING.txt"]["component_family"],
            "VLC license and notice files",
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
        self.assertEqual(result_data["msix"]["package_file_count"], 3)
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

    def test_msix_verification_rejects_changed_vlc_runtime_file(self) -> None:
        msix = self.root / "tampered.msix"
        self._make_msix(msix, changed_vlc_plugin=True)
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
            "--vlc-runtime",
            str(self.vlc_runtime),
            "--vlc-notices",
            str(self.vlc_notices_runtime),
            "--output",
            str(self.root / "rejected.txt"),
            "--ffmpeg-run-id",
            "101",
            "--vlc-run-id",
            "202",
            expected=1,
        )
        self.assertIn("VLC file hash mismatch", result.stderr)

    def test_msix_verification_rejects_changed_vlc_notice_candidate(self) -> None:
        msix = self.root / "tampered-notices.msix"
        self._make_msix(msix, changed_vlc_notice=True)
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
            "--vlc-runtime",
            str(self.vlc_runtime),
            "--vlc-notices",
            str(self.vlc_notices_runtime),
            "--output",
            str(self.root / "rejected-notices.txt"),
            "--ffmpeg-run-id",
            "101",
            "--vlc-run-id",
            "202",
            expected=1,
        )
        self.assertIn("VLC notice-candidate file hash mismatch", result.stderr)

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
            "--vlc-runtime",
            str(self.vlc_runtime),
            "--vlc-notices",
            str(self.vlc_notices_runtime),
            "--output",
            str(self.root / "rejected-ffmpeg-notices.txt"),
            "--ffmpeg-run-id",
            "101",
            "--vlc-run-id",
            "202",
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


if __name__ == "__main__":
    unittest.main()
