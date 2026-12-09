# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest

from datadog_sync.model.metric_percentiles import (
    FAILURE_CLASS_DESTINATION_METRIC_NOT_CONFIGURABLE,
    MetricPercentiles,
)
from datadog_sync.utils.resource_utils import (
    FAILURE_CLASS_DESTINATION_METRIC_MISSING,
    CustomClientHTTPError,
    SkipResource,
)


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _http_error(status: int, message: str = "err") -> CustomClientHTTPError:
    return CustomClientHTTPError(SimpleNamespace(status=status, message="err"), message=message)


@pytest.fixture
def metric_percentiles(mock_config):
    mock_config.destination_client = AsyncMock()
    return MetricPercentiles(mock_config)


def _metric_data(*names: str):
    return [{"id": name, "type": "metrics"} for name in names]


def test_get_resources_two_calls_merge_enabled_and_disabled(metric_percentiles):
    client = AsyncMock()
    client.get = AsyncMock(
        side_effect=[
            {"data": _metric_data("enabled.metric.one", "enabled.metric.two"), "meta": {"pagination": {}}},
            {"data": _metric_data("disabled.metric.one"), "meta": {"pagination": {}}},
        ]
    )

    resources = _run(metric_percentiles.get_resources(client))

    assert client.get.await_count == 2
    enabled_call, disabled_call = client.get.await_args_list
    assert enabled_call.args[0] == "/api/v2/metrics"
    assert enabled_call.kwargs["params"]["filter[include_percentiles]"] == "true"
    assert enabled_call.kwargs["params"]["filter[metric_type]"] == "distribution"
    assert enabled_call.kwargs["params"]["window[seconds]"] == 14 * 86400
    assert "page[cursor]" not in enabled_call.kwargs["params"]
    assert disabled_call.kwargs["params"]["filter[include_percentiles]"] == "false"

    assert sorted(resources, key=lambda r: r["metric_name"]) == [
        {"metric_name": "disabled.metric.one", "include_percentiles": False},
        {"metric_name": "enabled.metric.one", "include_percentiles": True},
        {"metric_name": "enabled.metric.two", "include_percentiles": True},
    ]


def test_get_resources_follows_next_cursor(metric_percentiles):
    client = AsyncMock()
    client.get = AsyncMock(
        side_effect=[
            {"data": _metric_data("enabled.page.one"), "meta": {"pagination": {"next_cursor": "cursor-1"}}},
            {"data": _metric_data("enabled.page.two"), "meta": {"pagination": {}}},
            {"data": _metric_data("disabled.page.one"), "meta": {"pagination": {}}},
        ]
    )

    resources = _run(metric_percentiles.get_resources(client))

    assert client.get.await_count == 3
    _, second_call, _ = client.get.await_args_list
    assert second_call.kwargs["params"]["page[cursor]"] == "cursor-1"
    assert {r["metric_name"] for r in resources} == {
        "enabled.page.one",
        "enabled.page.two",
        "disabled.page.one",
    }


def test_get_resources_metric_reported_only_once_per_boolean(metric_percentiles):
    # A metric can only be reported by one of the two calls (include_percentiles is
    # a single boolean field), but guard against the merge silently deduplicating
    # across a boundary in a way that would hide a real destination inconsistency.
    client = AsyncMock()
    client.get = AsyncMock(
        side_effect=[
            {"data": _metric_data("only.metric"), "meta": {"pagination": {}}},
            {"data": [], "meta": {"pagination": {}}},
        ]
    )

    resources = _run(metric_percentiles.get_resources(client))

    assert resources == [{"metric_name": "only.metric", "include_percentiles": True}]


def test_update_resource_existing_metric_enables_percentiles(metric_percentiles):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(return_value={"type": "distribution"})
    client.patch = AsyncMock(return_value={})

    _id, resource = _run(
        metric_percentiles.update_resource("custom.metric", {"metric": "custom.metric", "include_percentiles": True})
    )

    assert _id == "custom.metric"
    assert resource == {"metric": "custom.metric", "include_percentiles": True}
    client.get.assert_awaited_once_with("/api/v1/metrics/custom.metric")
    client.patch.assert_awaited_once_with(
        "/metric/distribution/summary_aggr/percentiles/enable",
        {"metric_names": ["custom.metric"]},
    )


