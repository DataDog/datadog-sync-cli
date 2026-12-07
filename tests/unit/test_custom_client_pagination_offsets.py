# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

import asyncio
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import pytest

from datadog_sync.model.downtime_schedules import DowntimeSchedules
from datadog_sync.model.notebooks import Notebooks
from datadog_sync.model.powerpacks import Powerpacks
from datadog_sync.utils.custom_client import CustomClient, PaginationConfig, request_with_retry
from datadog_sync.utils.resource_utils import CustomClientHTTPError


def make_client():
    return CustomClient("https://api.datadoghq.com", {}, retry_timeout=60, timeout=30, send_metrics=False)


def http_error(status):
    return CustomClientHTTPError(SimpleNamespace(status=status, message="test error"), message="test error")


@pytest.mark.parametrize("start_page,first_failure", [(0, 0), (0, 100), (0, 200), (2, 200)])
@pytest.mark.parametrize("total", [400, 503])
def test_paginated_request_halving_preserves_absolute_offsets(start_page, first_failure, total, caplog):
    failures = {100: first_failure, 50: first_failure + 50, 25: 300, 12: 312, 6: 318, 3: 321, 1: 322}
    calls = []
    fetched_ids = []
    failed_sizes = []

    async def get(path, *, params):
        size, page = params["page[size]"], params["page[number]"]
        offset = size * page
        calls.append((offset, size))
        assert len(calls) <= 150, "pagination did not terminate"
        if failures.get(size) == offset:
            failed_sizes.append(size)
            if size != 1:
                del failures[size]
            raise http_error(500)
        ids = list(range(offset, min(offset + size, total)))
        fetched_ids.extend(ids)
        return {"data": ids, "meta": {"page": {"total_count": total}}}

    config = PaginationConfig(page_number=start_page)
    result = asyncio.run(make_client().paginated_request(get)("/roles", pagination_config=config))
    expected = [resource_id for resource_id in range(start_page * 100, total) if resource_id != 322]
    assert result == expected
    assert Counter(fetched_ids) == Counter(expected)
    assert failed_sizes == [100, 50, 25, 12, 6, 3, 1]
    assert (323, 1) in calls  # The persistent singleton is deliberately skipped.
    if total > 400:
        assert (400, 100) in calls  # Restore at the original-size boundary, not page + 1.
    else:
        assert all(offset < total for offset, _ in calls)
    assert "Error isolated, skipping resource" in caplog.text


@pytest.mark.parametrize("start_page", [0, 2])
@pytest.mark.parametrize("total", [500, 503])
def test_paginated_request_default_normal_traversal(start_page, total):
    calls = []

    async def get(path, *, params):
        size, page = params["page[size]"], params["page[number]"]
        calls.append(page)
        assert len(calls) <= 6
        return {
            "data": list(range(page * size, min((page + 1) * size, total))),
            "meta": {"page": {"total_count": total}},
        }

    config = PaginationConfig(page_number=start_page)
    result = asyncio.run(make_client().paginated_request(get)("/roles", pagination_config=config))
    assert result == list(range(start_page * 100, total))
    assert calls == list(range(start_page, (total + 99) // 100))


@pytest.mark.parametrize(
    "config", [Notebooks.pagination_config, Powerpacks.pagination_config, DowntimeSchedules.pagination_config]
)
def test_paginated_request_custom_callback_normal_traversal(config):
    config = replace(config, page_size=2)
    calls = []

    async def get(path, *, params):
        offset = params[config.page_number_param]
        calls.append(offset)
        assert len(calls) <= 4
        return {"data": list(range(offset, min(offset + 2, 5))), "meta": {"page": {"total_count": 5}}}

    result = asyncio.run(make_client().paginated_request(get)("/resources", pagination_config=config))
    assert result == list(range(5))
    assert calls == [0, 2, 4]


@pytest.mark.parametrize("status", [400, 401, 403, 429])
def test_paginated_request_non_5xx_does_not_halve(status, caplog):
    calls = []

    async def get(path, *, params):
        calls.append(dict(params))
        assert len(calls) == 1
        raise http_error(status)

    assert asyncio.run(make_client().paginated_request(get)("/roles")) == []
    assert calls == [{"page[size]": 100, "page[number]": 0}]
    assert "TRUNCATED" in caplog.text


def test_request_with_retry_500_keeps_three_attempts_and_zero_five_second_delays(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("datadog_sync.utils.custom_client.asyncio.sleep", sleep)
    calls = []

    class Response:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def text(self):
            return "server error"

        def raise_for_status(self):
            raise aiohttp.ClientResponseError(
                SimpleNamespace(real_url="https://example.com"), (), status=500, message="server error", headers={}
            )

    @request_with_retry
    async def get(client):
        calls.append(1)
        assert len(calls) <= 3
        return Response()

    with pytest.raises(CustomClientHTTPError):
        asyncio.run(get(make_client()))
    assert len(calls) == 3
    assert [call.args[0] for call in sleep.await_args_list] == [0, 5]
