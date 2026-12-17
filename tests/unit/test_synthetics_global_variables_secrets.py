# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock

import pytest

from datadog_sync.constants import Status
from datadog_sync.model.synthetics_global_variables import SyntheticsGlobalVariables
from datadog_sync.utils.base_resource import ResourceConnectionResult
from datadog_sync.utils.resource_utils import (
    FAILURE_CLASS_SECRET_VALUE_UNAVAILABLE,
    CustomClientHTTPError,
    SecretValueUnavailable,
)
from datadog_sync.utils.resources_handler import ResourcesHandler


REASON = "secret value unavailable: clear value could not be read from source"
RESOURCE_TYPE = "synthetics_global_variables"


def _setup(mock_config, mode, secure=True):
    source = {
        "id": "src",
        "name": "EXAMPLE",
        "type": "variable",
        "description": "source description",
        "value": {"secure": secure},
    }
    if not secure:
        source["value"]["value"] = "plain value"
    destination = deepcopy(source)
    destination["id"] = "dst"
    if mode == "update":
        destination["description"] = "old description"
    model = SyntheticsGlobalVariables(mock_config)
    model.connect_resources = MagicMock(return_value=ResourceConnectionResult())
    model._send_action_metrics = AsyncMock()
    mock_config.resources = {RESOURCE_TYPE: model}
    mock_config.state.source[RESOURCE_TYPE]["src"] = deepcopy(source)
    if mode in ("update", "unchanged"):
        mock_config.state.destination[RESOURCE_TYPE]["src"] = deepcopy(destination)
    elif mode == "mapped":
        model._existing_resources_map = {"EXAMPLE:variable": deepcopy(destination)}
    mock_config.destination_client.post = AsyncMock(return_value=deepcopy(destination))
    mock_config.destination_client.put = AsyncMock(return_value=deepcopy(destination))
    handler = ResourcesHandler(mock_config)
    handler.worker = MagicMock()
    handler.sorter = MagicMock()
    handler._emit = MagicMock()
    return model, handler, source, destination


@pytest.mark.parametrize("mode", ["create", "update", "unchanged", "mapped"])
@pytest.mark.parametrize("unreadable", ["http", "missing"])
def test_unreadable_secret_fails_every_run(mock_config, mode, unreadable):
    model, handler, source, destination = _setup(mock_config, mode)
    if unreadable == "http":
        error = CustomClientHTTPError(MagicMock(status=403, message="forbidden"), "private response")
        mock_config.source_client.get = AsyncMock(side_effect=error)
    else:
        mock_config.source_client.get = AsyncMock(return_value={"value": {"other": "private response"}})

    for run in range(2):
        asyncio.run(handler._apply_resource_cb([RESOURCE_TYPE, "src"]))
        assert handler.worker.counter.increment_failure.call_count == run + 1
        handler.worker.counter.increment_success.assert_not_called()
        handler.worker.counter.increment_skipped.assert_not_called()
        assert handler._emit.call_args.args == (RESOURCE_TYPE, "src", "sync", "failure")
        assert handler._emit.call_args.kwargs["reason"] == REASON
        assert model._send_action_metrics.call_args.args[-1] == Status.FAILURE.value
        assert handler._emit.call_args.kwargs["failure_class"] == FAILURE_CLASS_SECRET_VALUE_UNAVAILABLE

    mock_config.destination_client.put.assert_not_awaited()
    if mode == "create":
        mock_config.destination_client.post.assert_awaited_once()
        assert mock_config.destination_client.post.call_args.args[1]["value"]["value"] == "SECRET"
        assert mock_config.state.destination[RESOURCE_TYPE]["src"]["id"] == "dst"
        assert "value" not in mock_config.state.destination[RESOURCE_TYPE]["src"]["value"]
    else:
        mock_config.destination_client.post.assert_not_awaited()
        assert mock_config.state.destination[RESOURCE_TYPE]["src"] == destination
    assert mock_config.state.source[RESOURCE_TYPE]["src"] == source
    logs = str(mock_config.logger.mock_calls)
    assert REASON in logs
    assert "private response" not in logs


@pytest.mark.parametrize("secure", [True, False])
@pytest.mark.parametrize("mode", ["create", "update", "unchanged", "mapped"])
def test_readable_and_non_secure_behaviour_is_preserved(mock_config, mode, secure):
    model, handler, source, destination = _setup(mock_config, mode, secure=secure)
    mock_config.source_client.get = AsyncMock(return_value={"value": {"value": "clear value"}})

    asyncio.run(handler._apply_resource_cb([RESOURCE_TYPE, "src"]))

    handler.worker.counter.increment_failure.assert_not_called()
    if mode == "unchanged":
        handler.worker.counter.increment_skipped.assert_called_once()
        mock_config.destination_client.post.assert_not_awaited()
        mock_config.destination_client.put.assert_not_awaited()
    else:
        handler.worker.counter.increment_success.assert_called_once()
        client = mock_config.destination_client
        write = client.post if mode == "create" else client.put
        write.assert_awaited_once()
        expected = deepcopy(source)
        expected.pop("id")
        if secure:
            expected["value"]["value"] = "clear value"
        assert write.call_args.args[1] == expected
        assert "clear value" not in str(mock_config.state.destination)
    if not secure:
        mock_config.source_client.get.assert_not_awaited()
    assert mock_config.state.source[RESOURCE_TYPE]["src"] == source
    assert "clear value" not in str(mock_config.logger.mock_calls)


