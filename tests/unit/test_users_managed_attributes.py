# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock

import pytest

from datadog_sync.model.roles import Roles
from datadog_sync.model.users import Users
from datadog_sync.utils.base_resource import ResourceConnectionResult
from datadog_sync.utils.resource_utils import prep_resource
from datadog_sync.utils.resources_handler import ResourcesHandler


def _user(user_id):
    return {
        "id": user_id,
        "type": "users",
        "attributes": {
            "name": "User",
            "email": "user@example.com",
            "disabled": False,
            "handle": "user@example.com",
            "service_account": False,
        },
        "relationships": {"roles": {"data": []}},
    }


@pytest.mark.parametrize("extra_side", ["source", "destination"])
@pytest.mark.parametrize("change", [None, ("name", "Updated"), ("email", "new@example.com"), ("disabled", True)])
def test_apply_users_ignores_unknown_attributes_but_updates_managed_changes(mock_config, extra_side, change):
    source = _user("source-id")
    destination = _user("destination-id")
    extra_user = source if extra_side == "source" else destination
    extra_user["attributes"].update({"is_access_configurable_bot": False, "future_api_attribute": "ignored"})
    if change:
        source["attributes"][change[0]] = change[1]
    original_source = deepcopy(source)
    original_destination = deepcopy(destination)
    model = Users(mock_config)
    model.connect_resources = MagicMock(return_value=ResourceConnectionResult())
    model._send_action_metrics = AsyncMock()
    mock_config.destination_client.patch = AsyncMock(return_value={"data": _user("destination-id")})
    mock_config.resources = {"users": model}
    mock_config.state.source["users"]["source-id"] = source
    mock_config.state.destination["users"]["source-id"] = destination
    handler = ResourcesHandler(mock_config)
    handler.worker = MagicMock()
    handler.sorter = MagicMock()
    handler._emit = MagicMock()

    asyncio.run(handler._apply_resource_cb(["users", "source-id"]))

    handler.worker.counter.increment_failure.assert_not_called()
    assert source == original_source
    assert destination == original_destination
    if change:
        mock_config.destination_client.patch.assert_awaited_once_with(
            "/api/v2/users/destination-id",
            {
                "data": {
                    "id": "destination-id",
                    "type": "users",
                    "attributes": {key: source["attributes"][key] for key in ("name", "email", "disabled")},
                }
            },
        )
        handler.worker.counter.increment_success.assert_called_once()
    else:
        mock_config.destination_client.patch.assert_not_awaited()
        handler.worker.counter.increment_skipped.assert_called_once()
        assert "No differences detected" in mock_config.logger.info.call_args.args[0]


def test_prep_users_preserves_routing_attributes_and_role_relationships():
    resource = _user("source-id")
    resource["relationships"]["roles"]["data"] = [{"id": "role-id", "type": "roles"}]
    expected = deepcopy(resource)
    expected.pop("id")
    resource["attributes"]["future_api_attribute"] = "ignored"

    prep_resource(Users.resource_config, resource)

    assert resource == expected


def test_prep_other_resource_preserves_unknown_attributes():
    resource = {"type": "roles", "attributes": {"name": "Role", "future_api_attribute": "preserved"}}
    expected = deepcopy(resource)

    prep_resource(Roles.resource_config, resource)

    assert resource == expected
