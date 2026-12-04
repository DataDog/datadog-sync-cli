# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

"""
Unit tests for the RUMOperationStrongLinks resource model.

Strong links are keyed by the composite (operation_id, feature_id). The create
payload requires ``application_id`` and ``operation_name`` which are NOT in the
response, so ``pre_resource_action_hook`` derives them from the parent source
operation (it runs before ``connect_resources`` remaps ``operation_id``). Only
``status`` is updatable, so update sends only status and the composite key is
read from state.destination.
"""

import asyncio
from collections import defaultdict
from unittest.mock import AsyncMock, MagicMock

import pytest

from datadog_sync.model.rum_operations import RUMOperations
from datadog_sync.model.rum_operation_strong_links import RUMOperationStrongLinks


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _sl(_id, op_id="op-src", feature_id="feat-1", status="enabled"):
    return {
        "id": _id,
        "type": "rum_operation_strong_links",
        "attributes": {
            "operation_id": op_id,
            "feature_id": feature_id,
            "status": status,
            "description": "link desc",
            "tags": ["env:prod"],
        },
    }


def test_get_resources_fetches_operations_from_api_for_source():
    """For the source client (import), get_resources fetches operations from
    the API search endpoint via paginated_request (state isn't populated
    during discovery, and the search endpoint is paginated)."""
    sl = RUMOperationStrongLinks(MagicMock())
    client = AsyncMock()
    # paginated_request(get) returns the accumulated operation list
    search_wrapper = AsyncMock(return_value=[{"id": "op-a"}, {"id": "op-b"}])
    # per-operation strong-links fetches are also paginated
    links_wrapper = AsyncMock(
        side_effect=[
            [_sl("sl-1", op_id="op-a")],  # strong links for op-a
            [_sl("sl-2", op_id="op-b")],  # strong links for op-b
        ]
    )
    client.paginated_request = MagicMock(
        side_effect=[search_wrapper, links_wrapper, links_wrapper]
    )
    sl.config.source_client = client
    sl.config.state = MagicMock()
    sl.config.state.destination = {"rum_operations": {}}

    resources = _run(sl.get_resources(client))

    assert len(resources) == 2
    assert resources[0]["id"] == "sl-1"
    assert resources[1]["id"] == "sl-2"
    # First paginated call is the operations search with the operations config
    client.paginated_request.assert_any_call(client.get)
    search_wrapper.assert_awaited_once_with(
        "/api/v2/rum/operations/search",
        pagination_config=RUMOperations.pagination_config,
    )
    # Subsequent per-operation fetches include operation_id and pagination
    for call, op_id in zip(links_wrapper.await_args_list, ["op-a", "op-b"]):
        assert call.args[0] == "/api/v2/rum/operations/strong_links"
        assert call.kwargs == {
            "pagination_config": sl.pagination_config,
            "params": {"operation_id": op_id},
        }


def test_get_resources_uses_state_for_destination():
    """For the destination client (apply), get_resources uses state to get
    operation IDs (rum_operations already synced), deriving ids from the
    operation payload values rather than the mapping keys."""
    sl = RUMOperationStrongLinks(MagicMock())
    client = AsyncMock()
    links_wrapper = AsyncMock(return_value=[_sl("sl-1", op_id="op-dst")])
    client.paginated_request = MagicMock(return_value=links_wrapper)
    # Not the source client -> destination path
    sl.config.source_client = AsyncMock()  # different object
    # State keys deliberately differ from the payload ids to prove the query
    # uses the payload id, not the mapping key.
    sl.config.state = MagicMock()
    sl.config.state.destination = {
        "rum_operations": {
            "renormalized-key": {"id": "op-dst"},
        }
    }

    resources = _run(sl.get_resources(client))

    assert len(resources) == 1
    assert resources[0]["id"] == "sl-1"
    # No search endpoint call; direct strong_links fetch with the payload id
    client.paginated_request.assert_called_once_with(client.get)
    links_wrapper.assert_awaited_once_with(
        "/api/v2/rum/operations/strong_links",
        pagination_config=sl.pagination_config,
        params={"operation_id": "op-dst"},
    )