def test_direct_update_with_unreadable_secret_does_not_write(mock_config):
    model, handler, source, destination = _setup(mock_config, "update")
    mock_config.source_client.get = AsyncMock(return_value={})

    with pytest.raises(SecretValueUnavailable, match=REASON):
        asyncio.run(model.update_resource("src", source))

    mock_config.destination_client.put.assert_not_awaited()
    assert mock_config.state.destination[RESOURCE_TYPE]["src"] == destination


def test_non_secure_missing_value_preserves_placeholder_fallback(mock_config):
    model, handler, source, destination = _setup(mock_config, "create", secure=False)
    del mock_config.state.source[RESOURCE_TYPE]["src"]["value"]["value"]
    mock_config.source_client.get = AsyncMock(return_value={})

    asyncio.run(handler._apply_resource_cb([RESOURCE_TYPE, "src"]))

    handler.worker.counter.increment_failure.assert_not_called()
    handler.worker.counter.increment_success.assert_called_once()
    assert mock_config.destination_client.post.call_args.args[1]["value"]["value"] == "SECRET"


@pytest.mark.parametrize("failed_repair", [False, True])
def test_created_placeholder_is_repaired_once_when_secret_becomes_readable(mock_config, failed_repair):
    model, handler, source, destination = _setup(mock_config, "create")
    mock_config.source_client.get = AsyncMock(return_value={})

    asyncio.run(handler._apply_resource_cb([RESOURCE_TYPE, "src"]))

    saved = mock_config.state.destination[RESOURCE_TYPE]["src"]
    assert saved["_secret_value_placeholder"] is True
    assert "value" not in saved["value"]
    mock_config.source_client.get = AsyncMock(return_value={"value": {"value": "EXAMPLE_REPAIRED_SECRET"}})
    if failed_repair:
        mock_config.destination_client.put.side_effect = CustomClientHTTPError(
            MagicMock(status=500, message="error"), "private response"
        )
        asyncio.run(handler._apply_resource_cb([RESOURCE_TYPE, "src"]))
        assert saved["_secret_value_placeholder"] is True
        mock_config.destination_client.put.side_effect = None
        mock_config.destination_client.put.reset_mock()

    asyncio.run(handler._apply_resource_cb([RESOURCE_TYPE, "src"]))

    mock_config.destination_client.put.assert_awaited_once()
    payload = mock_config.destination_client.put.call_args.args[1]
    assert payload["value"]["value"] == "EXAMPLE_REPAIRED_SECRET"
    assert "_secret_value_placeholder" not in payload
    assert "_secret_value_placeholder" not in saved
    assert saved == destination
    assert mock_config.state.source[RESOURCE_TYPE]["src"] == source
    assert "EXAMPLE_REPAIRED_SECRET" not in str(mock_config.state.destination)
    assert "EXAMPLE_REPAIRED_SECRET" not in str(mock_config.logger.mock_calls)

    asyncio.run(handler._apply_resource_cb([RESOURCE_TYPE, "src"]))

    mock_config.destination_client.post.assert_awaited_once()
    mock_config.destination_client.put.assert_awaited_once()
    handler.worker.counter.increment_skipped.assert_called_once()


@pytest.mark.parametrize("mode", ["create", "update", "unchanged", "mapped"])
def test_fido_does_not_fetch_or_report_unused_secret(mock_config, mode):
    model, handler, source, destination = _setup(mock_config, mode)
    mock_config.state.source[RESOURCE_TYPE]["src"]["is_fido"] = True
    if mode in ("update", "unchanged"):
        mock_config.state.destination[RESOURCE_TYPE]["src"]["is_fido"] = True
    mock_config.source_client.get = AsyncMock(return_value={})

    asyncio.run(handler._apply_resource_cb([RESOURCE_TYPE, "src"]))

    mock_config.source_client.get.assert_not_awaited()
    handler.worker.counter.increment_failure.assert_not_called()
    if mode == "unchanged":
        handler.worker.counter.increment_skipped.assert_called_once()
    else:
        handler.worker.counter.increment_success.assert_called_once()
        client = mock_config.destination_client
        write = client.post if mode == "create" else client.put
        write.assert_awaited_once()
        assert "value" not in write.call_args.args[1]


def test_secure_value_already_readable_does_not_fetch_clear_endpoint(mock_config):
    model, handler, source, destination = _setup(mock_config, "update")
    mock_config.state.source[RESOURCE_TYPE]["src"]["value"]["value"] = "clear value"
    mock_config.source_client.get = AsyncMock(return_value={})

    asyncio.run(handler._apply_resource_cb([RESOURCE_TYPE, "src"]))

    mock_config.source_client.get.assert_not_awaited()
    handler.worker.counter.increment_failure.assert_not_called()
    assert mock_config.destination_client.put.call_args.args[1]["value"]["value"] == "clear value"
    assert "clear value" not in str(mock_config.state.destination)
