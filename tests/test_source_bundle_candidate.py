import csv
import hashlib
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ASSEMBLE_SCRIPT = ROOT / "packaging" / "assemble_source_bundle_candidate.py"
SPLIT_SCRIPT = ROOT / "packaging" / "split_source_bundle.py"
COMMIT = "a" * 40
FFMPEG_REVISION = "b" * 40
VLC_REVISION = "c" * 40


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


class SourceBundleCandidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ffmpeg = self.root / "ffmpeg-artifact"
        recipe = self.ffmpeg / "packaging" / "source-build" / "ffmpeg-builds"
        (recipe / ".cache" / "downloads").mkdir(parents=True)
        (recipe / "scripts.d").mkdir()
        (recipe / "RECIPE_REVISION").write_text(FFMPEG_REVISION, encoding="utf-8")
        (recipe / "FFMPEG_REVISION").write_text("d" * 40, encoding="utf-8")
        (recipe / "scripts.d" / "build.sh").write_text(
            "build recipe", encoding="utf-8"
        )
        source_notice = self.root / "source-notice.txt"
        source_notice.write_text("FFmpeg dependency license", encoding="utf-8")
        ffmpeg_source_archive = (
            recipe / ".cache" / "downloads" / f"10-test_{'e' * 64}.tar.xz"
        )
        with tarfile.open(ffmpeg_source_archive, "w:xz") as archive:
            archive.add(source_notice, arcname="test-dependency/LICENSE")
        source_bytes = ffmpeg_source_archive.read_bytes()
        (recipe / ".cache" / "downloads" / "10-test.tar.xz").write_bytes(source_bytes)

        ffmpeg_output = self.ffmpeg / "artifacts" / "ffmpeg-output"
        ffmpeg_bin = ffmpeg_output / "bin"
        ffmpeg_bin.mkdir(parents=True)
        for filename, contents in (
            ("ffmpeg.exe", b"ffmpeg"),
            ("ffprobe.exe", b"ffprobe"),
            ("avcodec.dll", b"codec"),
        ):
            (ffmpeg_bin / filename).write_bytes(contents)
        (ffmpeg_output / "LICENSE.txt").write_text("FFmpeg license", encoding="utf-8")
        materials = ffmpeg_output / "build-materials"
        config = materials / "ffmpeg-config"
        config.mkdir(parents=True)
        for filename in ("crosstool-ng-source.tar.gz", "crosstool-ng-inputs.tar.gz"):
            (materials / filename).write_bytes(filename.encode())
        ffmpeg_root_license = self.root / "ffmpeg-root-license.txt"
        ffmpeg_root_license.write_text("FFmpeg GPL license", encoding="utf-8")
        with tarfile.open(materials / "ffmpeg-source.tar.gz", "w:gz") as archive:
            archive.add(ffmpeg_root_license, arcname="FFmpeg/COPYING.GPLv3")
        for filename in (
            "build-environment-packages.txt",
            "build-environment-versions.txt",
        ):
            (materials / filename).write_text(filename, encoding="utf-8")
        (config / "config.log").write_text("configure output", encoding="utf-8")
        (self.ffmpeg / "artifacts" / "ffmpeg-build.log").write_text(
            "build log", encoding="utf-8"
        )
        write_build_manifest(ffmpeg_output)

        self.vlc = self.root / "vlc-artifact" / "artifacts" / "vlc-build-output"
        runtime = self.vlc / "vlc-runtime"
        plugin = runtime / "plugins" / "audio"
        plugin.mkdir(parents=True)
        (runtime / "libvlc.dll").write_bytes(b"libvlc")
        (runtime / "libvlccore.dll").write_bytes(b"libvlccore")
        (runtime / "COPYING.txt").write_text("VLC license", encoding="utf-8")
        (plugin / "audio.dll").write_bytes(b"audio")
        (self.vlc / f"vlc-source-{VLC_REVISION}.tar.gz").write_bytes(b"VLC source")
        (self.vlc / "VLC-BUILD-PROVENANCE.txt").write_text("build", encoding="utf-8")
        (self.vlc / "VLC-COMPILER-TARGET.txt").write_text("target", encoding="utf-8")
        (self.vlc / "VLC-CONTRIB-INPUT-SHA256SUMS").write_text("hashes", encoding="utf-8")
        (self.vlc / "VLC-CONTRIB-PACKAGE-LIST.txt").write_text("packages", encoding="utf-8")
        (self.vlc / "VLC-PACKAGING.txt").write_text("packaging", encoding="utf-8")
        (self.vlc / "vlc-build.log").write_text("link transcript", encoding="utf-8")
        (self.vlc / "VLC-SOURCE-COMMIT.txt").write_text(
            f"commit {VLC_REVISION}\n", encoding="utf-8"
        )
        (self.vlc / "VLC-SUBMODULES.txt").write_text("submodules", encoding="utf-8")
        (self.vlc / "VLC-TOOLCHAIN-PACKAGES.tsv").write_text("packages", encoding="utf-8")
        (self.vlc / "VLC-TOOLCHAIN.txt").write_text("toolchain", encoding="utf-8")
        (self.vlc / "vlc-contrib-source-inputs.tar.gz").write_bytes(b"contrib sources")
        (self.vlc / "vlc-generated-build-config.tar.gz").write_bytes(b"config")
        notices = self.vlc / "vlc-source-notices"
        (notices / "files").mkdir(parents=True)
        (notices / "VLC-SOURCE-NOTICE-CANDIDATES.csv").write_text(
            "source_archive,sha256\n", encoding="utf-8"
        )
        (notices / "README.txt").write_text("candidate notices", encoding="utf-8")
        write_build_manifest(self.vlc)

        self.msix_artifact = self.root / "msix-artifact"
        self.msix_artifact.mkdir()
        self.ffmpeg_notice_candidates = self.root / "ffmpeg-notice-candidates"
        subprocess.run(
            [
                sys.executable,
                "-B",
                str(ROOT / "packaging" / "collect_source_notice_candidates.py"),
                "--archives-dir",
                str(recipe / ".cache" / "downloads"),
                "--output-dir",
                str(self.ffmpeg_notice_candidates),
                "--component",
                "ffmpeg",
                "--additional-archive",
                str(materials / "ffmpeg-source.tar.gz"),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        self.msix = self.msix_artifact / "KielPlay-1.0.0.0-x64.msix"
        with zipfile.ZipFile(self.msix, "w") as package:
            package.write(
                ffmpeg_output / "LICENSE.txt",
                "licenses/FFmpeg/LICENSE.txt",
            )
            for root, prefix in (
                (self.ffmpeg_notice_candidates, "licenses/FFmpeg-Source-Candidates"),
                (notices, "licenses/VLC-Source-Candidates"),
            ):
                for file in root.rglob("*"):
                    if file.is_file():
                        package.write(
                            file,
                            f"{prefix}/{file.relative_to(root).as_posix()}",
                        )
        msix_hash = hashlib.sha256(self.msix.read_bytes()).hexdigest()
        self.file_inventory = (
            self.msix_artifact / "MSIX-PACKAGE-FILE-INVENTORY.csv"
        )
        with zipfile.ZipFile(self.msix) as package, self.file_inventory.open(
            "w", newline="", encoding="utf-8"
        ) as inventory_file:
            writer = csv.writer(inventory_file)
            writer.writerow(("package_path", "size_bytes", "sha256"))
            package_infos = [
                info for info in package.infolist() if not info.is_dir()
            ]
            for info in package_infos:
                writer.writerow(
                    (
                        info.filename,
                        info.file_size,
                        hashlib.sha256(package.read(info.filename)).hexdigest(),
                    )
                )
        (self.msix_artifact / "MSIX-COMPONENT-INVENTORY.json").write_text(
            json.dumps(
                {
                    "msix": {
                        "file": self.msix.name,
                        "sha256": msix_hash,
                        "package_file_count": len(package_infos),
                    },
                    "inventory": {
                        "csv_sha256": hashlib.sha256(
                            self.file_inventory.read_bytes()
                        ).hexdigest()
                    },
                    "build_component_metadata": {
                        "source_commit": COMMIT,
                        "source_workflow_runs": {
                            "ffmpeg": "101",
                            "vlc": "202",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        (self.msix_artifact / "MSIX-RUNTIME-VERIFICATION.txt").write_text(
            "Validation-only MSIX media runtime verification\n"
            f"MSIX SHA-256: {msix_hash}\n"
            "FFmpeg source workflow run: 101\n"
            "VLC source workflow run: 202\n"
            "FFmpeg license file hash-verified: 1\n"
            "FFmpeg notice-candidate files hash-verified: 3\n"
            "VLC notice-candidate files hash-verified: 3\n",
            encoding="utf-8",
        )
        (self.msix_artifact / "VALIDATION-ONLY.txt").write_text(
            "Validation candidate only", encoding="utf-8"
        )

        self.app_source = self.root / "kielplay-source.tar.gz"
        source_root = self.root / "source-tree"
        (source_root / "packaging").mkdir(parents=True)
        (source_root / "packaging" / "THIRD_PARTY_NOTICES.txt").write_text(
            "Notices are incomplete", encoding="utf-8"
        )
        (source_root / "packaging" / "SOURCE-OFFER-DRAFT.txt").write_text(
            "Draft", encoding="utf-8"
        )
        with tarfile.open(self.app_source, "w:gz") as archive:
            archive.add(source_root / "packaging" / "THIRD_PARTY_NOTICES.txt",
                        arcname="packaging/THIRD_PARTY_NOTICES.txt")
            archive.add(source_root / "packaging" / "SOURCE-OFFER-DRAFT.txt",
                        arcname="packaging/SOURCE-OFFER-DRAFT.txt")
        self.builder_sources = []
        for name in ("ffmpeg-builder.tar.gz", "vlc-builder.tar.gz"):
            archive = self.root / name
            archive.write_bytes(b"builder source")
            self.builder_sources.append(archive)
        self.output = self.root / "output"
        self.output.mkdir()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _run(self, *, ffmpeg_run_id: str = "101") -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(ASSEMBLE_SCRIPT),
                "--ffmpeg-artifact-root",
                str(self.ffmpeg),
                "--vlc-artifact-root",
                str(self.vlc.parent.parent),
                "--msix-artifact-root",
                str(self.msix_artifact),
                "--app-source-archive",
                str(self.app_source),
                "--ffmpeg-builder-source-archive",
                str(self.builder_sources[0]),
                "--vlc-builder-source-archive",
                str(self.builder_sources[1]),
                "--output-zip",
                str(self.output / "candidate.zip"),
                "--ffmpeg-run-id",
                ffmpeg_run_id,
                "--vlc-run-id",
                "202",
                "--msix-run-id",
                "303",
                "--ffmpeg-builder-commit",
                COMMIT,
                "--vlc-builder-commit",
                COMMIT,
                "--app-source-commit",
                COMMIT,
                "--ffmpeg-artifact-digest",
                "sha256:ffmpeg",
                "--vlc-artifact-digest",
                "sha256:vlc",
                "--msix-artifact-digest",
                "sha256:msix",
            ],
            capture_output=True,
            text=True,
        )

    def test_candidate_contains_sources_and_exact_validation_evidence(self) -> None:
        result = self._run()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        candidate = self.output / "candidate.zip"
        with zipfile.ZipFile(candidate) as archive:
            names = set(archive.namelist())
            root = "KielPlay-source-candidate-1.0.0.0/"
            self.assertIn(root + "CANDIDATE-STATUS.txt", names)
            self.assertIn(
                root + "build-inputs/ffmpeg/download-cache/"
                + f"10-test_{'e' * 64}.tar.xz",
                names,
            )
            self.assertNotIn(
                root + "build-inputs/ffmpeg/download-cache/10-test.tar.xz",
                names,
            )
            cache_map = archive.read(
                root + "build-inputs/ffmpeg/DOWNLOAD-CACHE-MAP.csv"
            ).decode()
            self.assertIn("duplicate-content", cache_map)
            self.assertIn(
                root + "build-inputs/vlc/vlc-source-notices/README.txt",
                names,
            )
            self.assertIn(
                root
                + "build-inputs/ffmpeg/ffmpeg-source-notice-candidates/"
                + "FFMPEG-SOURCE-NOTICE-CANDIDATES.csv",
                names,
            )
            root_license = next(
                name
                for name in names
                if name.startswith(
                    root
                    + "build-inputs/ffmpeg/ffmpeg-source-notice-candidates/files/"
                )
                and name.endswith("/COPYING.GPLv3")
            )
            self.assertEqual(archive.read(root_license), b"FFmpeg GPL license")
            ffmpeg_notice_file = next(
                name
                for name in names
                if name.startswith(
                    root
                    + "build-inputs/ffmpeg/ffmpeg-source-notice-candidates/files/"
                )
                and name.endswith("/LICENSE")
            )
            self.assertEqual(
                archive.read(ffmpeg_notice_file),
                b"FFmpeg dependency license",
            )
            self.assertIn(root + "build-inputs/vlc/vlc-build.log", names)
            self.assertIn(root + "build-inputs/vlc/VLC-PACKAGING.txt", names)
            self.assertIn(root + "source/THIRD_PARTY_NOTICES.txt", names)
            self.assertIn(
                root + "evidence/MSIX-PACKAGE-FILE-INVENTORY.csv",
                names,
            )
            self.assertIn(
                root + "evidence/MSIX-COMPONENT-INVENTORY.json",
                names,
            )
            self.assertNotIn(
                root + "build-inputs/ffmpeg/build-materials/bin/ffmpeg.exe",
                names,
            )
            status = archive.read(root + "CANDIDATE-STATUS.txt").decode()
            self.assertIn("NOT A PUBLIC SOURCE OFFER", status)
            self.assertIn("Validation MSIX SHA-256:", status)
        self.assertTrue((self.output / "candidate.zip.sha256").is_file())

    def test_candidate_rejects_package_inventory_hash_mismatch(self) -> None:
        with self.file_inventory.open(newline="", encoding="utf-8") as source:
            rows = list(csv.DictReader(source))
        rows[0]["sha256"] = "0" * 64
        with self.file_inventory.open("w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        component_path = self.msix_artifact / "MSIX-COMPONENT-INVENTORY.json"
        component_data = json.loads(component_path.read_text(encoding="utf-8"))
        component_data["inventory"]["csv_sha256"] = hashlib.sha256(
            self.file_inventory.read_bytes()
        ).hexdigest()
        component_path.write_text(json.dumps(component_data), encoding="utf-8")

        result = self._run()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("inventory hash mismatch", result.stderr)
        self.assertFalse((self.output / "candidate.zip").exists())

    def test_candidate_rejects_inventory_from_different_source_runs(self) -> None:
        component_path = self.msix_artifact / "MSIX-COMPONENT-INVENTORY.json"
        component_data = json.loads(component_path.read_text(encoding="utf-8"))
        component_data["build_component_metadata"]["source_workflow_runs"][
            "ffmpeg"
        ] = "999"
        component_path.write_text(json.dumps(component_data), encoding="utf-8")

        result = self._run()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("different source workflow runs", result.stderr)
        self.assertFalse((self.output / "candidate.zip").exists())

    def test_rejects_mismatched_msix_source_run_identity(self) -> None:
        result = self._run(ffmpeg_run_id="999")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("different FFmpeg run", result.stderr)
        self.assertFalse((self.output / "candidate.zip").exists())

    def test_source_bundle_parts_reassemble_with_hash_verification(self) -> None:
        bundle = self.root / "source-bundle.zip"
        bundle.write_bytes(bytes(range(256)) * 3)
        parts_directory = self.root / "bundle-parts"
        split = subprocess.run(
            [
                sys.executable,
                "-B",
                str(SPLIT_SCRIPT),
                "split",
                "--input-zip",
                str(bundle),
                "--output-directory",
                str(parts_directory),
                "--part-size-bytes",
                "128",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(split.returncode, 0, msg=split.stderr)

        manifest_path = parts_directory / "source-bundle.zip.parts.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["parts"]), 6)
        self.assertTrue((parts_directory / "REASSEMBLE.txt").is_file())
        reassembled = self.root / "reassembled.zip"
        joined = subprocess.run(
            [
                sys.executable,
                "-B",
                str(SPLIT_SCRIPT),
                "join",
                "--manifest",
                str(manifest_path),
                "--output-zip",
                str(reassembled),
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(joined.returncode, 0, msg=joined.stderr)
        self.assertEqual(reassembled.read_bytes(), bundle.read_bytes())

    def test_source_bundle_join_rejects_a_modified_part(self) -> None:
        bundle = self.root / "source-bundle.zip"
        bundle.write_bytes(b"source bundle contents")
        parts_directory = self.root / "bundle-parts"
        split = subprocess.run(
            [
                sys.executable,
                "-B",
                str(SPLIT_SCRIPT),
                "split",
                "--input-zip",
                str(bundle),
                "--output-directory",
                str(parts_directory),
                "--part-size-bytes",
                "8",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(split.returncode, 0, msg=split.stderr)

        manifest_path = parts_directory / "source-bundle.zip.parts.json"
        part = parts_directory / "source-bundle.zip.part0001"
        part.write_bytes(part.read_bytes() + b"tampered")
        output = self.root / "invalid-reassembled.zip"
        joined = subprocess.run(
            [
                sys.executable,
                "-B",
                str(SPLIT_SCRIPT),
                "join",
                "--manifest",
                str(manifest_path),
                "--output-zip",
                str(output),
            ],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(joined.returncode, 0)
        self.assertIn("Part size mismatch", joined.stderr)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