def test_get_resources_returns_empty_when_no_operations():
    """When no operations are found, get_resources returns an empty list."""
    sl = RUMOperationStrongLinks(MagicMock())
    client = AsyncMock()
    # Source client: paginated search returns no operations
    search_wrapper = AsyncMock(return_value=[])
    client.paginated_request = MagicMock(return_value=search_wrapper)
    sl.config.source_client = client
    sl.config.state = MagicMock()
    sl.config.state.destination = {"rum_operations": {}}

    resources = _run(sl.get_resources(client))
    assert resources == []


def test_import_resource_by_id_passthrough():
    sl = RUMOperationStrongLinks(MagicMock())
    sl.config.source_client = AsyncMock()
    resource = _sl("sl-1")
    _id, data = _run(sl.import_resource(resource=resource))
    assert _id == "sl-1"
    assert data is resource


def test_pre_resource_action_hook_derives_application_id_and_operation_name():
    sl = RUMOperationStrongLinks(MagicMock())
    sl.config.state = MagicMock()
    sl.config.state.source = defaultdict(dict)
    sl.config.state.source["rum_operations"] = {
        "op-src": {
            "id": "op-src",
            "attributes": {"application_id": "app-src", "name": "checkout-flow"},
        }
    }

    resource = _sl("sl-1", op_id="op-src")
    _run(sl.pre_resource_action_hook("sl-1", resource))

    assert resource["attributes"]["application_id"] == "app-src"
    assert resource["attributes"]["operation_name"] == "checkout-flow"


def test_pre_resource_action_hook_raises_skip_when_operation_not_found():
    """When the parent operation is missing from source state, raise
    SkipResource so the operator gets an explicit error instead of a
    silent no-op that produces an incomplete create payload."""
    from datadog_sync.utils.resource_utils import SkipResource

    sl = RUMOperationStrongLinks(MagicMock())
    sl.config.state = MagicMock()
    sl.config.state.source = defaultdict(dict)
    sl.config.state.source["rum_operations"] = {}

    resource = _sl("sl-1", op_id="op-missing")
    with pytest.raises(SkipResource):
        _run(sl.pre_resource_action_hook("sl-1", resource))


def test_pre_resource_action_hook_raises_skip_when_operation_id_missing():
    """When the resource has no operation_id at all, raise SkipResource."""
    from datadog_sync.utils.resource_utils import SkipResource

    sl = RUMOperationStrongLinks(MagicMock())
    sl.config.state = MagicMock()
    sl.config.state.source = defaultdict(dict)

    resource = _sl("sl-1", op_id="op-src")
    resource["attributes"].pop("operation_id")
    with pytest.raises(SkipResource):
        _run(sl.pre_resource_action_hook("sl-1", resource))


def test_create_resource_posts_with_derived_fields():
    sl = RUMOperationStrongLinks(MagicMock())
    dest = AsyncMock()
    # Reconciliation search (paginated) returns no matching strong link
    links_wrapper = AsyncMock(return_value=[])
    dest.paginated_request = MagicMock(return_value=links_wrapper)
    dest.post = AsyncMock(return_value={"data": _sl("sl-dst", op_id="op-dst")})
    sl.config.destination_client = dest

    resource = _sl("sl-1", op_id="op-dst")
    resource["attributes"]["application_id"] = "app-dst"
    resource["attributes"]["operation_name"] = "checkout-flow"
    _id, data = _run(sl.create_resource("sl-1", resource))

    assert _id == "sl-1"
    assert data["id"] == "sl-dst"
    assert "id" not in resource
    dest.post.assert_awaited_once()
    post_url, post_payload = dest.post.await_args.args
    assert post_url == "/api/v2/rum/operations/strong_links"
    assert post_payload == {"data": resource}
    # The API type must be "strong_links", not the sync-cli resource_type
    assert resource["type"] == "strong_links"


