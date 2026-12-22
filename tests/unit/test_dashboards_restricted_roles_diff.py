# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2026 Datadog, Inc.

"""
Regression coverage for the dashboards clone loop.

An empty restricted_roles came back as [] on one side and was omitted on the
other, so every run saw a diff and issued an update. On a destination copy that
is read-only for the sync identity, that update 403'd every run (and, before the
no-clone fix, cloned a new dashboard every run). These tests drive the real
sync handler with the real Dashboards model.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from datadog_sync.model.dashboards import Dashboards
from datadog_sync.utils.base_resource import ResourceConnectionResult
from datadog_sync.utils.resource_utils import CustomClientHTTPError, check_diff
from datadog_sync.utils.resources_handler import ResourcesHandler

SOURCE_ID = "abc-123"
DEST_ID = "dst-old"


def _read_only_error() -> CustomClientHTTPError:
    resp = MagicMock()
    resp.status = 403
    resp.message = "Forbidden"
    return CustomClientHTTPError(resp, message='{"errors": ["This dashboard is read-only"]}')


def _dashboard(**overrides) -> dict:
    body = {"title": "infra", "layout_type": "ordered", "widgets": [], "template_variables": []}
    body.update(overrides)
    return body


def _make_handler(mock_config, source: dict, destination: dict):
    dashboards = Dashboards(mock_config)
    dashboards.connect_resources = MagicMock(return_value=ResourceConnectionResult())
    dashboards._send_action_metrics = AsyncMock()
    mock_config.resources = {"dashboards": dashboards}
    mock_config.state.source["dashboards"][SOURCE_ID] = source
    mock_config.state.destination["dashboards"][SOURCE_ID] = {"id": DEST_ID, **destination}
    mock_config.destination_client = MagicMock()
    mock_config.destination_client.put = AsyncMock(side_effect=_read_only_error())
    mock_config.destination_client.post = AsyncMock(return_value={"id": "dst-new"})
    handler = ResourcesHandler(mock_config)
    handler.worker = MagicMock()
    handler.sorter = MagicMock()
    handler._emit = MagicMock()
    return handler


def _run(handler, runs: int = 3) -> None:
    for _ in range(runs):
        asyncio.run(handler._apply_resource_cb(["dashboards", SOURCE_ID]))


class TestRestrictedRolesComparison:
    @pytest.mark.parametrize(
        "source,destination",
        [
            ({"restricted_roles": []}, {}),
            ({}, {"restricted_roles": []}),
            ({"restricted_roles": None}, {}),
            ({"restricted_roles": None}, {"restricted_roles": []}),
        ],
    )
    def test_empty_forms_compare_equal(self, source, destination):
        assert not check_diff(Dashboards.resource_config, _dashboard(**source), _dashboard(**destination))

    @pytest.mark.parametrize(
        "source,destination",
        [
            ({"restricted_roles": ["role-a"]}, {}),
            ({}, {"restricted_roles": ["role-a"]}),
            ({"restricted_roles": ["role-a"]}, {"restricted_roles": []}),
            ({"restricted_roles": ["role-a"]}, {"restricted_roles": ["role-b"]}),
        ],
    )
    def test_real_role_changes_still_diff(self, source, destination):
        diff = check_diff(Dashboards.resource_config, _dashboard(**source), _dashboard(**destination))
        assert diff
        assert any("restricted_roles" in change.path() for changes in diff.tree.values() for change in changes)

    def test_comparison_does_not_mutate_inputs(self):
        source = _dashboard(restricted_roles=[])
        destination = _dashboard()
        check_diff(Dashboards.resource_config, source, destination)
        assert source["restricted_roles"] == []
        assert "restricted_roles" not in destination


class TestSyncHandlerRestrictedRoles:
    @pytest.mark.parametrize(
        "source,destination",
        [
            (_dashboard(restricted_roles=[]), _dashboard()),
            (_dashboard(), _dashboard(restricted_roles=[])),
        ],
    )
    def test_unchanged_dashboard_is_skipped_without_put(self, mock_config, source, destination):
        """The incident case: only the empty restricted_roles form differs, so a
        read-only copy is never touched — no PUT, no POST, no failure."""
        handler = _make_handler(mock_config, source, destination)

        _run(handler)

        mock_config.destination_client.put.assert_not_awaited()
        mock_config.destination_client.post.assert_not_awaited()
        handler.worker.counter.increment_failure.assert_not_called()
        assert handler.worker.counter.increment_skipped.call_count == 3
        assert mock_config.state.destination["dashboards"][SOURCE_ID]["id"] == DEST_ID

    def test_read_only_copy_with_real_change_fails_and_keeps_mapping(self, mock_config):
        """A real role change against a read-only copy is attempted, reported as
        a 403 failure on every run, and never clones."""
        handler = _make_handler(
            mock_config,
            _dashboard(restricted_roles=["role-a"]),
            _dashboard(restricted_roles=[]),
        )

        _run(handler)

        assert mock_config.destination_client.put.await_count == 3
        mock_config.destination_client.post.assert_not_awaited()
        assert handler.worker.counter.increment_failure.call_count == 3
        failures = [c for c in handler._emit.call_args_list if c.args[3] == "failure"]
        assert len(failures) == 3
        assert all(c.kwargs["failure_class"] == "http_4xx_403" for c in failures)
        assert mock_config.state.destination["dashboards"][SOURCE_ID]["id"] == DEST_ID

    def test_update_payload_keeps_restricted_roles(self, mock_config):
        """Normalization is comparison-only: when another field changes, the PUT
        body still carries the source's restricted_roles as-is."""
        handler = _make_handler(mock_config, _dashboard(title="new", restricted_roles=[]), _dashboard())
        mock_config.destination_client.put = AsyncMock(return_value={"id": DEST_ID, "title": "new"})

        _run(handler, runs=1)

        mock_config.destination_client.put.assert_awaited_once()
        path, body = mock_config.destination_client.put.await_args.args
        assert path == f"/api/v1/dashboard/{DEST_ID}"
        assert body["restricted_roles"] == []
        assert body["title"] == "new"
