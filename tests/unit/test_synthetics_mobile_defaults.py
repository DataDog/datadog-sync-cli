# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2026 Datadog, Inc.

"""Shared mobile samples must keep the same app/version IDs across orgs."""

import asyncio
from collections import defaultdict
from unittest.mock import AsyncMock, MagicMock

import pytest

from datadog_sync.model.synthetics_mobile_applications import SyntheticsMobileApplications
from datadog_sync.model.synthetics_mobile_applications_versions import SyntheticsMobileApplicationsVersions
from datadog_sync.utils.resource_utils import SkipResource
from datadog_sync.utils.resources_handler import ResourcesHandler


SAMPLES = [
    ("00000000-0000-0000-0000-000000000000", "00000000-0000-0000-0000-000000000001"),
    ("00000000-0000-0000-0000-000000000010", "00000000-0000-0000-0000-000000000011"),
]
MODELS = [SyntheticsMobileApplications, SyntheticsMobileApplicationsVersions]


def make_resource(model):
    config = MagicMock()
    config.source_client = AsyncMock()
    config.destination_client = AsyncMock()
    config.state.source = defaultdict(dict)
    config.state.destination = defaultdict(dict)
    resource = model(config)
    if model is SyntheticsMobileApplicationsVersions:
        resource._create_mobile_version = AsyncMock()
    return resource, config


def sample_record(model, app_id, version_id):
    if model is SyntheticsMobileApplications:
        return app_id, {"id": app_id, "name": "Shopist sample", "versions": [{"id": version_id}]}
    return version_id, {"id": version_id, "application_id": app_id, "version_name": "sample", "is_latest": True}


@pytest.mark.parametrize("app_id,version_id", SAMPLES)
@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("action", ["create", "update"])
def test_shared_sample_adopts_destination_without_copying_binary(model, app_id, version_id, action):
    resource, config = make_resource(model)
    source_id, destination = sample_record(model, app_id, version_id)
    config.destination_client.get.return_value = destination
    if action == "update":
        # Repair mappings created by older versions without deleting those clones.
        config.state.destination[resource.resource_type][source_id] = {"id": "previous-clone"}
    asyncio.run(getattr(resource, f"_{action}_resource")(source_id, {"name": "source metadata"}))

    assert config.state.destination[resource.resource_type][source_id] == destination
    config.destination_client.get.assert_awaited_once_with(f"{resource.resource_config.base_path}/{source_id}")
    config.destination_client.post.assert_not_awaited()
    config.destination_client.put.assert_not_awaited()
    config.destination_client.delete.assert_not_awaited()
    assert config.source_client.mock_calls == []
    if model is SyntheticsMobileApplicationsVersions:
        resource._create_mobile_version.assert_not_awaited()


@pytest.mark.parametrize("app_id,version_id", SAMPLES)
@pytest.mark.parametrize("model", MODELS)
def test_shared_sample_cleanup_does_not_delete_or_forget_mapping(model, app_id, version_id):
    resource, config = make_resource(model)
    source_id, destination = sample_record(model, app_id, version_id)
    config.state.destination[resource.resource_type][source_id] = destination
    with pytest.raises(SkipResource, match="managed by Datadog"):
        asyncio.run(resource._delete_resource(source_id))

    config.destination_client.delete.assert_not_awaited()
    assert config.state.destination[resource.resource_type][source_id] == destination


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("response", [None, [], {}, {"id": "unexpected-id"}])
def test_invalid_shared_sample_response_does_not_record_success_or_clone(model, response):
    resource, config = make_resource(model)
    app_id, version_id = SAMPLES[0]
    source_id, _ = sample_record(model, app_id, version_id)
    config.destination_client.get.return_value = response
    with pytest.raises(ValueError, match="Unexpected shared mobile resource"):
        asyncio.run(resource._create_resource(source_id, {}))

    assert source_id not in config.state.destination[resource.resource_type]
    config.destination_client.post.assert_not_awaited()


@pytest.mark.parametrize("application_id", [None, "unexpected-app"])
def test_shared_version_requires_matching_shared_application(application_id):
    resource, config = make_resource(SyntheticsMobileApplicationsVersions)
    _, version_id = SAMPLES[0]
    config.destination_client.get.return_value = {"id": version_id, "application_id": application_id}
    with pytest.raises(ValueError, match="Unexpected application"):
        asyncio.run(resource._create_resource(version_id, {}))

    assert version_id not in config.state.destination[resource.resource_type]
    resource._create_mobile_version.assert_not_awaited()
    config.destination_client.post.assert_not_awaited()


