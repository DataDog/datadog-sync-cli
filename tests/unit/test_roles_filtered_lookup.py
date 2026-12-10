"""Destination matching must use complete, exact-name filtered lookups."""

import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from datadog_sync.model.roles import BUILTIN_ROLE_NAMES, Roles
from datadog_sync.utils.custom_client import CustomClient, PaginationConfig
from datadog_sync.utils import custom_client
from datadog_sync.utils.resource_utils import CustomClientHTTPError, SkipResource


@pytest.fixture(autouse=True)
def no_lookup_wait(monkeypatch):
    elapsed = [0.0]

    async def sleep(delay):
        elapsed[0] += delay

    monkeypatch.setattr(custom_client, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    monkeypatch.setattr(custom_client.random, "uniform", lambda low, high: (low + high) / 2)
    monkeypatch.setattr(custom_client.asyncio, "sleep", AsyncMock(side_effect=sleep))


def role(name, role_id="destination-role", permissions=()):
    return {
        "id": role_id,
        "type": "roles",
        "attributes": {"name": name},
        "relationships": {"permissions": {"data": [{"id": p} for p in permissions]}},
    }


def make_roles(config, rows=(), error=None):
    client = CustomClient("https://example.invalid", {}, 1, 1, False)
    client.default_pagination = PaginationConfig(page_size=2)
    calls = []

    async def get(path, *, params):
        assert path == "/api/v2/roles"
        assert "filter" in params, "destination matching must never list every role"
        calls.append(dict(params))
        if error:
            raise error
        offset = params["page[number]"] * params["page[size]"]
        return {
            "data": list(rows[offset : offset + params["page[size]"]]),
            "meta": {"page": {"total_count": len(rows)}},
        }

    client.get = AsyncMock(side_effect=get)
    client.post = AsyncMock(return_value={"data": role("New role")})
    client.patch = AsyncMock()
    config.destination_client = client
    config.allow_partial_permissions_roles = []
    config.state.source = {"roles": {}}
    config.state.destination = {"roles": {}}
    return Roles(config), calls


def test_new_role_create_never_lists_all_roles(mock_config):
    roles, calls = make_roles(mock_config)

    async def scenario():
        await roles.map_existing_resources()
        result = await roles.create_resource("source-role", role("New role", "source-role"))
        assert result[1]["id"] == "destination-role"

    asyncio.run(scenario())
    assert calls == [{"filter": "New role", "page[size]": 2, "page[number]": 0}]
    mock_config.destination_client.post.assert_awaited_once()


def test_exact_name_match_on_later_filtered_page_and_cache(mock_config):
    rows = [role("Team extra", "extra"), role("team", "wrong-case"), role("Team", "exact")]
    roles, calls = make_roles(mock_config, rows)

    async def scenario():
        await roles.map_existing_resources()
        for _ in range(2):
            _, matched = await roles.create_resource("source-role", role("Team", "source-role"))
            assert matched["id"] == "exact"

    asyncio.run(scenario())
    assert [c["page[number]"] for c in calls] == [0, 1]
    assert all(c["filter"] == "Team" for c in calls)
    mock_config.destination_client.post.assert_not_awaited()
    mock_config.destination_client.patch.assert_not_awaited()


@pytest.mark.parametrize("near_match", ["New role extra", "new role"])
def test_non_exact_hits_do_not_prevent_create(mock_config, near_match):
    roles, calls = make_roles(mock_config, [role(near_match)])
    asyncio.run(roles.create_resource("source-role", role("New role", "source-role")))
    assert calls[0]["filter"] == "New role"
    mock_config.destination_client.post.assert_awaited_once()


@pytest.mark.parametrize("status", [401, 403, 500])
def test_lookup_failure_is_not_cached_as_absence_and_never_creates(mock_config, status):
    error = CustomClientHTTPError(SimpleNamespace(status=status, message="synthetic failure"))
    roles, calls = make_roles(mock_config, error=error)

    async def scenario():
        for _ in range(2):
            with pytest.raises(CustomClientHTTPError):
                await roles.create_resource("source-role", role("New role", "source-role"))

    asyncio.run(scenario())
    assert len(calls) >= 2
    mock_config.destination_client.post.assert_not_awaited()


def test_negative_lookup_is_cached_after_failed_create(mock_config):
    roles, calls = make_roles(mock_config)
    mock_config.destination_client.post.side_effect = CustomClientHTTPError(
        SimpleNamespace(status=400, message="synthetic failure")
    )

    async def scenario():
        for _ in range(2):
            with pytest.raises(CustomClientHTTPError):
                await roles.create_resource("source-role", role("New role", "source-role"))

    asyncio.run(scenario())
    assert len(calls) == 1


@pytest.mark.parametrize("name", sorted(BUILTIN_ROLE_NAMES))
def test_builtin_reconciliation_uses_filtered_lookup_and_preserves_outcome(mock_config, name):
    roles, calls = make_roles(mock_config, [role(name, permissions=("kept",))])
    roles.destination_permissions = {"keep-name": "kept", "drop-name": "dropped"}
    source = role(name, "source-role", ("keep-name", "drop-name"))
    mock_config.state.source["roles"]["source-role"] = source
    working = copy.deepcopy(source)

    async def scenario():
        await roles.map_existing_resources()
        await roles.pre_resource_action_hook("source-role", working)
        assert working["relationships"]["permissions"]["data"] == [{"id": "kept"}]
        assert source["relationships"]["permissions"]["data"] == [{"id": "keep-name"}]
        _, matched = await roles.create_resource("source-role", working)
        assert matched["id"] == "destination-role"

    asyncio.run(scenario())
    assert calls == [{"filter": name, "page[size]": 2, "page[number]": 0}]
    mock_config.destination_client.post.assert_not_awaited()
    mock_config.destination_client.patch.assert_not_awaited()


def test_absent_builtin_is_cached_and_skipped(mock_config):
    roles, calls = make_roles(mock_config)
    roles.destination_permissions = {"keep-name": "kept"}
    source = role("Datadog Admin Role")

    async def scenario():
        await roles.pre_resource_action_hook("source-role", source)
        with pytest.raises(SkipResource):
            await roles.create_resource("source-role", source)

    asyncio.run(scenario())
    assert len(calls) == 1
    mock_config.destination_client.post.assert_not_awaited()


def test_existing_state_update_does_not_lookup_destination_name(mock_config):
    roles, calls = make_roles(mock_config)
    mock_config.state.destination["roles"]["source-role"] = role("New role")
    mock_config.destination_client.patch.return_value = {"data": role("New role")}
    asyncio.run(roles.update_resource("source-role", role("New role", "source-role")))
    assert calls == []
    mock_config.destination_client.patch.assert_awaited_once()


@pytest.mark.parametrize("status", [401, 500])
def test_incomplete_filtered_page_never_uses_even_an_exact_match(mock_config, status):
    roles, calls = make_roles(mock_config)
    error = CustomClientHTTPError(SimpleNamespace(status=status, message="synthetic failure"))
    client = mock_config.destination_client

    async def get(path, *, params):
        if params["page[number]"] == 0:
            return {"data": [role("New role"), role("New role extra")], "meta": {"page": {"total_count": 3}}}
        raise error

    client.get.side_effect = get
    with pytest.raises(CustomClientHTTPError):
        asyncio.run(roles.create_resource("source-role", role("New role", "source-role")))
    client.post.assert_not_awaited()
    assert roles._existing_resources_map == {}
    assert roles._looked_up_role_names == set()


def test_created_role_is_reused_without_another_lookup_or_create(mock_config):
    roles, calls = make_roles(mock_config)

    async def scenario():
        for source_id in ("first-source", "second-source"):
            _, matched = await roles.create_resource(source_id, role("New role", source_id))
            assert matched["id"] == "destination-role"

    asyncio.run(scenario())
    assert len(calls) == 1
    mock_config.destination_client.post.assert_awaited_once()
    mock_config.destination_client.patch.assert_not_awaited()


def configure_create_conflict(roles, filtered=(), full=()):
    client = roles.config.destination_client
    conflict = CustomClientHTTPError(SimpleNamespace(status=409, message="synthetic conflict"))
    client.post.side_effect = conflict

    async def get(path, *, params):
        if not client.post.await_count:
            return {"data": []}
        rows = filtered if "filter" in params else full
        if isinstance(rows, Exception):
            raise rows
        offset = params["page[number]"] * params["page[size]"]
        return {
            "data": list(rows[offset : offset + params["page[size]"]]),
            "meta": {"page": {"total_count": len(rows)}},
        }

    client.get.side_effect = get
    return conflict


@pytest.mark.parametrize(
    "name,escaped", [("Concurrent role", "Concurrent role"), (r"Team\_% group", r"Team\\\_\% group")]
)
def test_create_conflict_refreshes_negative_cache_with_escaped_exact_filter_and_updates(mock_config, name, escaped):
    destination = role(name, "existing-role")
    destination["attributes"]["description"] = "old"
    source = role(name, "source-role")
    source["attributes"]["description"] = "new"
    roles, _ = make_roles(mock_config)
    configure_create_conflict(roles, filtered=[role(name.upper(), "wrong-case"), destination])
    client = mock_config.destination_client
    client.patch.return_value = {"data": destination}
    result = asyncio.run(roles.create_resource("source-role", source))
    assert result == ("source-role", destination)
    client.post.assert_awaited_once()
    client.patch.assert_awaited_once()
    assert client.patch.await_args.args[0] == "/api/v2/roles/existing-role"
    assert roles._existing_resources_map == {name: destination}
    filters = [call.kwargs["params"].get("filter") for call in client.get.await_args_list]
    assert filters == [escaped, escaped]


@pytest.mark.parametrize("name", ["Unmatched role", "12345678-1234-1234-1234-123456789abc"])
def test_create_conflict_full_walk_matches_only_target_name_and_caches_it(mock_config, name):
    destination = role(name, "existing-role")
    roles, _ = make_roles(mock_config)
    configure_create_conflict(
        roles, filtered=[role(name.lower())], full=[role("Other one"), role("Other two"), destination]
    )
    client = mock_config.destination_client

    async def scenario():
        for _ in range(2):
            _, result = await roles.create_resource("source-role", role(name, "source-role"))
            assert result["id"] == "existing-role"

    asyncio.run(scenario())
    filters = [call.kwargs["params"].get("filter") for call in client.get.await_args_list]
    assert filters == ([None, None, None] if name.startswith("1234") else [name, name, None, None])
    client.post.assert_awaited_once()
    client.patch.assert_not_awaited()
    assert roles._existing_resources_map == {name: destination}


def test_create_conflict_without_exact_fallback_match_raises_original_409(mock_config):
    roles, _ = make_roles(mock_config)
    conflict = configure_create_conflict(roles, filtered=[role("NEW ROLE")], full=[role("New role extra")])
    with pytest.raises(CustomClientHTTPError) as failure:
        asyncio.run(roles.create_resource("source-role", role("New role", "source-role")))
    assert failure.value is conflict
    mock_config.destination_client.post.assert_awaited_once()
    mock_config.destination_client.patch.assert_not_awaited()
    assert roles._existing_resources_map == {}
    assert mock_config.state.destination["roles"] == {}
    assert len(mock_config.destination_client.get.await_args_list) == 3


@pytest.mark.parametrize("stage", ["filtered", "full"])
@pytest.mark.parametrize("status", [401, 403, 500])
def test_create_conflict_lookup_error_fails_closed_and_invalidates_negative_cache(mock_config, stage, status):
    roles, _ = make_roles(mock_config)
    error = CustomClientHTTPError(SimpleNamespace(status=status, message="synthetic lookup failure"))
    configure_create_conflict(roles, **{stage: error})
    with pytest.raises(CustomClientHTTPError) as failure:
        asyncio.run(roles.create_resource("source-role", role("New role", "source-role")))
    assert failure.value is error
    assert "New role" not in roles._looked_up_role_names
    assert roles._existing_resources_map == {}
    assert mock_config.state.destination["roles"] == {}
    mock_config.destination_client.post.assert_awaited_once()
    mock_config.destination_client.patch.assert_not_awaited()


def test_create_conflict_rechecks_a_previously_cached_negative_after_failed_post(mock_config):
    roles, _ = make_roles(mock_config)
    client = mock_config.destination_client
    client.post.side_effect = CustomClientHTTPError(SimpleNamespace(status=400, message="synthetic failure"))

    async def scenario():
        with pytest.raises(CustomClientHTTPError):
            await roles.create_resource("source-role", role("New role", "source-role"))
        assert "New role" in roles._looked_up_role_names
        configure_create_conflict(roles, filtered=[role("New role")])
        _, result = await roles.create_resource("source-role", role("New role", "source-role"))
        assert result["id"] == "destination-role"

    asyncio.run(scenario())
    assert client.post.await_count == 2
    assert client.get.await_count == 2
    client.patch.assert_not_awaited()


@pytest.mark.parametrize("stage", ["filtered", "full"])
def test_create_conflict_incomplete_fallback_never_uses_early_exact_match(mock_config, stage):
    roles, _ = make_roles(mock_config)
    configure_create_conflict(roles)
    client = mock_config.destination_client
    error = CustomClientHTTPError(SimpleNamespace(status=403, message="synthetic later page failure"))

    async def get(path, *, params):
        if not client.post.await_count or (stage == "full" and "filter" in params):
            return {"data": []}
        if params["page[number]"] == 0:
            return {"data": [role("New role"), role("Other")], "meta": {"page": {"total_count": 3}}}
        raise error

    client.get.side_effect = get
    with pytest.raises(CustomClientHTTPError) as failure:
        asyncio.run(roles.create_resource("source-role", role("New role", "source-role")))
    assert failure.value is error
    assert roles._existing_resources_map == {}
    assert roles._looked_up_role_names == set()
    assert mock_config.state.destination["roles"] == {}
    client.post.assert_awaited_once()
    client.patch.assert_not_awaited()


def test_create_conflict_after_permission_retry_uses_existing_match(mock_config):
    roles, _ = make_roles(mock_config)
    destination = role("New role")
    conflict = configure_create_conflict(roles, filtered=[destination])
    invalid_permission = CustomClientHTTPError(
        SimpleNamespace(status=400, message="synthetic failure"),
        message='{"detail":"invalid UUID [unavailable_permission]"}',
    )
    mock_config.allow_partial_permissions_roles = ["unavailable_permission"]
    client = mock_config.destination_client
    client.post.side_effect = [invalid_permission, conflict]
    _, result = asyncio.run(
        roles.create_resource("source-role", role("New role", "source-role", ("unavailable_permission",)))
    )
    assert result == destination
    assert client.post.await_count == 2
    assert client.get.await_count == 2
    client.patch.assert_not_awaited()


@pytest.mark.parametrize(
    "name,escaped",
    [(r"Team\role", r"Team\\role"), ("Team_%", r"Team\_\%"), ("%", r"\%"), ("_", r"\_"), ("\\", "\\\\")],
)
def test_initial_lookup_escapes_ilike_metacharacters_and_matches_exactly(mock_config, name, escaped):
    roles, calls = make_roles(mock_config, [role(name)])
    _, result = asyncio.run(roles.create_resource("source-role", role(name, "source-role")))
    assert result["id"] == "destination-role"
    assert calls == [{"filter": escaped, "page[size]": 2, "page[number]": 0}]
    mock_config.destination_client.post.assert_not_awaited()


@pytest.mark.parametrize("name", ["12345678-1234-1234-1234-123456789abc", "12345678123412341234123456789abc", ""])
def test_uuid_or_empty_name_uses_one_complete_exact_full_lookup_and_cache(mock_config, name):
    roles, _ = make_roles(mock_config)
    client = mock_config.destination_client
    calls = []
    rows = [role("Other one"), role("Other two"), role(name)]

    async def get(path, *, params):
        calls.append(dict(params))
        assert "filter" not in params
        offset = params["page[number]"] * params["page[size]"]
        return {"data": rows[offset : offset + params["page[size]"]], "meta": {"page": {"total_count": 3}}}

    client.get.side_effect = get

    async def scenario():
        for _ in range(2):
            _, result = await roles.create_resource("source-role", role(name, "source-role"))
            assert result["id"] == "destination-role"

    asyncio.run(scenario())
    assert calls == [{"page[size]": 2, "page[number]": 0}, {"page[size]": 2, "page[number]": 1}]
    assert roles._existing_resources_map == {name: rows[-1]}
    client.post.assert_not_awaited()
    client.patch.assert_not_awaited()


def test_filtered_lookup_uses_same_page_backoff(mock_config, monkeypatch):
    roles, _ = make_roles(mock_config)
    client = mock_config.destination_client
    now = [0.0]
    calls = []

    async def sleep(delay):
        now[0] += delay

    async def get(path, *, params):
        calls.append(dict(params))
        if len(calls) <= 4:
            raise CustomClientHTTPError(SimpleNamespace(status=500, message="synthetic failure"))
        return {"data": [role("New role")]}

    monkeypatch.setattr(custom_client, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(custom_client.random, "uniform", lambda low, high: (low + high) / 2)
    monkeypatch.setattr(custom_client.asyncio, "sleep", AsyncMock(side_effect=sleep))
    client.get.side_effect = get
    _, result = asyncio.run(roles.create_resource("source-role", role("New role", "source-role")))
    assert result["id"] == "destination-role"
    assert calls == [{"filter": "New role", "page[size]": 2, "page[number]": 0}] * 5
    assert [call.args[0] for call in custom_client.asyncio.sleep.await_args_list] == [5, 15, 30, 60]
    client.post.assert_not_awaited()


@pytest.mark.parametrize("mode", ["filtered", "full", "error"])
def test_destination_lookup_logs_one_timing_line_including_errors_not_cache_hits(mock_config, monkeypatch, mode):
    from datadog_sync.model import roles as roles_module

    roles, _ = make_roles(mock_config, [role("New role")])
    if mode == "full":
        name = "12345678-1234-1234-1234-123456789abc"
        mock_config.destination_client.get = AsyncMock(return_value={"data": [role(name)]})
    else:
        name = "New role"
    if mode == "error":
        mock_config.destination_client.get.side_effect = CustomClientHTTPError(
            SimpleNamespace(status=403, message="synthetic failure")
        )
    ticks = iter([20.0, 20.125])
    monkeypatch.setattr(roles_module, "time", SimpleNamespace(perf_counter=lambda: next(ticks)), raising=False)

    async def scenario():
        if mode == "error":
            with pytest.raises(CustomClientHTTPError):
                await roles._lookup_destination_role(name)
        else:
            await roles._lookup_destination_role(name)
            await roles._lookup_destination_role(name)

    asyncio.run(scenario())
    mock_config.logger.info.assert_called_once_with("sync-cli-timing phase=role_lookup wall_ms=%d", 125)
