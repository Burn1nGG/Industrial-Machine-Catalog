import hashlib
import json
import os
import subprocess
import tempfile
import unittest

from app_version import APP_FILENAME
from updater import (
    SemanticVersion,
    UpdateDownloadThread,
    _build_replacement_script,
    _powershell_process_creation_flags,
    read_update_manifest,
    validate_update_manifest,
)


class SemanticVersionTests(unittest.TestCase):
    def test_numeric_components_use_semver_order(self):
        self.assertGreater(SemanticVersion("1.10.0"), SemanticVersion("1.2.0"))

    def test_prerelease_precedence_and_build_metadata(self):
        self.assertLess(SemanticVersion("2.0.0-rc.2"), SemanticVersion("2.0.0-rc.10"))
        self.assertLess(SemanticVersion("2.0.0-rc.10"), SemanticVersion("2.0.0"))
        self.assertEqual(SemanticVersion("1.2.3+build.1"), SemanticVersion("1.2.3"))

    def test_rejects_invalid_semver_and_leading_zero_prerelease(self):
        for version in ("1.2", "01.2.3", "1.2.3-01"):
            with self.subTest(version=version):
                with self.assertRaises(ValueError):
                    SemanticVersion(version)


class UpdateManifestTests(unittest.TestCase):
    def test_accepts_valid_manifest(self):
        digest = hashlib.sha256(b"release").hexdigest()
        manifest = validate_update_manifest(
            {
                "version": "1.1.0",
                "filename": APP_FILENAME,
                "sha256": digest.upper(),
                "changelog": "Новые возможности",
            }
        )
        self.assertEqual(manifest["sha256"], digest)
        self.assertEqual(manifest["changelog"], "Новые возможности")

    def test_rejects_invalid_or_untrusted_manifest_values(self):
        for manifest_data in (
            {"version": "latest", "filename": APP_FILENAME},
            {"version": "1.1.0", "filename": "..\\other.exe"},
            {"version": "1.1.0", "filename": APP_FILENAME, "sha256": "bad"},
        ):
            with self.subTest(manifest=manifest_data):
                self.assertIsNone(validate_update_manifest(manifest_data))

    def test_reads_manifest_and_download_reports_progress(self):
        payload = b"release binary" * 100000
        expected_digest = hashlib.sha256(payload).hexdigest()

        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = os.path.join(temp_dir, APP_FILENAME)
            manifest_path = os.path.join(temp_dir, "version.json")
            with open(source_path, "wb") as executable:
                executable.write(payload)
            with open(manifest_path, "w", encoding="utf-8") as file:
                json.dump(
                    {
                        "version": "1.1.0",
                        "filename": APP_FILENAME,
                        "sha256": expected_digest,
                    },
                    file,
                )

            manifest = read_update_manifest(manifest_path)
            manifest["source_path"] = source_path
            thread = UpdateDownloadThread(manifest)
            downloaded = []
            progress = []
            failures = []
            thread.download_succeeded.connect(downloaded.append)
            thread.progress_changed.connect(progress.append)
            thread.download_failed.connect(failures.append)
            thread.run()

            self.assertEqual(failures, [])
            self.assertEqual(progress[-1], 100)
            self.assertEqual(len(downloaded), 1)
            with open(downloaded[0], "rb") as executable:
                self.assertEqual(executable.read(), payload)
            os.remove(downloaded[0])
            os.rmdir(os.path.dirname(downloaded[0]))


@unittest.skipUnless(os.name == "nt", "PowerShell helper is Windows-specific")
class ReplacementScriptTests(unittest.TestCase):
    def test_generated_replacement_script_parses_in_windows_powershell(self):
        script = _build_replacement_script(
            r"C:\Apps\Equipment Catalog\EquipmentCatalog.exe",
            r"C:\Users\User\AppData\Local\Temp\update\EquipmentCatalog.exe",
            r"C:\Apps\Equipment Catalog\EquipmentCatalog.exe.update-backup",
            r"C:\Users\User\AppData\Local\Temp\update.log",
            1234,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            script_path = os.path.join(temp_dir, "replace.ps1")
            with open(script_path, "w", encoding="utf-16") as script_file:
                script_file.write(script)
            script_literal = "'" + script_path.replace("'", "''") + "'"
            command = (
                "$tokens = $null; $errors = $null; "
                f"[System.Management.Automation.Language.Parser]::ParseFile({script_literal}, "
                "[ref]$tokens, [ref]$errors) | Out-Null; "
                "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_ }; exit 1 }"
            )
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", command],
                capture_output=True,
                text=True,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_generated_helper_replaces_executable_and_cleans_staging(self):
        process_id = os.getpid()
        with tempfile.TemporaryDirectory() as temp_dir:
            staged_dir = os.path.join(temp_dir, "staged payload")
            os.mkdir(staged_dir)
            target_path = os.path.join(temp_dir, "EquipmentCatalog.exe")
            staged_path = os.path.join(staged_dir, "EquipmentCatalog.exe")
            backup_path = target_path + ".update-backup"
            log_path = os.path.join(temp_dir, "update.log")
            helper_path = os.path.join(temp_dir, "replace.ps1")
            with open(target_path, "wb") as target:
                target.write(b"old executable")
            with open(staged_path, "wb") as staged:
                staged.write(b"new executable")

            script = _build_replacement_script(
                target_path, staged_path, backup_path, log_path, process_id
            )
            self.assertIn("PYINSTALLER_RESET_ENVIRONMENT = '1'", script)
            script = script.replace(
                f"Wait-Process -Id {process_id} -ErrorAction SilentlyContinue",
                "Write-UpdateLog 'Wait bypassed for test.'",
            )
            script = script.replace(
                "$started = Start-EquipmentCatalogCleanly $target\n"
                "        Start-Sleep -Seconds 8\n"
                "        $started.Refresh()\n"
                "        if ($started.HasExited) {\n"
                "            throw \"Обновлённое приложение завершилось при запуске "
                "(код $($started.ExitCode)).\"\n"
                "        }",
                "$started = [System.Diagnostics.Process]::GetCurrentProcess()",
            )
            script = script.replace(
                "Start-EquipmentCatalogCleanly $target | Out-Null",
                "Write-UpdateLog 'Launch simulated for test.'",
            )
            with open(helper_path, "w", encoding="utf-16") as helper:
                helper.write(script)

            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    helper_path,
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            with open(target_path, "rb") as target:
                self.assertEqual(target.read(), b"new executable")
            self.assertFalse(os.path.exists(backup_path))
            self.assertFalse(os.path.exists(staged_dir))
            self.assertFalse(os.path.exists(helper_path))

    def test_powershell_process_flags_execute_the_helper_script(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            script_path = os.path.join(temp_dir, "probe.ps1")
            marker_path = os.path.join(temp_dir, "executed.txt")
            script = (
                f"Set-Content -LiteralPath '{marker_path}' -Value 'executed'"
            )
            with open(script_path, "w", encoding="utf-16") as script_file:
                script_file.write(script)

            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    script_path,
                ],
                creationflags=_powershell_process_creation_flags(),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            with open(marker_path, encoding="utf-8") as marker_file:
                self.assertEqual(marker_file.read().strip(), "executed")


if __name__ == "__main__":
    unittest.main()
