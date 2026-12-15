# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

import asyncio
import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from datadog_sync.constants import AWS_CONFIG_PROPERTIES, AZURE_CONFIG_PROPERTIES, GCS_CONFIG_PROPERTIES, Command
from datadog_sync.utils import log
from datadog_sync.utils.configuration import build_config
from datadog_sync.utils.custom_client import CustomClient


@pytest.fixture(autouse=True)
def reset_banner_logging(monkeypatch):
    monkeypatch.setattr(log, "_logged_messages", set(), raising=False)
    logger = logging.getLogger("datadog_sync_cli")
    handlers, level, propagate = logger.handlers[:], logger.level, logger.propagate
    yield
    logger.handlers[:] = handlers
    logger.setLevel(level)
    logger.propagate = propagate


@pytest.mark.parametrize("emit_json", [False, True])
def test_client_banners_once_across_two_sessions(caplog, capsys, emit_json):
    caplog.set_level(logging.INFO, logger="datadog_sync_cli")
    log.Log(False, emit_json=emit_json)
    with (
        patch("datadog_sync.utils.custom_client.aiohttp.ClientSession"),
        patch("datadog_sync.utils.custom_client.aiohttp.TCPConnector"),
    ):
        for _ in range(2):
            client = CustomClient(None, {}, 300, 30, True, verify_ssl=False)
            asyncio.run(client._init_session())
            assert client.verify_ssl is False
            assert client.metrics_available is False
    expected = {
        "WARNING: SSL certificate verification is disabled. "
        "This is insecure and should only be used in trusted environments.": "info",
        "Metrics disabled: /api/v2/series endpoint requires DD-API-KEY and DD-APPLICATION-KEY headers. "
        "Provide --source-api-key/--source-app-key to enable metrics.": "warning",
    }
    if emit_json:
        records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        actual = [(r["message"], r["level"]) for r in records if r["message"] in expected]
    else:
        actual = [(r.getMessage(), r.levelname.lower()) for r in caplog.records if r.getMessage() in expected]
    assert sorted(actual) == sorted(expected.items())


@pytest.mark.parametrize(
    "storage_type,provider,properties",
    [
        ("s3", "AWS", AWS_CONFIG_PROPERTIES),
        ("gcs", "GCS", GCS_CONFIG_PROPERTIES),
        ("azure", "Azure", AZURE_CONFIG_PROPERTIES),
    ],
)
@pytest.mark.parametrize("emit_json", [False, True])
def test_configuration_banners_once_across_two_loads(caplog, capsys, storage_type, provider, properties, emit_json):
    caplog.set_level(logging.INFO, logger="datadog_sync_cli")
    resource = MagicMock()
    resource.init_async = AsyncMock()
    with (
        patch("datadog_sync.utils.configuration.State"),
        patch("datadog_sync.utils.configuration.init_resources", return_value={"monitors": resource}),
        patch.object(CustomClient, "_init_session", new_callable=AsyncMock),
    ):
        for _ in range(2):
            config = build_config(
                Command.DIFFS,
                storage_type=storage_type,
                resources="monitors",
                emit_json=emit_json,
                validate=False,
                verify_ddr_status=False,
                send_metrics=False,
            )
            asyncio.run(config.init_async(Command.DIFFS))
    expected = {
        "Source authentication: No credentials provided": "warning",
        "Destination authentication: No credentials provided": "warning",
        "DDR verification skipped.": "info",
        **{f"Missing {provider} configuration parameter: {name}": "info" for name in properties},
    }
    if emit_json:
        records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        actual = [(r["message"], r["level"]) for r in records if r["message"] in expected]
    else:
        actual = [(r.getMessage(), r.levelname.lower()) for r in caplog.records if r.getMessage() in expected]
    assert sorted(actual) == sorted(expected.items())
