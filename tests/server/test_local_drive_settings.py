"""Local Drive schemas, run with ayon_server on PYTHONPATH."""

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("ayon_server.settings")

module_path = (
    Path(__file__).resolve().parents[2]
    / "server/settings/providers/local_drive.py"
)
spec = importlib.util.spec_from_file_location("local_drive_settings", module_path)
local_drive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_drive)


@pytest.mark.parametrize("level", ["studio", "project", "site"])
def test_root_fields_are_visible_at_each_settings_level(level):
    schema = local_drive.LocalDriveSubmodel.schema()
    roots = schema["properties"]["roots"]
    definition = roots["items"]["$ref"].split("/")[-1]
    fields = schema["definitions"][definition]["properties"]

    assert level in roots["scope"]
    assert set(fields) == {"name", "windows", "linux", "darwin"}
    for name, field in fields.items():
        assert level in field.get("scope", ["studio", "project"]), name


def test_existing_platform_paths_round_trip():
    roots = [{
        "name": "publish",
        "windows": "P:/publish",
        "linux": "/mnt/publish",
        "darwin": "/Volumes/publish",
    }]
    settings = local_drive.LocalDriveSubmodel(roots=roots)

    assert settings.dict()["roots"] == roots