def test_create_resource_reconciles_existing_destination():
    """When a matching strong link already exists at the destination (same
    operation_id + feature_id), create_resource hydrates state and delegates
    to update instead of creating a duplicate (409 Conflict)."""
    sl = RUMOperationStrongLinks(MagicMock())
    dest = AsyncMock()
    existing = _sl("sl-existing", op_id="op-dst", feature_id="feat-1")
    # Reconciliation search (paginated) returns the conflicting link
    links_wrapper = AsyncMock(return_value=[existing])
    dest.paginated_request = MagicMock(return_value=links_wrapper)
    dest.put = AsyncMock(return_value={"data": existing})
    dest.post = AsyncMock()
    sl.config.destination_client = dest
    sl.config.state = MagicMock()
    sl.config.state.destination = defaultdict(dict)

    resource = _sl("sl-1", op_id="op-dst", feature_id="feat-1")
    _id, data = _run(sl.create_resource("sl-1", resource))

    assert _id == "sl-1"
    dest.post.assert_not_awaited()
    dest.put.assert_awaited_once()
    assert sl.config.state.destination["rum_operation_strong_links"]["sl-1"]["id"] == "sl-existing"


def test_update_resource_puts_composite_key_and_status_only():
    sl = RUMOperationStrongLinks(MagicMock())
    dest = AsyncMock()
    dest.put = AsyncMock(return_value={"data": _sl("sl-dst", op_id="op-dst", status="disabled")})
    sl.config.destination_client = dest
    sl.config.state = MagicMock()
    sl.config.state.destination = defaultdict(dict)
    sl.config.state.destination["rum_operation_strong_links"]["sl-1"] = {
        "id": "sl-dst",
        "attributes": {"operation_id": "op-dst", "feature_id": "feat-1", "status": "enabled"},
    }

    resource = _sl("sl-1", op_id="op-dst", status="disabled")
    _id, data = _run(sl.update_resource("sl-1", resource))

    assert _id == "sl-1"
    dest.put.assert_awaited_once()
    put_url, put_payload = dest.put.await_args.args
    assert put_url == "/api/v2/rum/operations/strong_links/op-dst/feat-1"
    # update sends only the updatable field (status)
    assert put_payload == {"data": {"type": "strong_links", "attributes": {"status": "disabled"}}}


def test_delete_resource_deletes_composite_key():
    sl = RUMOperationStrongLinks(MagicMock())
    dest = AsyncMock()
    sl.config.destination_client = dest
    sl.config.state = MagicMock()
    sl.config.state.destination = defaultdict(dict)
    sl.config.state.destination["rum_operation_strong_links"]["sl-1"] = {
        "id": "sl-dst",
        "attributes": {"operation_id": "op-dst", "feature_id": "feat-1"},
    }

    _run(sl.delete_resource("sl-1"))

    dest.delete.assert_awaited_once_with("/api/v2/rum/operations/strong_links/op-dst/feat-1")


def test_connect_resources_remaps_operation_id():
    sl = RUMOperationStrongLinks(MagicMock())
    sl.config.state = MagicMock()
    sl.config.state.destination = defaultdict(dict)
    sl.config.state.destination["rum_operations"]["op-src"] = {"id": "op-dst"}
    sl.config.state.destination["rum_applications"]["app-src"] = {"id": "app-dst"}
    sl.config.skip_failed_resource_connections = False
    sl.config.logger = MagicMock()

    resource = _sl("sl-1", op_id="op-src")
    resource["attributes"]["application_id"] = "app-src"
    sl.connect_resources("sl-1", resource)

    assert resource["attributes"]["operation_id"] == "op-dst"
    assert resource["attributes"]["application_id"] == "app-dst"
