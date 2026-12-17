# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from datadog_sync.model.authn_mappings import AuthNMappings
from datadog_sync.model.logs_archives import LogsArchives
from datadog_sync.utils.base_resource import ResourceConfig, ResourceConnectionResult
from datadog_sync.utils.resource_utils import CustomClientHTTPError, QuotaReachedSkip
from datadog_sync.utils.resources_handler import ResourcesHandler
from datadog_sync.utils.workers import Counter


MAPPING_LIMIT = "Cannot create additional mapping. An org can have at most 1000 mappings."


def _handler(config, resource_types=("authn_mappings", "logs_archives")):
    config.destination_client.post = AsyncMock()
    config.resources = {}
    for resource_type in resource_types:
        resource = MagicMock()
        resource.resource_config = ResourceConfig(base_path="", skip_resource_mapping=True)
        resource._pre_resource_action_hook = AsyncMock()
        resource.connect_resources.return_value = ResourceConnectionResult()
        resource._create_resource = AsyncMock(side_effect=config.destination_client.post)
        resource._update_resource = AsyncMock()
        resource._send_action_metrics = AsyncMock()
        config.resources[resource_type] = resource
    handler = ResourcesHandler(config)
    handler.worker = MagicMock(counter=Counter())
    handler.sorter = MagicMock()
    handler._emit = MagicMock()
    return handler


def _error(status=400, body=MAPPING_LIMIT):
    return CustomClientHTTPError(SimpleNamespace(status=status, message="error"), message=body)


def _add(config, resource_type, _id):
    config.state.source[resource_type][_id] = {"id": _id, "value": "new"}


@pytest.mark.parametrize("length", [20, 200, 250])
def test_quota_reached_skip_includes_trimmed_refusal(length):
    refusal = Exception("x" * length)
    assert str(QuotaReachedSkip(refusal)) == f"not attempted: destination quota reached ({'x' * min(length, 200)})"


def test_first_quota_refusal_fails_remaining_creates_only(mock_config):
    handler = _handler(mock_config)
    mock_config.destination_client.post.side_effect = [_error(), None]
    for _id in ("first", "second", "third", "existing"):
        _add(mock_config, "authn_mappings", _id)
    mock_config.state.destination["authn_mappings"]["existing"] = {"id": "existing", "value": "old"}
    _add(mock_config, "logs_archives", "other")

    async def run():
        for _id in ("first", "second", "third", "existing"):
            await handler._apply_resource_cb(("authn_mappings", _id))
        await handler._apply_resource_cb(("logs_archives", "other"))
        handler._emit_quota_summary()

    asyncio.run(run())

    assert mock_config.destination_client.post.await_count == 2
    mock_config.resources["authn_mappings"]._create_resource.assert_awaited_once()
    mock_config.resources["authn_mappings"]._update_resource.assert_awaited_once()
    assert handler.worker.counter.failure == 3
    assert handler.worker.counter.successes == 2
    assert handler.worker.counter.skipped == 0
    failures = [call for call in handler._emit.call_args_list if call.args[3] == "failure"]
    assert len(failures) == 3
    assert failures[0].kwargs["reason"] == "HTTP 400"
    for failure in failures[1:]:
        assert failure.kwargs == {
            "reason": f"not attempted: destination quota reached (400 error - {MAPPING_LIMIT})",
            "failure_class": "destination_quota_reached",
        }
    summaries = [
        call
        for call in mock_config.logger.error.call_args_list
        if call.args[0].startswith("%s: destination quota reached")
    ]
    assert len(summaries) == 1
    assert summaries[0].args == (
        "%s: destination quota reached (%s); %d remaining creates not attempted",
        "authn_mappings",
        "at most 1000 mappings",
        2,
    )


@pytest.mark.parametrize(
    "resource_type,status,body,blocked",
    [
        ("authn_mappings", 400, MAPPING_LIMIT.upper(), True),
        ("authn_mappings", 403, MAPPING_LIMIT, True),
        ("authn_mappings", 400, "An org can have at most 25 mappings.", True),
        ("authn_mappings", 403, "An org can have AT MOST 2500 MAPPINGS.", True),
        ("authn_mappings", 409, MAPPING_LIMIT, False),
        ("authn_mappings", 429, MAPPING_LIMIT, False),
        ("authn_mappings", 500, MAPPING_LIMIT, False),
        ("authn_mappings", 400, "at most 1000 values per mapping", False),
        ("authn_mappings", 400, "limit reached", False),
        ("authn_mappings", 400, None, False),
        ("authn_mappings", 403, "", False),
        ("logs_archives", 400, MAPPING_LIMIT, False),
        ("logs_archives", 400, "External archives : limit reached", False),
        ("logs_indexes", 403, "Out of contract retentions are not authorized for your organization", False),
        ("roles", 400, "this endpoint has reached the maximum limit for user role assignments.", False),
        ("users", 403, "this endpoint has reached the maximum limit for user role assignments.", False),
    ],
)
def test_quota_matcher_preserves_other_failures(mock_config, resource_type, status, body, blocked):
    handler = _handler(mock_config, (resource_type,))
    mock_config.destination_client.post.side_effect = [_error(status, body), None]

    async def run():
        for _id in ("first", "second"):
            _add(mock_config, resource_type, _id)
            await handler._apply_resource_cb((resource_type, _id))

    asyncio.run(run())
    assert mock_config.destination_client.post.await_count == (1 if blocked else 2)
    assert handler.worker.counter.failure == (2 if blocked else 1)
    assert handler.worker.counter.successes == (0 if blocked else 1)