def test_update_resource_existing_metric_disables_percentiles(metric_percentiles):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(return_value={"type": "distribution"})
    client.patch = AsyncMock(return_value={})

    _run(metric_percentiles.update_resource("custom.metric", {"metric": "custom.metric", "include_percentiles": False}))

    client.get.assert_awaited_once_with("/api/v1/metrics/custom.metric")
    client.patch.assert_awaited_once_with(
        "/metric/distribution/summary_aggr/percentiles/disable",
        {"metric_names": ["custom.metric"]},
    )


def test_update_resource_probe_404_raises_typed_skip(metric_percentiles):
    # The bulk-toggle endpoints return 200 for missing metrics (reporting them
    # in "unsuccessful"), so the probe is the only path that classifies a
    # missing metric as destination_metric_missing. Without it, callers cannot
    # repair and retry, and the percentile config is silently absent.
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(side_effect=_http_error(404))
    client.patch = AsyncMock(return_value={})

    with pytest.raises(SkipResource) as exc_info:
        _run(
            metric_percentiles.update_resource(
                "custom.metric",
                {"metric": "custom.metric", "include_percentiles": True},
            )
        )

    assert "custom.metric" in str(exc_info.value)
    assert "not present on destination" in str(exc_info.value)
    assert exc_info.value.failure_class == FAILURE_CLASS_DESTINATION_METRIC_MISSING
    assert exc_info.value.outcome_reason == FAILURE_CLASS_DESTINATION_METRIC_MISSING
    assert exc_info.value.outcome_details == {
        "metric_name": "custom.metric",
        "operation": "percentiles_enable",
    }
    client.get.assert_awaited_once_with("/api/v1/metrics/custom.metric")
    client.patch.assert_not_awaited()


def test_update_resource_probe_non_404_error_propagates(metric_percentiles):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(side_effect=_http_error(500))
    client.patch = AsyncMock(return_value={})

    with pytest.raises(CustomClientHTTPError) as exc_info:
        _run(
            metric_percentiles.update_resource(
                "custom.metric",
                {"metric": "custom.metric", "include_percentiles": True},
            )
        )

    assert exc_info.value.status_code == 500
    client.get.assert_awaited_once_with("/api/v1/metrics/custom.metric")
    client.patch.assert_not_awaited()


def test_update_resource_missing_destination_metric_patch_raises_skip(metric_percentiles):
    # Defense-in-depth: if the toggle endpoint ever returns an HTTP error for a
    # missing metric instead of a 200 "unsuccessful", still classify it as
    # destination_metric_missing. The probe above catches the 200 case.
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(return_value={"type": "distribution"})
    client.patch = AsyncMock(side_effect=_http_error(404, '{"errors":["custom.metric not found"]}'))

    with pytest.raises(SkipResource) as exc_info:
        _run(
            metric_percentiles.update_resource(
                "custom.metric",
                {"metric": "custom.metric", "include_percentiles": True},
            )
        )

    assert "custom.metric" in str(exc_info.value)
    assert "not present on destination" in str(exc_info.value)
    assert exc_info.value.failure_class == FAILURE_CLASS_DESTINATION_METRIC_MISSING
    assert exc_info.value.outcome_details == {
        "metric_name": "custom.metric",
        "operation": "percentiles_enable",
    }
    client.get.assert_awaited_once_with("/api/v1/metrics/custom.metric")
    client.patch.assert_awaited_once()


def test_update_resource_metric_not_found_patch_raises_skip(metric_percentiles):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(return_value={"type": "distribution"})
    client.patch = AsyncMock(side_effect=_http_error(500, '{"detail":"metric not found"}'))

    with pytest.raises(SkipResource) as exc_info:
        _run(
            metric_percentiles.update_resource(
                "custom.metric",
                {"metric": "custom.metric", "include_percentiles": True},
            )
        )

    assert "custom.metric" in str(exc_info.value)
    assert "not present on destination" in str(exc_info.value)
    assert exc_info.value.failure_class == FAILURE_CLASS_DESTINATION_METRIC_MISSING
    assert exc_info.value.outcome_details == {
        "metric_name": "custom.metric",
        "operation": "percentiles_enable",
    }
    client.get.assert_awaited_once_with("/api/v1/metrics/custom.metric")
    client.patch.assert_awaited_once()


