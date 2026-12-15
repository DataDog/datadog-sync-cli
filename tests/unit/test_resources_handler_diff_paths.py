# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2026 Datadog, Inc.

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from datadog_sync.utils.base_resource import ResourceConfig, ResourceConnectionResult
from datadog_sync.utils.resources_handler import ResourcesHandler


@pytest.mark.parametrize(
    "source,destination,paths",
    [
        (
            {"variables": [{"pattern": "source-secret"}, {"pattern": "another-source-secret"}]},
            {"variables": [{"pattern": "destination-secret"}, {"pattern": "another-destination-secret"}]},
            ["root['variables']['pattern']"],
        ),
        ({}, {"password": "destination-secret"}, ["root['password']"]),
        ({"password": "source-secret"}, {}, ["root['password']"]),
        ({"tokens": []}, {"tokens": ["destination-secret"]}, ["root['tokens']"]),
        ({"password": "source-secret"}, {"password": 123456789}, ["root['password']"]),
        (
            {f"field_{i:02}": "source-secret" for i in range(25)},
            {f"field_{i:02}": "destination-secret" for i in range(25)},
            [f"root['field_{i:02}']" for i in range(20)],
        ),
    ],
)
def test_apply_logs_only_deduplicated_capped_diff_paths(mock_config, source, destination, paths):
    model = MagicMock()
    model.resource_config = ResourceConfig(base_path="", deep_diff_config={"ignore_order": False})
    model.connect_resources.return_value = ResourceConnectionResult()
    model._pre_resource_action_hook = AsyncMock()
    model._update_resource = AsyncMock()
    model._send_action_metrics = AsyncMock()
    mock_config.resources = {"example": model}
    mock_config.state.source["example"]["resource-id"] = source
    mock_config.state.destination["example"]["resource-id"] = destination
    handler = ResourcesHandler(mock_config)
    handler.worker = MagicMock()
    handler.sorter = MagicMock()
    handler._emit = MagicMock()

    asyncio.run(handler._apply_resource_cb(["example", "resource-id"]))

    model._update_resource.assert_awaited_once()
    mock_config.logger.info.assert_called_once_with(f"example resource-id: updating, diff paths: {paths}")
    log = str(mock_config.logger.info.call_args)
    assert "secret" not in log
    assert "123456789" not in log
    assert "[0]" not in log
    assert "[1]" not in log