@pytest.mark.parametrize("model", MODELS)
def test_shared_sample_read_failure_preserves_existing_mapping(model):
    resource, config = make_resource(model)
    app_id, version_id = SAMPLES[0]
    source_id, _ = sample_record(model, app_id, version_id)
    previous = {"id": "previous-clone"}
    config.state.destination[resource.resource_type][source_id] = previous
    config.destination_client.get.side_effect = RuntimeError("destination read failed")
    with pytest.raises(RuntimeError, match="destination read failed"):
        asyncio.run(resource._update_resource(source_id, {}))

    assert config.state.destination[resource.resource_type][source_id] == previous
    config.destination_client.post.assert_not_awaited()
    config.destination_client.put.assert_not_awaited()


def test_custom_application_still_uses_normal_create_update_and_delete():
    resource, config = make_resource(SyntheticsMobileApplications)
    source_id = "customer-app"
    created = {"id": "destination-app", "name": "Custom app"}
    config.destination_client.post.return_value = created
    asyncio.run(resource._create_resource(source_id, {"name": "Custom app", "versions": [{"id": "version"}]}))
    config.destination_client.post.assert_awaited_once_with(resource.resource_config.base_path, {"name": "Custom app"})
    assert config.state.destination[resource.resource_type][source_id] == created

    updated = {"id": "destination-app", "name": "Renamed"}
    config.destination_client.put.return_value = updated
    asyncio.run(resource._update_resource(source_id, {"name": "Renamed", "framework": "native", "platform": "android"}))
    config.destination_client.put.assert_awaited_once_with(
        f"{resource.resource_config.base_path}/destination-app", {"name": "Renamed"}
    )
    asyncio.run(resource._delete_resource(source_id))
    config.destination_client.delete.assert_awaited_once_with(f"{resource.resource_config.base_path}/destination-app")
    assert source_id not in config.state.destination[resource.resource_type]


def test_custom_version_still_uploads_and_uses_normal_create_update_and_delete():
    resource, config = make_resource(SyntheticsMobileApplicationsVersions)
    source_id = "customer-version"
    resource._create_mobile_version.return_value = ("application.apk", "destination-app")
    body = {"application_id": "destination-app", "version_name": "v1", "is_latest": False}
    created = dict(body, id="destination-version", file_name="application.apk")
    config.destination_client.post.return_value = created
    asyncio.run(resource._create_resource(source_id, body.copy()))
    resource._create_mobile_version.assert_awaited_once_with(source_id, dict(body, file_name="application.apk"))
    config.destination_client.post.assert_awaited_once_with(
        resource.resource_config.base_path, dict(body, file_name="application.apk")
    )
    assert config.state.destination[resource.resource_type][source_id] == created

    updated = dict(created, version_name="v2", is_latest=True)
    config.destination_client.put.return_value = updated
    asyncio.run(resource._update_resource(source_id, updated.copy()))
    config.destination_client.put.assert_awaited_once_with(
        f"{resource.resource_config.base_path}/destination-version", {"version_name": "v2", "is_latest": True}
    )
    asyncio.run(resource._delete_resource(source_id))
    config.destination_client.delete.assert_awaited_once_with(
        f"{resource.resource_config.base_path}/destination-version"
    )
    assert source_id not in config.state.destination[resource.resource_type]


@pytest.mark.parametrize("app_id,version_id", SAMPLES)
@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("previous_id", [None, "previous-clone", "shared"])
def test_apply_reconciles_shared_id_even_when_metadata_has_no_diff(model, app_id, version_id, previous_id):
    resource, config = make_resource(model)
    source_id, destination = sample_record(model, app_id, version_id)
    config.state.source[resource.resource_type][source_id] = destination.copy()
    if previous_id is not None:
        config.state.destination[resource.resource_type][source_id] = dict(
            destination, id=source_id if previous_id == "shared" else previous_id
        )
    config.destination_client.get.return_value = destination
    config.resources = {resource.resource_type: resource}
    resource._send_action_metrics = AsyncMock()
    handler = ResourcesHandler(config)
    handler.worker = MagicMock()
    handler.sorter = MagicMock()
    handler._emit = MagicMock()

    asyncio.run(handler._apply_resource_cb([resource.resource_type, source_id]))

    assert config.state.destination[resource.resource_type][source_id] == destination
    handler.worker.counter.increment_failure.assert_not_called()
    handler.worker.counter.increment_skipped.assert_called_once()
    config.destination_client.post.assert_not_awaited()
    config.destination_client.put.assert_not_awaited()
    config.destination_client.delete.assert_not_awaited()
    assert config.source_client.mock_calls == []
