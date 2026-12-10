"""Explicit full maps and lazy per-resource lookups must remain fail-closed."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from datadog_sync.constants import FALSE
from datadog_sync.model.roles import Roles
from datadog_sync.utils.base_resource import ResourceConnectionResult
from datadog_sync.utils import custom_client
from datadog_sync.utils.custom_client import CustomClient, PaginationConfig
from datadog_sync.utils.resource_utils import CustomClientHTTPError
from datadog_sync.utils.resources_handler import ResourcesHandler


@pytest.fixture(autouse=True)
def no_pagination_wait(monkeypatch):
    elapsed = [0.0]

    async def sleep(delay):
        elapsed[0] += delay

    monkeypatch.setattr(custom_client, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    monkeypatch.setattr(custom_client.asyncio, "sleep", AsyncMock(side_effect=sleep))


def role(name, role_id="destination-role", description="current"):
    return {
        "id": role_id,
        "type": "roles",
        "attributes": {"name": name, "description": description},
        "relationships": {"permissions": {"data": []}},
    }


def http_error(status):
    response = SimpleNamespace(status=status, message="synthetic failure")
    return CustomClientHTTPError(response, message="synthetic failure")


def make_roles(config, pages):
    client = CustomClient("https://example.invalid", {}, 1, 1, False)
    client.default_pagination = PaginationConfig(page_size=2)
    client.get = AsyncMock(side_effect=pages)
    client.post = AsyncMock(return_value={"data": role("Omitted role")})
    client.patch = AsyncMock(return_value={"data": role("Omitted role")})
    client.put = AsyncMock()
    config.destination_client = client
    config.allow_partial_permissions_roles = []
    return Roles(config)


def page(rows, total=5):
    return {"data": rows, "meta": {"page": {"total_count": total}}}


def incomplete_pages(kind):
    first = page([role("Visible one", "one"), role("Visible two", "two")])
    return {
        "first401": [http_error(401)],
        "late401": [first, http_error(401)],
        "late403": [first, http_error(403)],
        "late429": [first, http_error(429)],
        "isolate401": [
            first,
            http_error(500),
            page([role("Visible three", "three"), role("Visible four", "four")]),
            http_error(401),
        ],
        "skip500": [first] + [http_error(500) for _ in range(10)] + [page([])],
    }[kind]


@pytest.mark.parametrize("kind", ["first401", "late401", "late403", "late429", "isolate401", "skip500"])
def test_roles_mapping_rejects_incomplete_listing(mock_config, kind):
    roles = make_roles(mock_config, incomplete_pages(kind))
    with pytest.raises(CustomClientHTTPError):
        asyncio.run(roles.get_destination_roles_mapping())


def test_roles_helper_does_not_convert_http_failure_to_empty_map(mock_config):
    roles = make_roles(mock_config, [])
    mock_config.destination_client.paginated_request = MagicMock(return_value=AsyncMock(side_effect=http_error(401)))
    with pytest.raises(CustomClientHTTPError):
        asyncio.run(roles.get_destination_roles_mapping())


@pytest.mark.parametrize("rows", [[], [role("Custom role"), role("Datadog Admin Role", "builtin")]])
def test_roles_complete_mapping(mock_config, rows):
    roles = make_roles(mock_config, [page(rows, len(rows)), page([], len(rows))])
    assert asyncio.run(roles.get_destination_roles_mapping()) == {row["attributes"]["name"]: row for row in rows}


def test_roles_complete_multiple_pages_and_recoverable_same_page_retry(mock_config):
    rows = [role("First", "one"), role("Second", "two"), role("Third", "three")]
    pages = [http_error(500), page(rows[:2], 3), page(rows[2:], 3)]
    roles = make_roles(mock_config, pages)
    assert asyncio.run(roles.get_destination_roles_mapping()) == {row["attributes"]["name"]: row for row in rows}


def setup_handler(config, pages, state_present=False, unchanged=False):
    roles = make_roles(config, pages)
    source = role("Omitted role", "source-role", "current" if unchanged else "changed")
    config.state.source = {"roles": {"source-role": source}}
    config.state.destination = {"roles": {"source-role": role("Omitted role")} if state_present else {}}
    config.max_workers = 2
    config.cleanup = FALSE
    config.force_missing_dependencies = False
    config.show_progress_bar = False
    config.create_global_downtime = True
    config.emit_json = False
    config.resources = {"roles": roles}
    config.resources_arg = ["roles"]
    roles._pre_apply_hook = AsyncMock()
    roles._pre_resource_action_hook = AsyncMock()
    roles.connect_resources = MagicMock(return_value=ResourceConnectionResult())
    roles._send_action_metrics = AsyncMock()
    roles.create_resource = AsyncMock(wraps=roles.create_resource)
    roles.update_resource = AsyncMock(wraps=roles.update_resource)
    handler = ResourcesHandler(config)
    handler.get_dependency_graph = MagicMock(return_value=({("roles", "source-role"): set()}, {}, 0))
    handler._maybe_refresh_destination_state = MagicMock()
    return handler, roles


@pytest.mark.parametrize("state_present", [False, True])
@pytest.mark.parametrize("command", ["apply_resources", "diffs"])
def test_handler_blocks_mapping_callback_failure_through_real_workers(mock_config, state_present, command):
    async def scenario():
        handler, roles = setup_handler(mock_config, [], state_present)
        if state_present:
            # Exercise the callback gate with an applied built-in that still requests mapping.
            mock_config.state.source["roles"]["source-role"]["attributes"]["name"] = "Datadog Admin Role"
        roles.map_existing_resources = AsyncMock(side_effect=RuntimeError("role map failed"))
        handler._diffs_worker_cb = AsyncMock()
        await handler.init_async()
        with patch("datadog_sync.utils.resources_handler.create_global_downtime", new_callable=AsyncMock) as downtime:
            with pytest.raises(RuntimeError, match="role map failed"):
                await getattr(handler, command)()
            mock_config.destination_client.post.assert_not_awaited()
            mock_config.destination_client.patch.assert_not_awaited()
            roles.create_resource.assert_not_awaited()
            roles.update_resource.assert_not_awaited()
            roles._pre_apply_hook.assert_not_awaited()
            downtime.assert_not_awaited()
            handler._maybe_refresh_destination_state.assert_not_called()
            handler._diffs_worker_cb.assert_not_awaited()
            roles.map_existing_resources.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["first401", "late401", "isolate401", "skip500"])
def test_handler_lookup_failure_marks_resource_failed_without_create(mock_config, kind):
    async def scenario():
        handler, roles = setup_handler(mock_config, incomplete_pages(kind))
        await handler.init_async()
        with patch("datadog_sync.utils.resources_handler.create_global_downtime", new_callable=AsyncMock):
            await handler.apply_resources()
        roles.create_resource.assert_awaited_once()
        roles.update_resource.assert_not_awaited()
        mock_config.destination_client.post.assert_not_awaited()
        mock_config.destination_client.patch.assert_not_awaited()
        assert "source-role" not in mock_config.state.destination["roles"]
        assert handler.worker.counter.failure == 1
        assert all(
            call.kwargs["params"]["filter"] == "Omitted role"
            for call in mock_config.destination_client.get.await_args_list
        )

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "state_present,unchanged,existing,posts,patches",
    [
        (True, False, True, 0, 1),
        (True, True, True, 0, 0),
        (False, True, True, 0, 0),
        (False, False, False, 1, 0),
    ],
)
def test_handler_complete_map_preserves_state_branches(mock_config, state_present, unchanged, existing, posts, patches):
    async def scenario():
        rows = [role("Omitted role")] if existing else []
        handler, roles = setup_handler(mock_config, [page(rows, len(rows))], state_present, unchanged)
        await handler.init_async()
        with patch("datadog_sync.utils.resources_handler.create_global_downtime", new_callable=AsyncMock):
            await handler.apply_resources()
        assert mock_config.destination_client.post.await_count == posts
        assert mock_config.destination_client.patch.await_count == patches
        assert "source-role" in mock_config.state.destination["roles"]
        roles._pre_apply_hook.assert_awaited_once()
        if state_present:
            mock_config.destination_client.get.assert_not_awaited()

    asyncio.run(scenario())


def test_default_paginator_still_skips_unreadable_item(mock_config):
    roles = make_roles(mock_config, incomplete_pages("skip500"))
    result = asyncio.run(roles.get_resources(mock_config.destination_client))
    assert [row["id"] for row in result] == ["one", "two"]


def test_default_role_listing_still_returns_partial_map_input(mock_config):
    roles = make_roles(mock_config, incomplete_pages("late401"))
    assert len(asyncio.run(roles.get_resources(mock_config.destination_client))) == 2


def test_complete_two_pages(mock_config):
    rows = [role("First", "one"), role("Second", "two"), role("Third", "three")]
    roles = make_roles(mock_config, [page(rows[:2], 3), page(rows[2:], 3)])
    assert asyncio.run(roles.get_destination_roles_mapping()) == {r["attributes"]["name"]: r for r in rows}


def test_unrelated_map_callback_failure_remains_legacy(mock_config):
    async def scenario():
        handler, roles = setup_handler(mock_config, [page([])])
        mock_config.resources = {"other": roles}
        roles.map_existing_resources = AsyncMock(side_effect=RuntimeError("unrelated map failure"))
        await handler.init_async()
        await handler._map_existing_resources({"other"})
        roles.map_existing_resources.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize("command", ["sync", "diffs"])
def test_command_reports_mapping_failure_nonzero(mock_config, command):
    from datadog_sync.commands.shared.utils import run_cmd
    from datadog_sync.constants import Command

    handler, roles = setup_handler(mock_config, [])
    roles.map_existing_resources = AsyncMock(side_effect=http_error(401))
    mock_config.init_async = AsyncMock()
    mock_config.exit_async = AsyncMock()
    with (
        patch("datadog_sync.commands.shared.utils.root_options", return_value={}),
        patch("datadog_sync.commands.shared.utils.prepare_invocation", return_value={}),
        patch("datadog_sync.commands.shared.utils.build_config", return_value=mock_config),
        patch("datadog_sync.commands.shared.utils.ResourcesHandler", return_value=handler),
    ):
        with pytest.raises(SystemExit) as failure:
            run_cmd(Command(command))
    assert failure.value.code == 1
    roles.create_resource.assert_not_awaited()
    roles.update_resource.assert_not_awaited()
    mock_config.exit_async.assert_awaited_once()


def test_require_complete_is_not_forwarded_to_http_request(mock_config):
    roles = make_roles(mock_config, [])

    async def get(path, *, params):
        assert path == "/api/v2/roles"
        assert params == {"page[size]": 2, "page[number]": 0}
        return page([])

    mock_config.destination_client.get = get
    assert asyncio.run(roles.get_destination_roles_mapping()) == {}


def test_role_mapping_gate_resets_after_failure(mock_config):
    async def scenario():
        handler, roles = setup_handler(mock_config, [])
        roles.map_existing_resources = AsyncMock(side_effect=http_error(401))
        await handler.init_async()
        with pytest.raises(CustomClientHTTPError):
            await handler._map_existing_resources({"roles"})
        roles.map_existing_resources = AsyncMock()
        await handler._map_existing_resources({"roles"})
        assert roles._existing_resources_map == {}

    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["late401", "skip500"])
def test_users_listing_remains_non_strict(mock_config, kind):
    from datadog_sync.model.users import Users

    make_roles(mock_config, incomplete_pages(kind))
    users = Users(mock_config)
    users.pagination_config = PaginationConfig(page_size=2)
    rows = asyncio.run(users.get_resources(mock_config.destination_client))
    assert [row["id"] for row in rows] == ["one", "two"]


@pytest.mark.parametrize("lookup_failure", ["http403", "http500", "invalid_response"])
def test_failed_lookup_is_one_role_failure_other_role_updates_and_command_exits_one(
    mock_config, caplog, lookup_failure
):
    from datadog_sync.commands.shared.utils import run_cmd
    from datadog_sync.constants import Command
    from datadog_sync.utils.log import Log

    handler, roles = setup_handler(mock_config, [])
    mock_config.state.source["roles"]["other-source"] = role("Mapped role", "other-source", "changed")
    mock_config.state.destination["roles"]["other-source"] = role("Mapped role", "existing-role", "old")
    handler.get_dependency_graph.return_value = (
        {("roles", "source-role"): set(), ("roles", "other-source"): set()},
        {},
        0,
    )
    client = mock_config.destination_client
    if lookup_failure == "invalid_response":
        client.get.side_effect = None
        client.get.return_value = {}
    else:
        client.get.side_effect = http_error(int(lookup_failure.removeprefix("http")))
    updated = role("Mapped role", "existing-role", "changed")
    client.patch.return_value = {"data": updated}
    mock_config.logger = Log(verbose=False)
    mock_config.fatal_error = False
    mock_config.init_async = AsyncMock()
    mock_config.exit_async = AsyncMock()
    assert not mock_config.logger.exception_logged

    with (
        patch("datadog_sync.commands.shared.utils.root_options", return_value={}),
        patch("datadog_sync.commands.shared.utils.prepare_invocation", return_value={}),
        patch("datadog_sync.commands.shared.utils.build_config", return_value=mock_config),
        patch("datadog_sync.commands.shared.utils.ResourcesHandler", return_value=handler),
        patch("datadog_sync.utils.resources_handler.create_global_downtime", new_callable=AsyncMock),
    ):
        with pytest.raises(SystemExit) as failure:
            run_cmd(Command.SYNC)

    assert failure.value.code == 1
    assert handler.worker.counter.failure == 1
    assert handler.worker.counter.successes == 1
    assert "source-role" not in mock_config.state.destination["roles"]
    assert mock_config.state.destination["roles"]["other-source"] == updated
    assert roles._existing_resources_map == {}
    assert roles._looked_up_role_names == set()
    client.post.assert_not_awaited()
    client.patch.assert_awaited_once()
    assert client.patch.await_args.args[0] == "/api/v2/roles/existing-role"
    assert all(call.kwargs["params"]["filter"] == "Omitted role" for call in client.get.await_args_list)
    assert any(record.levelname == "ERROR" and "source-role" in record.message for record in caplog.records)
    mock_config.state.dump_state.assert_called_once()
    mock_config.exit_async.assert_awaited_once()
