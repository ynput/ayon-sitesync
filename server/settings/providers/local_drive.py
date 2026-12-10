from pydantic import Field

from ayon_server.settings import BaseSettingsModel, SettingsField
from ayon_server.settings.anatomy.roots import Root, default_roots


class LocalDriveRoot(Root):
    """Anatomy root fields that can also be edited in Site Settings."""

    name: str = SettingsField(
        ...,
        title="Root name",
        regex="^[a-zA-Z0-9_]{1,}$",
        scope=["studio", "project", "site"],
    )
    windows: str = SettingsField(
        "", title="Windows", scope=["studio", "project", "site"]
    )
    linux: str = SettingsField(
        "", title="Linux", scope=["studio", "project", "site"]
    )
    darwin: str = SettingsField(
        "", title="Darwin", scope=["studio", "project", "site"]
    )


class LocalDriveSubmodel(BaseSettingsModel):
    """Specific settings for Local Drive sites."""
    _layout = "compact"
    roots: list[LocalDriveRoot] = Field(
        default=default_roots,
        scope=["studio", "project", "site"],
        title="Roots",
        description="Setup root paths for the project",
    )