def test_quota_on_update_does_not_block_creates(mock_config):
    handler = _handler(mock_config)
    resource = mock_config.resources["authn_mappings"]
    resource._update_resource.side_effect = _error()
    _add(mock_config, "authn_mappings", "existing")
    _add(mock_config, "authn_mappings", "new")
    mock_config.state.destination["authn_mappings"]["existing"] = {"id": "existing", "value": "old"}

    async def run():
        await handler._apply_resource_cb(("authn_mappings", "existing"))
        await handler._apply_resource_cb(("authn_mappings", "new"))

    asyncio.run(run())
    resource._create_resource.assert_awaited_once()
    assert handler.worker.counter.failure == 1
    assert handler.worker.counter.successes == 1


def test_apply_authn_mappings_create_quota_and_summary_after_persisting_state(mock_config):
    from datadog_sync.constants import FALSE

    handler = _handler(mock_config)
    mock_config.resources = {
        "authn_mappings": AuthNMappings(mock_config),
        "logs_archives": LogsArchives(mock_config),
    }
    for model in mock_config.resources.values():
        model._send_action_metrics = AsyncMock()
    graph = {("authn_mappings", _id): set() for _id in ("first", "second", "third")}
    graph[("logs_archives", "other")] = set()
    for resource_type, _id in graph:
        _add(mock_config, resource_type, _id)
        mock_config.state.source[resource_type][_id]["relationships"] = {}
    handler._quota_errors["authn_mappings"] = _error()
    handler._quota_unattempted["authn_mappings"] = 99
    handler.get_dependency_graph = MagicMock(return_value=(graph, set(), 0))
    handler._map_existing_resources = AsyncMock()
    handler._maybe_refresh_destination_state = MagicMock()
    handler.worker.init_workers = AsyncMock()
    mock_config.cleanup = FALSE
    mock_config.create_global_downtime = False
    mock_config.show_progress_bar = False
    refusal = _error(body="An org can have at most 25 mappings.")
    mock_config.destination_client.post.side_effect = [refusal, {"data": {"id": "destination-archive"}}]

    async def schedule(additional_coros=()):
        for coro in additional_coros:
            coro.close()
        if additional_coros:
            for item in handler.sorter.get_ready():
                await handler._apply_resource_cb(item)

    handler.worker.schedule_workers = AsyncMock(side_effect=schedule)

    def assert_summary_not_yet_emitted():
        assert not any(
            call.args[0].startswith("%s: destination quota reached")
            for call in mock_config.logger.error.call_args_list
        )

    mock_config.state.dump_state.side_effect = assert_summary_not_yet_emitted
    with patch("datadog_sync.utils.resources_handler.format_exc_for_log", side_effect=str) as format_error:
        asyncio.run(handler.apply_resources())

    assert [call.args[0] for call in mock_config.destination_client.post.await_args_list] == [
        "/api/v2/authn_mappings",
        "/api/v2/logs/config/archives",
    ]
    assert mock_config.state.destination["authn_mappings"] == {}
    assert mock_config.state.destination["logs_archives"]["other"] == {"id": "destination-archive"}
    errors = [call.args[0] for call in format_error.call_args_list]
    assert errors[0] is refusal
    for error in errors[1:]:
        assert isinstance(error, QuotaReachedSkip)
        assert error.__cause__ is refusal
        assert str(error) == f"not attempted: destination quota reached ({refusal})"
    failures = [call for call in handler._emit.call_args_list if call.args[3] == "failure"]
    assert [call.args[1] for call in failures] == ["first", "second", "third"]
    assert failures[0].kwargs["reason"] == "HTTP 400"
    assert all(
        call.kwargs["reason"] == f"not attempted: destination quota reached ({refusal})" for call in failures[1:]
    )
    mock_config.state.dump_state.assert_called_once()
    summaries = [
        call
        for call in mock_config.logger.error.call_args_list
        if call.args[0].startswith("%s: destination quota reached")
    ]
    assert len(summaries) == 1
    assert summaries[0].args[2:] == ("at most 25 mappings", 2)
    assert handler.worker.counter.failure == 3
    assert handler.worker.counter.successes == 1
    assert handler.worker.counter.skipped == 0


def test_waiting_create_checks_quota_after_acquiring_semaphore(mock_config):
    handler = _handler(mock_config)
    resource = mock_config.resources["authn_mappings"]

    async def run():
        resource.resource_config.async_semaphore = asyncio.Semaphore(1)
        started = asyncio.Event()
        release = asyncio.Event()

        async def post(*args):
            started.set()
            await release.wait()
            raise _error()

        mock_config.destination_client.post.side_effect = post
        for _id in ("first", "second"):
            _add(mock_config, "authn_mappings", _id)
        first = asyncio.create_task(handler._apply_resource_cb(("authn_mappings", "first")))
        await started.wait()
        second = asyncio.create_task(handler._apply_resource_cb(("authn_mappings", "second")))
        await asyncio.sleep(0)
        assert not second.done()
        release.set()
        await asyncio.gather(first, second)

    asyncio.run(run())
    mock_config.destination_client.post.assert_awaited_once()
    assert handler.worker.counter.failure == 2
    assert handler._quota_unattempted["authn_mappings"] == 1