def test_update_resource_destination_reports_unsuccessful_raises_skip(metric_percentiles):
    # The bulk toggle endpoint returns 200 even when it declines to touch a metric
    # (e.g. its summary_aggr source isn't percentile-configurable) - it reports the
    # rejection in "unsuccessful" instead of raising. Without confirmation that
    # the requested state already exists, the rejection must remain a typed skip.
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(side_effect=[{"type": "distribution"}, {"data": []}])
    client.patch = AsyncMock(return_value={"updated": [], "unsuccessful": ["custom.metric"]})

    with pytest.raises(SkipResource) as exc_info:
        _run(
            metric_percentiles.update_resource(
                "custom.metric",
                {"metric": "custom.metric", "include_percentiles": True},
            )
        )

    assert "custom.metric" in str(exc_info.value)
    assert exc_info.value.failure_class == FAILURE_CLASS_DESTINATION_METRIC_NOT_CONFIGURABLE
    assert exc_info.value.outcome_details == {
        "metric_name": "custom.metric",
        "operation": "percentiles_enable",
    }
    assert client.get.await_args_list[0] == call("/api/v1/metrics/custom.metric")
    assert client.get.await_args_list[1].args == ("/api/v2/metrics",)
    client.patch.assert_awaited_once()


@pytest.mark.parametrize("include_percentiles", [False, True])
@pytest.mark.parametrize("action", ["create", "update"])
def test_declined_toggle_records_api_confirmed_matching_state(metric_percentiles, include_percentiles, action):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(side_effect=[{"type": None}, {"data": _metric_data("product.usage.bytes")}])
    client.patch = AsyncMock(return_value={"updated": [], "unsuccessful": ["product.usage.bytes"]})
    resource = {"metric": "product.usage.bytes", "include_percentiles": include_percentiles}

    _run(getattr(metric_percentiles, f"_{action}_resource")("product.usage.bytes", resource))

    assert metric_percentiles.config.state.destination["metric_percentiles"]["product.usage.bytes"] == resource
    client.get.assert_has_awaits(
        [
            call("/api/v1/metrics/product.usage.bytes"),
            call(
                "/api/v2/metrics",
                params={
                    "filter[metrics.id]": "product.usage.bytes",
                    "filter[metric_type]": "distribution",
                    "filter[include_percentiles]": "true" if include_percentiles else "false",
                    "window[seconds]": 14 * 86400,
                    "page[size]": 10000,
                },
            ),
        ]
    )
    assert client.get.await_count == 2
    client.patch.assert_awaited_once_with(
        "/metric/distribution/summary_aggr/percentiles/" + ("enable" if include_percentiles else "disable"),
        {"metric_names": ["product.usage.bytes"]},
    )


@pytest.mark.parametrize("include_percentiles", [False, True])
@pytest.mark.parametrize(
    "data",
    [
        [],
        [{"id": "product.usage.bytes.extra", "type": "metrics"}],
        [{"id": "PRODUCT.USAGE.BYTES", "type": "metrics"}],
        [{"id": "product.usage.bytes", "type": "manage_tags"}],
        [{"id": "product.usage.bytes", "attributes": {}}],
    ],
)
def test_declined_toggle_without_exact_metric_confirmation_does_not_record_state(
    metric_percentiles, include_percentiles, data
):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(side_effect=[{"type": "distribution"}, {"data": data}])
    client.patch = AsyncMock(return_value={"updated": [], "unsuccessful": ["product.usage.bytes"]})
    resource = {"metric": "product.usage.bytes", "include_percentiles": include_percentiles}

    with pytest.raises(SkipResource) as exc_info:
        _run(metric_percentiles._create_resource("product.usage.bytes", resource))

    assert exc_info.value.failure_class == FAILURE_CLASS_DESTINATION_METRIC_NOT_CONFIGURABLE
    assert "product.usage.bytes" not in metric_percentiles.config.state.destination["metric_percentiles"]
    assert client.get.await_args_list[1].kwargs["params"]["filter[include_percentiles]"] == (
        "true" if include_percentiles else "false"
    )


def test_declined_toggle_confirmation_follows_cursor(metric_percentiles):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(
        side_effect=[
            {"type": "distribution"},
            {
                "data": _metric_data("product.usage.bytes.extra"),
                "meta": {"pagination": {"next_cursor": "next-page"}},
            },
            {"data": _metric_data("product.usage.bytes")},
        ]
    )
    client.patch = AsyncMock(return_value={"unsuccessful": ["product.usage.bytes"]})
    resource = {"metric": "product.usage.bytes", "include_percentiles": False}

    assert _run(metric_percentiles.update_resource("product.usage.bytes", resource)) == (
        "product.usage.bytes",
        resource,
    )

    assert "page[cursor]" not in client.get.await_args_list[1].kwargs["params"]
    assert client.get.await_args_list[2].kwargs["params"]["page[cursor]"] == "next-page"


