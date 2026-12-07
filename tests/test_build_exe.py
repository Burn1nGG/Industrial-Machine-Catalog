import hashlib
import json
import os
import tempfile
import unittest

from app_version import APP_FILENAME, APP_VERSION
from build_exe import create_version_manifest, deploy_build


class BuildDeploymentTests(unittest.TestCase):
    def test_manifest_contains_version_and_executable_checksum(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            exe_path = os.path.join(temp_dir, APP_FILENAME)
            with open(exe_path, "wb") as executable:
                executable.write(b"compiled executable")

            manifest = create_version_manifest(exe_path)

        self.assertEqual(manifest["version"], APP_VERSION)
        self.assertEqual(manifest["filename"], APP_FILENAME)
        self.assertEqual(
            manifest["sha256"],
            hashlib.sha256(b"compiled executable").hexdigest(),
        )

    def test_deploy_publishes_manifest_after_copying_executable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = os.path.join(temp_dir, "build.exe")
            destination_dir = os.path.join(temp_dir, "share")
            os.mkdir(destination_dir)
            with open(source_path, "wb") as executable:
                executable.write(b"release")

            manifest = deploy_build(source_path, destination_dir)

            with open(os.path.join(destination_dir, APP_FILENAME), "rb") as executable:
                self.assertEqual(executable.read(), b"release")
            with open(os.path.join(destination_dir, "version.json"), encoding="utf-8") as file:
                published_manifest = json.load(file)

        self.assertEqual(published_manifest, manifest)
        self.assertEqual(published_manifest["version"], APP_VERSION)


if __name__ == "__main__":
    unittest.main()
