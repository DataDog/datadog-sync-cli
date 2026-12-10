"""Only destination creates and built-in role reconciliation need live maps."""

import asyncio
import logging
from collections import Counter
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock

import pytest

from datadog_sync.constants import FALSE, LOGGER_NAME
from datadog_sync.model.roles import BUILTIN_ROLE_NAMES, Roles
from datadog_sync.model.users import Users
from datadog_sync.utils.custom_client import CustomClient, PaginationConfig
from datadog_sync.utils.resources_handler import ResourcesHandler


@pytest.fixture(autouse=True)
def capture_timing_logs(monkeypatch):
    # Other CLI tests can leave this logger in non-propagating JSON mode.
    monkeypatch.setattr(logging.getLogger(LOGGER_NAME), "propagate", True)


def role(name="Custom role", role_id="source-role", permissions=()):
    return {
        "id": role_id,
        "type": "roles",
        "attributes": {"name": name, "description": "current"},
        "relationships": {"permissions": {"data": [{"id": p, "type": "permissions"} for p in permissions]}},
    }


def user(user_id="source-user", name="User"):
    return {
        "id": user_id,
        "type": "users",
        "attributes": {"name": name, "handle": "user@example.invalid", "email": "user@example.invalid"},
        "relationships": {"roles": {"data": [{"id": "source-role", "type": "roles"}]}},
    }


def setup_handler(config, resource_types, rows=None):
    rows = rows or {}
    client = CustomClient("https://example.invalid", {}, 1, 1, False)
    client.default_pagination = PaginationConfig(page_size=2)

    async def get(path, *, params):
        resources = rows.get(path, [])
        size = params["page[size]"]
        start = params["page[number]"] * size
        return {"data": deepcopy(resources[start : start + size]), "meta": {"page": {"total_count": len(resources)}}}

    async def patch(path, body):
        return deepcopy(body)

    client.get = AsyncMock(side_effect=get)
    client.post = AsyncMock()
    client.patch = AsyncMock(side_effect=patch)
    config.destination_client = client
    config.max_workers = 2
    config.cleanup = FALSE
    config.force_missing_dependencies = False
    config.show_progress_bar = False
    config.create_global_downtime = False
    config.refresh_destination_state_before_apply = False
    config.emit_json = False
    config.filters = {}
    config.skip_failed_resource_connections = False
    config.allow_partial_permissions_roles = []
    config.state._minimize_reads = False
    config.resources_arg = resource_types
    config.state.get_all_resources.return_value = {
        (rt, source_id): resource for rt in resource_types for source_id, resource in config.state.source[rt].items()
    }
    roles = Roles(config)
    roles.destination_permissions = {"read": "destination-read", "extra": "destination-extra"}
    users = Users(config)
    users.pagination_config = PaginationConfig(page_size=2)
    config.resources = {"roles": roles, "users": users}
    for resource in config.resources.values():
        resource._send_action_metrics = AsyncMock()
    return ResourcesHandler(config)


def run(handler, command="apply_resources"):
    async def scenario():
        await handler.init_async()
        await getattr(handler, command)()

    asyncio.run(scenario())


def list_calls(config):
    return Counter(call.args[0] for call in config.destination_client.get.await_args_list)


@pytest.mark.parametrize("command", ["apply_resources", "diffs"])
@pytest.mark.parametrize("changed", [False, True])
def test_existing_custom_roles_skip_live_map(mock_config, command, changed, caplog):
    mock_config.state.source["roles"]["source-role"] = role()
    mock_config.state.destination["roles"]["source-role"] = role(role_id="destination-role")
    if changed:
        mock_config.state.source["roles"]["source-role"]["attributes"]["description"] = "changed"
    handler = setup_handler(mock_config, ["roles"])
    with caplog.at_level("INFO", logger=LOGGER_NAME):
        run(handler, command)
    assert list_calls(mock_config) == {}
    assert mock_config.destination_client.patch.await_count == int(changed and command == "apply_resources")
    mock_config.destination_client.post.assert_not_awaited()
    timing = [record.getMessage() for record in caplog.records if "phase=map_existing " in record.getMessage()]
    assert len(timing) == 1
    assert "types=1" in timing[0] and "wall_ms=" in timing[0] and "skipped=True" in timing[0]


