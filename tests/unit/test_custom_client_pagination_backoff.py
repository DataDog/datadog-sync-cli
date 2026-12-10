"""Same-page 5xx retries are opt-in and bounded, without truncating results."""

import asyncio
import random
import time

import aiohttp
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from datadog_sync.model.roles import Roles
from datadog_sync.model.notebooks import Notebooks
from datadog_sync.utils import custom_client
from datadog_sync.utils.custom_client import CustomClient, PaginationConfig
from datadog_sync.utils.resource_utils import CustomClientHTTPError


def http_error(status=500):
    return CustomClientHTTPError(SimpleNamespace(status=status, message="synthetic failure"))


def make_client(budget=180):
    return CustomClient("https://example.invalid", {}, retry_timeout=budget, timeout=1, send_metrics=False)


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]

    async def sleep(delay):
        now[0] += delay

    monkeypatch.setattr(custom_client, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(custom_client.asyncio, "sleep", AsyncMock(side_effect=sleep))
    monkeypatch.setattr(random, "uniform", lambda low, high: (low + high) / 2)
    return now


def test_transient_500s_retry_same_page_without_halving(clock):
    client = make_client()
    calls = []
    failures = 0

    async def get(path, *, params):
        nonlocal failures
        size, page = params["page[size]"], params["page[number]"]
        calls.append((page, size))
        if page == 1 and failures < 4:
            failures += 1
            raise http_error()
        return {"data": list(range(page * size, min((page + 1) * size, 5))), "meta": {"page": {"total_count": 5}}}

    result = asyncio.run(
        client.paginated_request(get)(
            "/roles", pagination_config=PaginationConfig(page_size=2), halve_on_5xx=False, require_complete=True
        )
    )
    assert result == list(range(5))
    assert calls == [(0, 2)] + [(1, 2)] * 5 + [(2, 2)]
    assert [call.args[0] for call in custom_client.asyncio.sleep.await_args_list] == [5, 15, 30, 60]


@pytest.mark.parametrize("require_complete", [False, True])
def test_persistent_500_exhausts_budget_and_raises_original_error(clock, require_complete):
    client = make_client(budget=180)
    original = http_error()
    calls = []

    async def get(path, *, params):
        calls.append(dict(params))
        clock[0] += 3
        if params["page[number]"] == 0:
            return {"data": [0, 1], "meta": {"page": {"total_count": 5}}}
        raise original if len(calls) == 2 else http_error()

    with pytest.raises(CustomClientHTTPError) as failure:
        asyncio.run(
            client.paginated_request(get)(
                "/roles",
                pagination_config=PaginationConfig(page_size=2),
                halve_on_5xx=False,
                require_complete=require_complete,
            )
        )
    assert failure.value is original
    assert len(calls) <= 8
    assert all(call["page[size]"] == 2 for call in calls)
    assert clock[0] <= 279


def test_healthy_long_listing_resets_retry_budget_after_each_page(clock):
    client = make_client(budget=10)
    calls = []
    failed_pages = set()

    async def get(path, *, params):
        size, page = params["page[size]"], params["page[number]"]
        calls.append((page, size))
        # Successful traversal can outlast one retry window without being truncated.
        clock[0] += 20 if page == 0 else 1
        if page in {1, 2} and page not in failed_pages:
            failed_pages.add(page)
            raise http_error()
        return {"data": list(range(page * size, min((page + 1) * size, 5))), "meta": {"page": {"total_count": 5}}}

    assert asyncio.run(
        client.paginated_request(get)("/roles", pagination_config=PaginationConfig(page_size=2), halve_on_5xx=False)
    ) == list(range(5))
    assert calls == [(0, 2), (1, 2), (1, 2), (2, 2), (2, 2)]
    assert clock[0] > client.retry_timeout


def test_same_page_retry_preserves_custom_pagination_offset(clock):
    client = make_client()
    config = replace(Notebooks.pagination_config, page_size=2)
    calls = []

    async def get(path, *, params):
        offset = params[config.page_number_param]
        calls.append(offset)
        if len(calls) == 2:
            raise http_error()
        return {"data": list(range(offset, min(offset + 2, 5))), "meta": {"page": {"total_count": 5}}}

    assert asyncio.run(
        client.paginated_request(get)("/resources", pagination_config=config, halve_on_5xx=False)
    ) == list(range(5))
    assert calls == [0, 2, 2, 4]


def test_other_callers_still_halve_by_default(clock):
    client = make_client()
    calls = []

    async def get(path, *, params):
        calls.append(dict(params))
        if len(calls) == 1:
            raise http_error()
        return {"data": [], "meta": {"page": {"total_count": 0}}}

    assert asyncio.run(client.paginated_request(get)("/other")) == []
    assert [call["page[size]"] for call in calls] == [100, 50]
    custom_client.asyncio.sleep.assert_not_awaited()


def test_roles_full_map_opts_in_without_changing_source_listing(mock_config, clock):
    client = make_client()
    calls = []

    async def get(path, *, params):
        calls.append(dict(params))
        if len(calls) == 1:
            raise http_error()
        return {"data": [], "meta": {"page": {"total_count": 0}}}

    client.get = get
    mock_config.destination_client = client
    roles = Roles(mock_config)
    assert asyncio.run(roles.get_destination_roles_mapping()) == {}
    assert [call["page[size]"] for call in calls] == [100, 100]
    calls.clear()
    assert asyncio.run(roles.get_resources(client)) == []
    assert [call["page[size]"] for call in calls] == [100, 50]


def test_retry_request_cannot_overrun_remaining_page_budget(monkeypatch):
    client = make_client(budget=60)
    elapsed = [0.0]
    monotonic = time.monotonic

    async def sleep(delay):
        elapsed[0] += 269.99

    monkeypatch.setattr(custom_client, "time", SimpleNamespace(monotonic=lambda: monotonic() + elapsed[0]))
    monkeypatch.setattr(custom_client.asyncio, "sleep", AsyncMock(side_effect=sleep))
    original = http_error()
    calls = []
    cancelled = []

    async def get(path, *, params):
        calls.append(dict(params))
        if len(calls) == 1:
            raise original
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(True)

    with pytest.raises(CustomClientHTTPError) as failure:
        asyncio.run(client.paginated_request(get)("/roles", halve_on_5xx=False))
    assert failure.value is original
    assert len(calls) == 2
    assert cancelled == [True]


@pytest.mark.parametrize("status", [401, 403, 429])
def test_non_5xx_retry_error_still_fails_closed(clock, status):
    client = make_client()
    calls = []

    async def get(path, *, params):
        calls.append(dict(params))
        raise http_error(500 if len(calls) == 1 else status)

    with pytest.raises(CustomClientHTTPError) as failure:
        asyncio.run(client.paginated_request(get)("/roles", halve_on_5xx=False, require_complete=True))
    assert failure.value.status_code == status
    assert len(calls) == 2
    assert calls[0] == calls[1]


@pytest.mark.parametrize("persistent", [False, True])
def test_default_http_budget_reaches_every_page_backoff_bucket(clock, persistent):
    client = make_client(budget=60)
    original = http_error()
    calls = []

    async def get(path, *, params):
        calls.append(dict(params))
        clock[0] += 2
        if persistent or len(calls) <= 4:
            raise original
        return {"data": []}

    async def run():
        return await client.paginated_request(get)("/roles", halve_on_5xx=False, require_complete=True)

    if persistent:
        with pytest.raises(CustomClientHTTPError) as failure:
            asyncio.run(run())
        assert failure.value is original
    else:
        assert asyncio.run(run()) == []
    delays = [call.args[0] for call in custom_client.asyncio.sleep.await_args_list]
    assert delays[:4] == [5, 15, 30, 60]
    assert len(calls) >= 5
    assert all(call == calls[0] for call in calls)
    assert clock[0] < 275


def test_real_request_with_retry_reaches_every_page_backoff_bucket_on_504(clock, monkeypatch):
    client = make_client(budget=60)
    monkeypatch.setattr(custom_client, "time", SimpleNamespace(time=lambda: clock[0], monotonic=lambda: clock[0]))
    calls = []
    response = MagicMock()
    response.__aenter__.return_value = response
    response.text = AsyncMock(return_value="gateway timeout")
    response.json = AsyncMock(return_value={"data": []})

    @custom_client.request_with_retry
    async def request(client, path, *, params):
        calls.append(dict(params))
        clock[0] += 1
        response.raise_for_status.side_effect = (
            aiohttp.ClientResponseError(
                SimpleNamespace(real_url="https://example.invalid/roles"), (), status=504, headers={}
            )
            if len(calls) <= 8
            else None
        )
        return response

    async def get(path, *, params):
        return await request(client, path, params=params)

    assert asyncio.run(client.paginated_request(get)("/roles", halve_on_5xx=False, require_complete=True)) == []
    sleeps = [call.args[0] for call in custom_client.asyncio.sleep.await_args_list]
    assert sleeps[::2] == [30, 30, 30, 30]  # Real HTTP overload backoffs precede each page backoff.
    assert sleeps[1::2] == [5, 15, 30, 60]
    assert len(calls) == 9
    assert all(call == calls[0] for call in calls)


def test_socket_timeout_inside_page_window_retries_before_deadline(clock):
    client = make_client(budget=60)
    calls = []

    async def get(path, *, params):
        calls.append(dict(params))
        if len(calls) == 1:
            raise http_error()
        if len(calls) == 2:
            raise aiohttp.ServerTimeoutError("synthetic read timeout")
        return {"data": []}

    assert asyncio.run(client.paginated_request(get)("/roles", halve_on_5xx=False, require_complete=True)) == []
    assert len(calls) == 3
    assert all(call == calls[0] for call in calls)
    assert [call.args[0] for call in custom_client.asyncio.sleep.await_args_list] == [5, 15]


def test_timeout_without_page_retry_window_is_not_relabelled(clock):
    timeout = aiohttp.ServerTimeoutError("synthetic read timeout")
    get = AsyncMock(side_effect=timeout)
    with pytest.raises(aiohttp.ServerTimeoutError) as failure:
        asyncio.run(make_client().paginated_request(get)("/roles", halve_on_5xx=False))
    assert failure.value is timeout
    get.assert_awaited_once()
