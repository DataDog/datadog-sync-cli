# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

import asyncio
import copy
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from datadog_sync.model.security_monitoring_rules import SecurityMonitoringRules
from datadog_sync.utils.resource_utils import CustomClientHTTPError, SkipResource, prep_resource


def _rule():
    return {"name": "rule", "isDefault": False, "cases": [{"status": "info", "condition": "a > 0"}]}


def _create(body):
    error = CustomClientHTTPError(MagicMock(status=400, message="Bad Request"))
    error.args = ("400 Bad Request - " + json.dumps(body),)
    config = MagicMock()
    config.destination_client.post = AsyncMock(side_effect=error)
    model = SecurityMonitoringRules(config)
    model._existing_resources_map = {}
    return asyncio.run(model.create_resource("id", _rule()))


def test_case_conditions_are_sent_to_the_destination():
    model = SecurityMonitoringRules(MagicMock())
    resource = copy.deepcopy(_rule())

    prep_resource(model.resource_config, resource)

    assert resource["cases"] == _rule()["cases"]


def test_unexpected_400_body_reports_the_api_error():
    with pytest.raises(CustomClientHTTPError, match="Invalid rule condition"):
        _create({"error": {"code": "InvalidArgument", "message": "Invalid rule condition"}})


def test_known_error_is_still_skipped():
    with pytest.raises(SkipResource):
        _create({"errors": ["Invalid rule configuration"]})