def test_missing_role_walks_once_and_matches_last_page_without_duplicate(mock_config, caplog):
    mock_config.state.source["roles"].update({"source-role": role(), "new-role": role("Matched role", "new-role")})
    mock_config.state.destination["roles"]["source-role"] = role(role_id="destination-role")
    rows = [role("Other one", "one"), role("Other two", "two"), role("Matched role", "matched")]
    handler = setup_handler(mock_config, ["roles"], {"/api/v2/roles": rows})
    with caplog.at_level("INFO", logger=LOGGER_NAME):
        run(handler)
    assert list_calls(mock_config) == {"/api/v2/roles": 2}
    assert mock_config.state.destination["roles"]["new-role"]["id"] == "matched"
    mock_config.destination_client.post.assert_not_awaited()
    mock_config.destination_client.patch.assert_not_awaited()
    assert any(
        "phase=map_existing " in record.getMessage() and "skipped=False" in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize("command", ["apply_resources", "diffs"])
@pytest.mark.parametrize("include_roles", [False, True])
@pytest.mark.parametrize("minimize_reads", [False, True])
def test_existing_users_need_neither_map(mock_config, command, include_roles, minimize_reads):
    mock_config.state.source["users"]["source-user"] = user(name="Changed")
    mock_config.state.destination["users"]["source-user"] = user("destination-user")
    mock_config.state.source["roles"]["source-role"] = role()
    mock_config.state.destination["roles"]["source-role"] = role(role_id="destination-role")
    mock_config.state.destination["users"]["source-user"]["relationships"]["roles"]["data"][0][
        "id"
    ] = "destination-role"
    handler = setup_handler(mock_config, ["users", "roles"] if include_roles else ["users"])
    mock_config.state._minimize_reads = minimize_reads
    run(handler, command)
    assert list_calls(mock_config) == {}
    mock_config.destination_client.post.assert_not_awaited()
    assert mock_config.destination_client.patch.await_count == int(command == "apply_resources")
    assert handler.worker.counter.failure == 0
    assert handler.worker.counter.skipped_missing_deps_by_type == {}


@pytest.mark.parametrize("existing_handle", [False, True])
def test_missing_user_walks_once_and_preserves_create_matching(mock_config, existing_handle):
    mock_config.state.source["users"]["source-user"] = user()
    mock_config.state.destination["roles"]["source-role"] = role(role_id="destination-role")
    destination = user("destination-user")
    destination["relationships"]["roles"]["data"][0]["id"] = "destination-role"
    rows = [user("other-one"), user("other-two")]
    for index, row in enumerate(rows):
        row["attributes"]["handle"] = f"other-{index}@example.invalid"
    if existing_handle:
        rows.append(destination)
    else:
        other = user("other-three")
        other["attributes"]["handle"] = "other-3@example.invalid"
        rows.append(other)
    handler = setup_handler(mock_config, ["users"], {"/api/v2/users": rows})
    mock_config.destination_client.post.return_value = {"data": destination}
    run(handler)
    assert list_calls(mock_config) == {"/api/v2/users": 2}
    assert mock_config.destination_client.post.await_count == int(not existing_handle)
    mock_config.destination_client.patch.assert_not_awaited()
    assert mock_config.state.destination["users"]["source-user"]["id"] == "destination-user"
    assert handler.worker.counter.failure == 0


@pytest.mark.parametrize("command", ["apply_resources", "diffs"])
@pytest.mark.parametrize("role_name", sorted(BUILTIN_ROLE_NAMES))
@pytest.mark.parametrize("state_present", [False, True])
@pytest.mark.parametrize("minimize_reads", [False, True])
def test_builtin_roles_still_walk_and_reconcile_permissions(
    mock_config, command, role_name, state_present, minimize_reads
):
    mock_config.state.source["roles"]["source-role"] = role(role_name, permissions=("read", "extra"))
    destination = role(role_name, "destination-role", permissions=("destination-read",))
    if state_present:
        mock_config.state.destination["roles"]["source-role"] = deepcopy(destination)
    handler = setup_handler(mock_config, ["roles"], {"/api/v2/roles": [destination]})
    mock_config.state._minimize_reads = minimize_reads
    run(handler, command)
    assert list_calls(mock_config) == {"/api/v2/roles": 1}
    assert len(mock_config.state.source["roles"]["source-role"]["relationships"]["permissions"]["data"]) == 1
    mock_config.destination_client.post.assert_not_awaited()
    mock_config.destination_client.patch.assert_not_awaited()
    if command == "apply_resources":
        assert mock_config.state.destination["roles"]["source-role"]["id"] == "destination-role"
    assert handler.worker.counter.failure == 0


def test_missing_managed_role_still_matches_without_mutation(mock_config):
    mock_config.state.source["roles"]["source-role"] = role()
    destination = role(role_id="destination-role")
    destination["attributes"]["managed"] = True
    handler = setup_handler(mock_config, ["roles"], {"/api/v2/roles": [destination]})
    run(handler)
    assert list_calls(mock_config) == {"/api/v2/roles": 1}
    assert mock_config.state.destination["roles"]["source-role"]["id"] == "destination-role"
    mock_config.destination_client.post.assert_not_awaited()
    mock_config.destination_client.patch.assert_not_awaited()


@pytest.mark.parametrize("role_name", ["Custom role", *sorted(BUILTIN_ROLE_NAMES)])
@pytest.mark.parametrize("minimize_reads", [False, True])
def test_dependency_only_role_missing_state_still_walks_before_user_update(mock_config, role_name, minimize_reads):
    mock_config.state.source["users"]["source-user"] = user(name="Changed")
    mock_config.state.destination["users"]["source-user"] = user("destination-user")
    mock_config.state.source["roles"]["source-role"] = role(role_name)
    destination_role = role(role_name, "destination-role")
    handler = setup_handler(mock_config, ["users"], {"/api/v2/roles": [destination_role]})
    mock_config.state._minimize_reads = minimize_reads
    run(handler)
    assert ("roles", "source-role") not in handler._dependency_graph
    assert ("roles", "source-role") in handler._dependency_graph[("users", "source-user")]
    assert list_calls(mock_config) == {"/api/v2/roles": 1}
    assert mock_config.state.destination["roles"]["source-role"]["id"] == "destination-role"
    mock_config.destination_client.post.assert_awaited_once_with(
        "/api/v2/roles/destination-role/users", {"data": {"id": "destination-user", "type": "users"}}
    )
    assert handler.worker.counter.failure == 0


@pytest.mark.parametrize("command", ["apply_resources", "diffs"])
@pytest.mark.parametrize("role_name", ["Custom role", *sorted(BUILTIN_ROLE_NAMES)])
@pytest.mark.parametrize("minimize_reads", [False, True])
def test_lazy_loaded_role_dependency_only_maps_applied_builtins(mock_config, command, role_name, minimize_reads):
    mock_config.state.source["users"]["source-user"] = user(name="Changed")
    mock_config.state.destination["users"]["source-user"] = user("destination-user")
    mock_config.state.destination["users"]["source-user"]["relationships"]["roles"]["data"][0][
        "id"
    ] = "destination-role"
    destination_role = role(role_name, "destination-role", permissions=("destination-read",))
    handler = setup_handler(mock_config, ["users"], {"/api/v2/roles": [destination_role]})
    mock_config.state._minimize_reads = minimize_reads

    def load_role(resource_type, source_id):
        assert (resource_type, source_id) == ("roles", "source-role")
        mock_config.state.source["roles"][source_id] = role(role_name, permissions=("read", "extra"))
        mock_config.state.destination["roles"][source_id] = deepcopy(destination_role)

    mock_config.state.ensure_resource_loaded.side_effect = load_role
    run(handler, command)
    assert ("roles", "source-role") in handler._dependency_graph[("users", "source-user")]
    needs_live_lookup = role_name in BUILTIN_ROLE_NAMES and not minimize_reads and command == "apply_resources"
    assert list_calls(mock_config) == ({"/api/v2/roles": 1} if needs_live_lookup else {})
    assert all("filter" in call.kwargs["params"] for call in mock_config.destination_client.get.await_args_list)
    mock_config.state.ensure_resource_loaded.assert_called_once_with("roles", "source-role")
    if minimize_reads:
        # Dependency-only roles are ID lookups, not permission-reconciliation work.
        assert len(mock_config.state.source["roles"]["source-role"]["relationships"]["permissions"]["data"]) == 2
    mock_config.destination_client.post.assert_not_awaited()
    assert handler.worker.counter.failure == 0


def test_dependency_only_missing_user_still_needs_handle_map(mock_config):
    mock_config.state.source["users"]["source-user"] = user()
    destination = user("destination-user")
    handler = setup_handler(mock_config, ["users"], {"/api/v2/users": [destination]})
    handler._dependency_graph = {("other", "parent"): {("users", "source-user")}}

    async def scenario():
        await handler.init_async()
        await handler._map_existing_resources({"users"})

    asyncio.run(scenario())
    assert list_calls(mock_config) == {"/api/v2/users": 1}
    assert mock_config.resources["users"]._existing_resources_map["user@example.invalid"]["id"] == "destination-user"


def test_filtered_missing_and_builtin_roles_do_not_force_walk(mock_config):
    mock_config.state.source["roles"].update(
        {
            "source-role": role(),
            "filtered-missing": role("Filtered custom", "filtered-missing"),
            "filtered-builtin": role("Datadog Admin Role", "filtered-builtin"),
        }
    )
    mock_config.state.destination["roles"]["source-role"] = role(role_id="destination-role")
    handler = setup_handler(mock_config, ["roles"])
    mock_config.resources["roles"].filter = MagicMock(side_effect=lambda resource: resource["id"] == "source-role")
    run(handler)
    assert list_calls(mock_config) == {}
    assert handler.worker.counter.filtered == 2
