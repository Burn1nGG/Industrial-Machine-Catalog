"""
Build script to compile Industrial Equipment Catalog into a standalone Windows .exe using PyInstaller.
"""
import os
import json
import hashlib
import shutil
import sys
import subprocess
import tempfile

from app_version import APP_CHANGELOG, APP_FILENAME, APP_VERSION, UPDATE_SHARE_DIR


def create_version_manifest(exe_path):
    digest = hashlib.sha256()
    with open(exe_path, "rb") as executable:
        for chunk in iter(lambda: executable.read(1024 * 1024), b""):
            digest.update(chunk)

    manifest = {
        "version": APP_VERSION,
        "filename": APP_FILENAME,
        "sha256": digest.hexdigest(),
    }
    if APP_CHANGELOG:
        manifest["changelog"] = APP_CHANGELOG
    return manifest


def _copy_atomically(source_path, destination_path, destination_dir):
    file_descriptor, temporary_path = tempfile.mkstemp(
        prefix=".equipment_catalog_upload_",
        dir=destination_dir,
    )
    os.close(file_descriptor)
    try:
        shutil.copy2(source_path, temporary_path)
        os.replace(temporary_path, destination_path)
    finally:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)


def deploy_build(exe_path, destination_dir=UPDATE_SHARE_DIR):
    """Publish the executable first and its manifest last."""
    if not os.path.isdir(destination_dir):
        raise OSError(f"Сетевая папка недоступна: {destination_dir}")

    manifest = create_version_manifest(exe_path)
    executable_destination = os.path.join(destination_dir, APP_FILENAME)
    manifest_destination = os.path.join(destination_dir, "version.json")
    manifest_source = None
    try:
        _copy_atomically(exe_path, executable_destination, destination_dir)
        file_descriptor, manifest_source = tempfile.mkstemp(
            prefix=".equipment_catalog_manifest_",
            suffix=".json",
            dir=destination_dir,
        )
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as manifest_file:
            json.dump(manifest, manifest_file, ensure_ascii=False, indent=2)
            manifest_file.write("\n")
        os.replace(manifest_source, manifest_destination)
        manifest_source = None
    finally:
        if manifest_source and os.path.exists(manifest_source):
            os.remove(manifest_source)

    return manifest

def build():
    project_dir = os.path.dirname(os.path.abspath(__file__))
    main_script = os.path.join(project_dir, 'main.py')
    
    # Path separators for PyInstaller --add-data (Windows uses ;)
    sep = ';' if sys.platform.startswith('win') else ':'
    icon_file = os.path.join(project_dir, 'src', 'new_icon.ico')

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--name=EquipmentCatalog",
        "--onefile",
        "--windowed",
        "--clean",
        "--collect-all=keyring",
        "--hidden-import=keyring.backends.Windows",
        f"--icon={icon_file}",
        f"--add-data={os.path.join(project_dir, 'config.json')}{sep}.",
        f"--add-data={os.path.join(project_dir, 'database')}{sep}database",
        f"--add-data={os.path.join(project_dir, 'src')}{sep}src",
        main_script
    ]

    print("Building EquipmentCatalog.exe with PyInstaller...")
    print("Command:", " ".join(cmd))
    
    result = subprocess.run(cmd, cwd=project_dir)
    
    if result.returncode == 0:
        exe_path = os.path.join(project_dir, "dist", APP_FILENAME)
        if not os.path.isfile(exe_path):
            print(f"\nBUILD FAILED: executable was not created: {exe_path}\n")
            return False
        print("\n" + "="*60)
        print(f"BUILD SUCCESSFUL!")
        print(f"Executable created at: {exe_path}")
        print("="*60 + "\n")
        try:
            manifest = deploy_build(exe_path)
            print(f"Published version {manifest['version']} to {UPDATE_SHARE_DIR}")
        except OSError as exc:
            print(f"BUILD SUCCEEDED, BUT NETWORK DEPLOYMENT FAILED: {exc}")
            return False
    else:
        print("\nBUILD FAILED! Check error log above.\n")
        return False
    return True

if __name__ == '__main__':
    sys.exit(0 if build() else 1)
