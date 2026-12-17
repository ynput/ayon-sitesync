"""Regression coverage for per-project sync permissions."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ayon_sitesync import addon as addon_mod
from ayon_sitesync.addon import SiteSyncAddon
from ayon_sitesync.utils import SiteSyncStatus


@pytest.fixture
def addon():
    # Avoid initializing a tray or connecting to an AYON server.
    instance = SiteSyncAddon.__new__(SiteSyncAddon)
    instance.log = Mock()
    return instance


@pytest.mark.parametrize("forbidden_request", [1, 2])
def test_forbidden_project_does_not_prevent_next_project(
    addon, monkeypatch, forbidden_request
):
    upload = {"representationId": "upload"}
    download = {"representationId": "download"}
    responses = []
    if forbidden_request == 2:
        responses.append(SimpleNamespace(
            status_code=200, data={"representations": [upload]}
        ))
    # A forbidden response has no representation data.
    responses.extend([
        SimpleNamespace(status_code=403, data={"detail": "Forbidden"}),
        SimpleNamespace(status_code=200, data={"representations": [upload]}),
        SimpleNamespace(status_code=200, data={"representations": [download]}),
    ])
    get = Mock(side_effect=responses)
    monkeypatch.setattr(addon_mod.ayon_api, "get", get)

    results = {
        project: addon.get_sync_representations(project, "local", "studio")
        for project in ("freelancer_project", "accessible_project")
    }

    assert results == {
        "freelancer_project": [],
        "accessible_project": [upload, download],
    }
    addon.log.warning.assert_called_once()
    warning = addon.log.warning.call_args.args[0]
    assert "freelancer_project" in warning
    assert "permission" in warning.lower()
    assert "skipping" in warning.lower()
    assert get.call_count == forbidden_request + 2
    assert get.call_args_list[-2].kwargs == {
        "localSite": "local",
        "remoteSite": "studio",
        "localStatusFilter": [SiteSyncStatus.OK],
        "remoteStatusFilter": [SiteSyncStatus.QUEUED],
    }
    assert get.call_args_list[-1].kwargs == {
        "localSite": "local",
        "remoteSite": "studio",
        "localStatusFilter": [SiteSyncStatus.QUEUED],
        "remoteStatusFilter": [SiteSyncStatus.OK],
    }


def test_upload_limit_skips_download_request(addon, monkeypatch):
    states = [{"representationId": "upload"}]
    get = Mock(return_value=SimpleNamespace(
        status_code=200, data={"representations": states}
    ))
    monkeypatch.setattr(addon_mod.ayon_api, "get", get)

    assert addon.get_sync_representations(
        "project", "local", "studio", limit=1
    ) == states
    get.assert_called_once()


def test_other_http_errors_are_not_skipped(addon, monkeypatch):
    monkeypatch.setattr(addon_mod.ayon_api, "get", Mock(
        return_value=SimpleNamespace(status_code=500)
    ))

    with pytest.raises(RuntimeError, match="code 500"):
        addon.get_sync_representations("project", "local", "studio")
    addon.log.warning.assert_not_called()