@pytest.mark.parametrize("status", [403, 410, 429, 500])
def test_declined_toggle_confirmation_error_does_not_overwrite_state(metric_percentiles, status):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(side_effect=[{"type": "distribution"}, _http_error(status)])
    client.patch = AsyncMock(return_value={"unsuccessful": ["product.usage.bytes"]})
    previous = {"metric": "product.usage.bytes", "include_percentiles": True}
    metric_percentiles.config.state.destination["metric_percentiles"]["product.usage.bytes"] = previous.copy()

    with pytest.raises(CustomClientHTTPError) as exc_info:
        _run(
            metric_percentiles._update_resource(
                "product.usage.bytes", {"metric": "product.usage.bytes", "include_percentiles": False}
            )
        )

    assert exc_info.value.status_code == status
    assert metric_percentiles.config.state.destination["metric_percentiles"]["product.usage.bytes"] == previous


@pytest.mark.parametrize("include_percentiles", [False, True])
def test_declined_mismatched_toggle_preserves_previous_state(metric_percentiles, include_percentiles):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(side_effect=[{"type": "distribution"}, {"data": []}])
    client.patch = AsyncMock(return_value={"unsuccessful": ["product.usage.bytes"]})
    previous = {"metric": "product.usage.bytes", "include_percentiles": not include_percentiles}
    metric_percentiles.config.state.destination["metric_percentiles"]["product.usage.bytes"] = previous.copy()

    with pytest.raises(SkipResource) as exc_info:
        _run(
            metric_percentiles._update_resource(
                "product.usage.bytes", {"metric": "product.usage.bytes", "include_percentiles": include_percentiles}
            )
        )

    assert exc_info.value.failure_class == FAILURE_CLASS_DESTINATION_METRIC_NOT_CONFIGURABLE
    assert metric_percentiles.config.state.destination["metric_percentiles"]["product.usage.bytes"] == previous


def test_declined_toggle_malformed_confirmation_does_not_record_state(metric_percentiles):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(side_effect=[{"type": None}, {}])
    client.patch = AsyncMock(return_value={"unsuccessful": ["product.usage.bytes"]})

    with pytest.raises(KeyError, match="data"):
        _run(
            metric_percentiles._create_resource(
                "product.usage.bytes", {"metric": "product.usage.bytes", "include_percentiles": False}
            )
        )

    assert "product.usage.bytes" not in metric_percentiles.config.state.destination["metric_percentiles"]


def test_update_resource_destination_reports_other_metric_unsuccessful_does_not_raise(metric_percentiles):
    # Only this resource's own id in "unsuccessful" should trigger a skip.
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(return_value={"type": "distribution"})
    client.patch = AsyncMock(return_value={"updated": ["custom.metric"], "unsuccessful": ["other.metric"]})

    _id, resource = _run(
        metric_percentiles.update_resource(
            "custom.metric",
            {"metric": "custom.metric", "include_percentiles": True},
        )
    )

    assert _id == "custom.metric"
    assert resource == {"metric": "custom.metric", "include_percentiles": True}
    client.get.assert_awaited_once_with("/api/v1/metrics/custom.metric")


def test_update_resource_non_metric_not_found_400_patch_error_propagates(metric_percentiles):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(return_value={"type": "distribution"})
    client.patch = AsyncMock(side_effect=_http_error(400, "Bad Request"))

    with pytest.raises(CustomClientHTTPError) as exc_info:
        _run(
            metric_percentiles.update_resource(
                "custom.metric",
                {"metric": "custom.metric", "include_percentiles": True},
            )
        )

    assert exc_info.value.status_code == 400
    client.get.assert_awaited_once_with("/api/v1/metrics/custom.metric")


def test_update_resource_non_metric_not_found_patch_error_propagates(metric_percentiles):
    client = metric_percentiles.config.destination_client
    client.get = AsyncMock(return_value={"type": "distribution"})
    client.patch = AsyncMock(side_effect=_http_error(500, "Internal Server Error"))

    with pytest.raises(CustomClientHTTPError) as exc_info:
        _run(
            metric_percentiles.update_resource(
                "custom.metric",
                {"metric": "custom.metric", "include_percentiles": True},
            )
        )

    assert exc_info.value.status_code == 500
    client.get.assert_awaited_once_with("/api/v1/metrics/custom.metric")
