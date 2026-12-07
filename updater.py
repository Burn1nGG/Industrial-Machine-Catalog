"""Background update checks and safe Windows executable replacement."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from functools import total_ordering

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QMessageBox,
    QProgressBar,
    QVBoxLayout,
)

from app_version import APP_FILENAME, APP_VERSION, UPDATE_SHARE_DIR
_SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")


def _quote_powershell(value):
    return "'" + value.replace("'", "''") + "'"


def _powershell_process_creation_flags():
    return (
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )


def _build_replacement_script(target_path, staged_path, backup_path, log_path, process_id):
    target = _quote_powershell(target_path)
    staged = _quote_powershell(staged_path)
    backup = _quote_powershell(backup_path)
    log = _quote_powershell(log_path)
    return f"""
$ErrorActionPreference = 'Stop'
$target = {target}
$staged = {staged}
$backup = {backup}
$logPath = {log}
$stagedDirectory = [System.IO.Path]::GetDirectoryName($staged)
$newFile = $target + '.update-new'
$originalMoved = $false
function Write-UpdateLog($message) {{
    try {{
        Add-Content -LiteralPath $logPath -Value "[$(Get-Date -Format o)] $message" -Encoding UTF8
    }} catch {{
    }}
}}
function Start-EquipmentCatalogCleanly($path) {{
    Get-ChildItem Env: | Where-Object {{ $_.Name -like '_PYI_*' }} | ForEach-Object {{
        Remove-Item -LiteralPath ("Env:" + $_.Name) -ErrorAction SilentlyContinue
    }}
    $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
    return Start-Process -FilePath $path -PassThru
}}
try {{
    Write-UpdateLog "Waiting for process {process_id} to exit."
    Wait-Process -Id {process_id} -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $newFile -Force -ErrorAction SilentlyContinue
    Copy-Item -LiteralPath $staged -Destination $newFile -Force
    if (Test-Path -LiteralPath $target) {{
        Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
        Move-Item -LiteralPath $target -Destination $backup -Force
        $originalMoved = $true
    }}
    Move-Item -LiteralPath $newFile -Destination $target -Force
    try {{
        $started = Start-EquipmentCatalogCleanly $target
        Start-Sleep -Seconds 8
        $started.Refresh()
        if ($started.HasExited) {{
            throw "Обновлённое приложение завершилось при запуске (код $($started.ExitCode))."
        }}
    }} catch {{
        if ($originalMoved -and (Test-Path -LiteralPath $backup)) {{
            Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
            Move-Item -LiteralPath $backup -Destination $target -Force
            $originalMoved = $false
        }}
        throw
    }}
    Write-UpdateLog "Update installed and application restarted."
    Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $logPath -Force -ErrorAction SilentlyContinue
}} catch {{
    $errorMessage = $_.Exception.Message
    Write-UpdateLog "Update failed: $errorMessage"
    if ($originalMoved -and (Test-Path -LiteralPath $backup)) {{
        try {{
            Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
            Move-Item -LiteralPath $backup -Destination $target -Force
            $originalMoved = $false
            Write-UpdateLog "Previous executable restored."
        }} catch {{
            Write-UpdateLog "Could not restore previous executable: $($_.Exception.Message)"
        }}
    }}
    if (Test-Path -LiteralPath $target) {{
        try {{
            Start-EquipmentCatalogCleanly $target | Out-Null
            Write-UpdateLog "Existing executable restarted."
        }} catch {{
            Write-UpdateLog "Could not restart executable: $($_.Exception.Message)"
        }}
    }}
    try {{
        Add-Type -AssemblyName PresentationFramework
        [System.Windows.MessageBox]::Show(
            "Не удалось установить обновление: $errorMessage`nПриложение будет запущено снова, если это возможно.`nЖурнал: $logPath",
            "Ошибка обновления"
        ) | Out-Null
    }} catch {{
        Write-UpdateLog "Could not display error dialog."
    }}
}} finally {{
    Remove-Item -LiteralPath $newFile -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $staged -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $stagedDirectory -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
}}
"""


@total_ordering
class SemanticVersion:
    def __init__(self, value):
        match = _SEMVER_PATTERN.fullmatch(value) if isinstance(value, str) else None
        if match is None:
            raise ValueError(f"Invalid semantic version: {value!r}")

        self.major, self.minor, self.patch = (
            int(match.group(index)) for index in (1, 2, 3)
        )
        self.prerelease = tuple(match.group(4).split(".")) if match.group(4) else ()

        if any(
            identifier.isdigit() and len(identifier) > 1 and identifier.startswith("0")
            for identifier in self.prerelease
        ):
            raise ValueError(f"Invalid semantic version: {value!r}")

    def _precedence_key(self):
        return self.major, self.minor, self.patch

    def __eq__(self, other):
        if not isinstance(other, SemanticVersion):
            return NotImplemented
        return (
            self._precedence_key() == other._precedence_key()
            and self.prerelease == other.prerelease
        )

    def __lt__(self, other):
        if not isinstance(other, SemanticVersion):
            return NotImplemented
        if self._precedence_key() != other._precedence_key():
            return self._precedence_key() < other._precedence_key()
        if not self.prerelease:
            return False
        if not other.prerelease:
            return True

        for left, right in zip(self.prerelease, other.prerelease):
            if left == right:
                continue
            left_numeric = left.isdigit()
            right_numeric = right.isdigit()
            if left_numeric and right_numeric:
                return int(left) < int(right)
            if left_numeric != right_numeric:
                return left_numeric
            return left < right
        return len(self.prerelease) < len(other.prerelease)


def validate_update_manifest(data):
    """Return a normalized manifest, or None when its content is invalid."""
    if not isinstance(data, dict):
        return None

    version = data.get("version")
    filename = data.get("filename")
    if not isinstance(version, str) or not isinstance(filename, str):
        return None
    try:
        SemanticVersion(version)
    except ValueError:
        return None
    if filename != APP_FILENAME:
        return None

    digest = data.get("sha256")
    if digest is not None and (
        not isinstance(digest, str) or not _SHA256_PATTERN.fullmatch(digest)
    ):
        return None
    changelog = data.get("changelog")
    if changelog is not None and not isinstance(changelog, str):
        return None

    return {
        "version": version,
        "filename": filename,
        "sha256": digest.lower() if digest else None,
        "changelog": changelog,
    }


def read_update_manifest(path):
    try:
        with open(path, "r", encoding="utf-8") as manifest_file:
            return validate_update_manifest(json.load(manifest_file))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


class UpdateCheckThread(QThread):
    update_found = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)

    def run(self):
        manifest_path = os.path.join(UPDATE_SHARE_DIR, "version.json")
        manifest = read_update_manifest(manifest_path)
        if manifest is None:
            return
        if SemanticVersion(manifest["version"]) > SemanticVersion(APP_VERSION):
            manifest["source_path"] = os.path.join(
                UPDATE_SHARE_DIR, manifest["filename"]
            )
            self.update_found.emit(manifest)


class UpdateDownloadThread(QThread):
    progress_changed = Signal(int)
    download_succeeded = Signal(str)
    download_failed = Signal(str)

    def __init__(self, manifest, parent=None):
        super().__init__(parent)
        self.manifest = manifest

    def run(self):
        destination_dir = None
        try:
            source_path = self.manifest["source_path"]
            total_size = os.path.getsize(source_path)
            destination_dir = tempfile.mkdtemp(prefix="equipment_catalog_update_")
            destination_path = os.path.join(destination_dir, APP_FILENAME)
            digest = hashlib.sha256()
            copied = 0

            with open(source_path, "rb") as source, open(destination_path, "wb") as target:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    target.write(chunk)
                    digest.update(chunk)
                    copied += len(chunk)
                    progress = int(copied * 100 / total_size) if total_size else 100
                    self.progress_changed.emit(min(progress, 100))
                target.flush()
                os.fsync(target.fileno())

            expected_digest = self.manifest.get("sha256")
            if expected_digest and digest.hexdigest().lower() != expected_digest:
                raise ValueError("Контрольная сумма загруженного файла не совпадает.")
            self.download_succeeded.emit(destination_path)
        except (OSError, ValueError) as exc:
            if destination_dir:
                try:
                    os.remove(os.path.join(destination_dir, APP_FILENAME))
                    os.rmdir(destination_dir)
                except OSError:
                    pass
            self.download_failed.emit(str(exc))


class AutoUpdateController:
    """Owns update worker threads and presents update UI on the main thread."""

    def __init__(self, parent):
        self.parent = parent
        self._check_thread = None
        self._download_thread = None
        self._download_dialog = None
        self._manifest = None

    def start(self):
        self._check_thread = UpdateCheckThread(self.parent)
        self._check_thread.update_found.connect(self._offer_update)
        self._check_thread.finished.connect(self._check_thread.deleteLater)
        self._check_thread.start()

    def _offer_update(self, manifest):
        self._manifest = manifest
        text = f"Доступна версия {manifest['version']}. Установленная версия: {APP_VERSION}."
        if manifest["changelog"]:
            text += f"\n\nИзменения:\n{manifest['changelog']}"
        answer = QMessageBox.question(
            self.parent,
            "Доступно обновление",
            text + "\n\nСкачать и установить обновление?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._download_update()

    def _download_update(self):
        if not getattr(sys, "frozen", False):
            return

        executable_path = os.path.abspath(sys.executable)
        executable_dir = os.path.dirname(executable_path)
        try:
            with tempfile.NamedTemporaryFile(
                prefix=".equipment_catalog_update_test_",
                dir=executable_dir,
                delete=True,
            ):
                pass
        except OSError as exc:
            QMessageBox.warning(
                self.parent,
                "Обновление недоступно",
                f"Нет прав на запись рядом с приложением:\n{exc}",
            )
            return

        self._download_dialog = QDialog(self.parent)
        self._download_dialog.setWindowTitle("Установка обновления")
        self._download_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self._download_dialog.setMinimumWidth(360)
        layout = QVBoxLayout(self._download_dialog)
        layout.addWidget(QLabel("Копирование обновления с сетевого хранилища..."))
        self._progress_bar = QProgressBar()
        self._progress_bar.setRange(0, 100)
        layout.addWidget(self._progress_bar)
        self._download_dialog.show()

        self._download_thread = UpdateDownloadThread(self._manifest, self.parent)
        self._download_thread.progress_changed.connect(self._progress_bar.setValue)
        self._download_thread.download_succeeded.connect(self._replace_executable)
        self._download_thread.download_failed.connect(self._download_error)
        self._download_thread.finished.connect(self._download_thread.deleteLater)
        self._download_thread.start()

    def _download_error(self, message):
        if self._download_dialog:
            self._download_dialog.close()
        QMessageBox.warning(
            self.parent,
            "Ошибка обновления",
            f"Не удалось скачать обновление:\n{message}",
        )

    def _replace_executable(self, downloaded_path):
        if self._download_dialog:
            self._download_dialog.close()

        executable_path = os.path.abspath(sys.executable)
        helper_path = None
        try:
            helper_file = tempfile.NamedTemporaryFile(
                prefix="equipment_catalog_update_",
                suffix=".ps1",
                delete=False,
            )
            helper_path = helper_file.name
            helper_file.close()

            log_path = helper_path + ".log"
            script = _build_replacement_script(
                executable_path,
                downloaded_path,
                executable_path + ".update-backup",
                log_path,
                os.getpid(),
            )
            with open(helper_path, "wb") as helper_file:
                helper_file.write(b"\xff\xfe" + script.encode("utf-16le"))

            subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    helper_path,
                ],
                creationflags=_powershell_process_creation_flags(),
                close_fds=True,
            )
        except OSError as exc:
            if helper_path and os.path.exists(helper_path):
                os.remove(helper_path)
            if os.path.exists(downloaded_path):
                os.remove(downloaded_path)
            try:
                os.rmdir(os.path.dirname(downloaded_path))
            except OSError:
                pass
            QMessageBox.warning(
                self.parent,
                "Ошибка обновления",
                f"Не удалось запустить замену приложения:\n{exc}",
            )
            return

        application = QApplication.instance()
        if application is not None:
            application.quit()
