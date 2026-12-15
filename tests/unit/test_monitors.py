# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

"""
Unit tests for monitors resource handling.

These tests verify that custom check (service check) monitors with missing or
empty options.groupby are skipped at sync time rather than failing with a 400.
"""

import asyncio
from copy import deepcopy
from collections import defaultdict
import pytest
from unittest.mock import MagicMock

from datadog_sync.model.monitors import Monitors
from datadog_sync.utils.filter import process_filters
from datadog_sync.utils.resource_utils import SkipResource, ResourceConnectionError
from datadog_sync.utils.workers import Counter


class TestMonitorsPreResourceActionHook:
    """Test suite for monitors pre_resource_action_hook validation."""

    def _make_monitors(self):
        mock_config = MagicMock()
        mock_config.state = MagicMock()
        return Monitors(mock_config)

    @pytest.mark.parametrize(
        "grouping",
        ['.by("*")', '.by("host")', '.by("host", "env")', ".by('host')"],
    )
    @pytest.mark.parametrize("options", [None, {}, {"groupby": []}])
    def test_service_check_query_grouping_does_not_require_groupby_option(self, grouping, options):
        monitors = self._make_monitors()
        resource = {
            "type": "service check",
            "name": "Service check with query grouping",
            "query": f'"custom.check.health".over("env:test"){grouping}.last(1).count_by_status()',
            "options": options,
        }
        original = deepcopy(resource)

        asyncio.run(monitors.pre_resource_action_hook("service-check", resource))

        assert resource == original

    @pytest.mark.parametrize("grouping", [".by()", '.by("")', '.by("   ")', '.by("host"'])
    def test_service_check_empty_or_incomplete_query_grouping_raises_skip(self, grouping):
        monitors = self._make_monitors()
        resource = {
            "type": "service check",
            "query": f'"sample.health".over("*"){grouping}.last(1).count_by_status()',
            "options": {},
        }

        with pytest.raises(SkipResource):
            asyncio.run(monitors.pre_resource_action_hook("service-check", resource))

    def test_service_check_missing_groupby_raises_skip(self):
        """Service check monitor with no options.groupby should be skipped."""
        monitors = self._make_monitors()
        resource = {
            "id": 20438785,
            "type": "service check",
            "name": "Custom check without groupby",
            "options": {},
        }
        with pytest.raises(SkipResource) as exc_info:
            asyncio.run(monitors.pre_resource_action_hook("20438785", resource))
        assert (
            "group-by" in str(exc_info.value).lower()
            or "groupby" in str(exc_info.value).lower()
            or "group" in str(exc_info.value).lower()
        )

    def test_service_check_empty_groupby_raises_skip(self):
        """Service check monitor with empty options.groupby list should be skipped."""
        monitors = self._make_monitors()
        resource = {
            "id": 27474747,
            "type": "service check",
            "name": "Custom check with empty groupby",
            "options": {"groupby": []},
        }
        with pytest.raises(SkipResource):
            asyncio.run(monitors.pre_resource_action_hook("27474747", resource))

    def test_service_check_valid_groupby_does_not_skip(self):
        """Service check monitor with a populated options.groupby should NOT be skipped."""
        monitors = self._make_monitors()
        resource = {
            "id": 12345,
            "type": "service check",
            "name": "Custom check with valid groupby",
            "options": {"groupby": ["host", "service"]},
        }
        # Should not raise
        asyncio.run(monitors.pre_resource_action_hook("12345", resource))

    def test_non_service_check_monitor_not_affected(self):
        """Non-service-check monitors without groupby should not be skipped."""
        monitors = self._make_monitors()
        for monitor_type in ["metric alert", "event alert", "log alert", "query alert"]:
            resource = {
                "id": 99999,
                "type": monitor_type,
                "name": f"Monitor type {monitor_type}",
                "options": {},
            }
            # Should not raise
            asyncio.run(monitors.pre_resource_action_hook("99999", resource))

    def test_service_check_no_options_key_raises_skip(self):
        """Service check monitor with no 'options' key at all should be skipped."""
        monitors = self._make_monitors()
        resource = {
            "id": 11111,
            "type": "service check",
            "name": "Custom check no options",
        }
        with pytest.raises(SkipResource):
            asyncio.run(monitors.pre_resource_action_hook("11111", resource))

    def test_service_check_null_groupby_raises_skip(self):
        """Service check monitor with options.groupby=None should be skipped."""
        monitors = self._make_monitors()
        resource = {
            "id": 33333,
            "type": "service check",
            "name": "Custom check with null groupby",
            "options": {"groupby": None},
        }
        with pytest.raises(SkipResource):
            asyncio.run(monitors.pre_resource_action_hook("33333", resource))

    def test_service_check_null_options_raises_skip(self):
        """Service check monitor with options=None should not crash and should be skipped."""
        monitors = self._make_monitors()
        resource = {
            "id": 44444,
            "type": "service check",
            "name": "Custom check with null options",
            "options": None,
        }
        with pytest.raises(SkipResource):
            asyncio.run(monitors.pre_resource_action_hook("44444", resource))


class TestMonitorsFilter:
    """Filtering behavior specific to monitor access-control escape hatches."""

    def _make_monitors(self, skip_restricted=False, filters=None, filter_operator="OR"):
        config = MagicMock()
        config.filters = filters or {}
        config.filter_operator = filter_operator
        config.skip_monitors_with_restricted_roles = skip_restricted
        config.logger = MagicMock()
        return Monitors(config)

    def test_restricted_roles_allowed_by_default(self):
        monitors = self._make_monitors()
        resource = {"id": 269290576, "restricted_roles": ["role-src"]}

        assert monitors.filter(resource) is True

    def test_restricted_roles_filtered_when_flag_enabled(self):
        monitors = self._make_monitors(skip_restricted=True)
        resource = {"id": 269290576, "restricted_roles": ["role-src"]}

        assert monitors.filter(resource) is False
        monitors.config.logger.info.assert_called_once()

    def test_restriction_policy_principals_allowed_by_default(self):
        monitors = self._make_monitors()
        resource = {
            "id": 269290576,
            "restriction_policy": {
                "bindings": [
                    {
                        "relation": "editor",
                        "principals": ["user:source-user"],
                    }
                ]
            },
        }

        assert monitors.filter(resource) is True

    def test_restriction_policy_principals_filtered_when_flag_enabled(self):
        monitors = self._make_monitors(skip_restricted=True)
        resource = {
            "id": 269290576,
            "restriction_policy": {
                "bindings": [
                    {
                        "relation": "editor",
                        "principals": ["user:source-user"],
                    }
                ]
            },
        }

        assert monitors.filter(resource) is False
        monitors.config.logger.info.assert_called_once()

    @pytest.mark.parametrize(
        "resource",
        [
            {"id": 1},
            {"id": 2, "restricted_roles": []},
            {"id": 3, "restricted_roles": None},
            {"id": 4, "restriction_policy": None},
            {"id": 5, "restriction_policy": {}},
            {"id": 6, "restriction_policy": {"bindings": []}},
            {"id": 7, "restriction_policy": {"bindings": [{"relation": "editor", "principals": []}]}},
        ],
    )
    def test_empty_or_missing_access_restrictions_are_not_filtered(self, resource):
        monitors = self._make_monitors(skip_restricted=True)

        assert monitors.filter(resource) is True

    def test_existing_filters_still_apply_before_restricted_role_skip(self):
        filters = process_filters(["Type=monitors;Name=id;Value=123;Operator=ExactMatch"])
        monitors = self._make_monitors(skip_restricted=True, filters=filters)
        resource = {"id": 456, "restricted_roles": ["role-src"]}

        assert monitors.filter(resource) is False
        monitors.config.logger.info.assert_not_called()


class TestMonitorsSchemaMigrations:
    """Schema migrations that adapt us1-accepted payloads to us3-required shapes."""

    def _make_monitors(self):
        mock_config = MagicMock()
        mock_config.state = MagicMock()
        return Monitors(mock_config)

    def test_custom_schedule_injects_on_missing_data(self):
        """custom_schedule present, on_missing_data absent -> on_missing_data injected as 'default'."""
        monitors = self._make_monitors()
        resource = {
            "id": 140860375,
            "type": "query alert",
            "options": {
                "scheduling_options": {
                    "custom_schedule": {
                        "recurrences": [
                            {
                                "rrule": "FREQ=WEEKLY;INTERVAL=1",
                                "timezone": "Europe/London",
                                "start": "2024-03-06T12:45:00",
                            }
                        ]
                    }
                }
            },
        }
        asyncio.run(monitors.pre_resource_action_hook("140860375", resource))
        assert resource["options"]["on_missing_data"] == "default"

    def test_custom_schedule_preserves_existing_on_missing_data(self):
        """Explicit on_missing_data on source is not overwritten by the injection."""
        monitors = self._make_monitors()
        resource = {
            "id": 140860375,
            "type": "query alert",
            "options": {
                "scheduling_options": {"custom_schedule": {"recurrences": []}},
                "on_missing_data": "show_no_data",
            },
        }
        asyncio.run(monitors.pre_resource_action_hook("140860375", resource))
        assert resource["options"]["on_missing_data"] == "show_no_data"

    def test_custom_schedule_null_on_missing_data_treated_as_absent(self):
        """options.on_missing_data=None should be treated as absent and injected with 'default'."""
        monitors = self._make_monitors()
        resource = {
            "id": 140860376,
            "type": "query alert",
            "options": {
                "scheduling_options": {"custom_schedule": {"recurrences": []}},
                "on_missing_data": None,
            },
        }
        asyncio.run(monitors.pre_resource_action_hook("140860376", resource))
        assert resource["options"]["on_missing_data"] == "default"

    def test_warning_recovery_dropped_when_warning_is_null(self):
        """warning=None is treated as absent; orphan warning_recovery is dropped."""
        monitors = self._make_monitors()
        resource = {
            "id": 64697029,
            "type": "query alert",
            "options": {"thresholds": {"warning": None, "warning_recovery": 80}},
        }
        asyncio.run(monitors.pre_resource_action_hook("64697029", resource))
        assert "warning_recovery" not in resource["options"]["thresholds"]

    def test_warning_recovery_preserved_when_warning_is_zero(self):
        """warning=0 is a valid threshold; warning_recovery must be preserved (even if 0/negative)."""
        monitors = self._make_monitors()
        resource = {
            "id": 64697030,
            "type": "query alert",
            "options": {"thresholds": {"warning": 0, "warning_recovery": -1}},
        }
        asyncio.run(monitors.pre_resource_action_hook("64697030", resource))
        assert resource["options"]["thresholds"]["warning_recovery"] == -1
        assert resource["options"]["thresholds"]["warning"] == 0

    def test_no_custom_schedule_no_on_missing_data_injection(self):
        """Monitors without custom_schedule should not have on_missing_data added."""
        monitors = self._make_monitors()
        resource = {
            "id": 1,
            "type": "query alert",
            "options": {"thresholds": {"critical": 90}},
        }
        asyncio.run(monitors.pre_resource_action_hook("1", resource))
        assert "on_missing_data" not in resource["options"]

    def test_custom_schedule_empty_dict_does_not_trigger_injection(self):
        """scheduling_options.custom_schedule falsy (missing or empty) -> no injection."""
        monitors = self._make_monitors()
        resource = {
            "id": 2,
            "type": "query alert",
            "options": {"scheduling_options": {"custom_schedule": None}},
        }
        asyncio.run(monitors.pre_resource_action_hook("2", resource))
        assert "on_missing_data" not in resource["options"]

    def test_warning_recovery_dropped_when_warning_absent(self):
        """warning_recovery is stripped when there is no warning threshold to recover from."""
        monitors = self._make_monitors()
        resource = {
            "id": 64697028,
            "type": "query alert",
            "options": {"thresholds": {"critical": 90, "warning_recovery": 80}},
        }
        asyncio.run(monitors.pre_resource_action_hook("64697028", resource))
        assert "warning_recovery" not in resource["options"]["thresholds"]
        # unrelated fields untouched
        assert resource["options"]["thresholds"]["critical"] == 90

    def test_warning_recovery_preserved_when_warning_set(self):
        """warning_recovery is kept when warning threshold is set — that's the valid shape."""
        monitors = self._make_monitors()
        resource = {
            "id": 3,
            "type": "query alert",
            "options": {"thresholds": {"critical": 90, "warning": 70, "warning_recovery": 65}},
        }
        asyncio.run(monitors.pre_resource_action_hook("3", resource))
        assert resource["options"]["thresholds"]["warning_recovery"] == 65
        assert resource["options"]["thresholds"]["warning"] == 70

    def test_schema_migrations_tolerate_missing_options(self):
        """Monitors without an options dict should pass through unchanged."""
        monitors = self._make_monitors()
        resource = {"id": 4, "type": "query alert"}
        asyncio.run(monitors.pre_resource_action_hook("4", resource))
        assert "options" not in resource

    def test_schema_migrations_tolerate_null_options(self):
        """options=None must not crash — matches existing null-safety in the hook."""
        monitors = self._make_monitors()
        resource = {"id": 5, "type": "query alert", "options": None}
        asyncio.run(monitors.pre_resource_action_hook("5", resource))
        assert resource["options"] is None

    def test_schema_migrations_tolerate_null_scheduling_options(self):
        """options.scheduling_options=None must not crash the custom_schedule check."""
        monitors = self._make_monitors()
        resource = {"id": 6, "type": "query alert", "options": {"scheduling_options": None}}
        asyncio.run(monitors.pre_resource_action_hook("6", resource))
        assert "on_missing_data" not in resource["options"]

    def test_schema_migrations_tolerate_null_thresholds(self):
        """options.thresholds=None must not crash the warning_recovery drop."""
        monitors = self._make_monitors()
        resource = {"id": 7, "type": "query alert", "options": {"thresholds": None}}
        asyncio.run(monitors.pre_resource_action_hook("7", resource))
        assert resource["options"]["thresholds"] is None

    def test_notify_by_star_dropped_on_ungrouped_query(self):
        """notify_by=['*'] on a query with no `by {...}` clause is a no-op sentinel
        that some destinations reject. Drop it."""
        monitors = self._make_monitors()
        resource = {
            "id": 130926015,
            "type": "event-v2 alert",
            "query": 'events("tags:svc").rollup("count").last("15m") > 0',
            "options": {"notify_by": ["*"]},
        }
        asyncio.run(monitors.pre_resource_action_hook("130926015", resource))
        assert "notify_by" not in resource["options"]

    def test_notify_by_star_preserved_on_grouped_query(self):
        """notify_by=['*'] keeps notifications combined across query groups;
        it must be preserved."""
        monitors = self._make_monitors()
        resource = {
            "id": 8,
            "type": "query alert",
            "query": "avg(last_5m):avg:system.cpu.user{env:prod} by {host} > 90",
            "options": {"notify_by": ["*"]},
        }
        asyncio.run(monitors.pre_resource_action_hook("8", resource))
        assert resource["options"]["notify_by"] == ["*"]

    def test_notify_by_named_group_preserved_when_query_ungrouped(self):
        """notify_by=['host'] on an ungrouped query is a real misconfiguration —
        do NOT silently drop. The destination 400 should surface it."""
        monitors = self._make_monitors()
        resource = {
            "id": 9,
            "type": "query alert",
            "query": "avg(last_5m):avg:system.cpu.user{env:prod} > 90",
            "options": {"notify_by": ["host"]},
        }
        asyncio.run(monitors.pre_resource_action_hook("9", resource))
        assert resource["options"]["notify_by"] == ["host"]

    def test_notify_by_multi_entry_star_preserved(self):
        """['*', 'host'] is not the pure `["*"]` sentinel — do NOT drop."""
        monitors = self._make_monitors()
        resource = {
            "id": 10,
            "type": "query alert",
            "query": "avg(last_5m):avg:system.cpu.user{env:prod} > 90",
            "options": {"notify_by": ["*", "host"]},
        }
        asyncio.run(monitors.pre_resource_action_hook("10", resource))
        assert resource["options"]["notify_by"] == ["*", "host"]

    def test_notify_by_empty_or_absent_untouched(self):
        """No notify_by → no-op. Empty list → not our concern (destination's own
        validator rejects empty separately at line 38 of the validator)."""
        monitors = self._make_monitors()
        # absent
        r1 = {"id": 11, "type": "query alert", "query": "avg(last_5m):avg:x{}", "options": {}}
        asyncio.run(monitors.pre_resource_action_hook("11", r1))
        assert "notify_by" not in r1["options"]
        # empty list — preserve; not our fix class
        r2 = {"id": 12, "type": "query alert", "query": "avg(last_5m):avg:x{}", "options": {"notify_by": []}}
        asyncio.run(monitors.pre_resource_action_hook("12", r2))
        assert r2["options"]["notify_by"] == []

    def test_notify_by_star_tolerates_missing_query(self):
        """A resource without a `query` field should not crash the notify_by check.
        The drop is skipped conservatively; destination will decide."""
        monitors = self._make_monitors()
        resource = {"id": 13, "type": "query alert", "options": {"notify_by": ["*"]}}
        asyncio.run(monitors.pre_resource_action_hook("13", resource))
        # query absent, drop was skipped, notify_by preserved
        assert resource["options"]["notify_by"] == ["*"]

    def test_notify_by_star_preserved_on_log_alert_grouped_query(self):
        """Log alert grouping uses `.by('host')` parenthesized syntax, not
        `by {host}`. A grouped log alert with notify_by=['*'] must
        keep its simple-alert notification behavior."""
        monitors = self._make_monitors()
        resource = {
            "id": 14,
            "type": "log alert",
            "query": 'logs("service:foo").index("*").rollup("count").by("host").last("5m") > 0',
            "options": {"notify_by": ["*"]},
        }
        asyncio.run(monitors.pre_resource_action_hook("14", resource))
        assert resource["options"]["notify_by"] == ["*"]

    def test_notify_by_star_preserved_on_event_v2_grouped_query(self):
        """Event-v2 alert grouping uses `.by('host')`. Same preservation rule
        as log alerts."""
        monitors = self._make_monitors()
        resource = {
            "id": 15,
            "type": "event-v2 alert",
            "query": 'events("tags:svc").rollup("count").by("host").last("15m") > 0',
            "options": {"notify_by": ["*"]},
        }
        asyncio.run(monitors.pre_resource_action_hook("15", resource))
        assert resource["options"]["notify_by"] == ["*"]

    def test_notify_by_star_preserved_on_process_alert_grouped_query(self):
        """Process alert grouping uses `.by('host')`. Same preservation rule."""
        monitors = self._make_monitors()
        resource = {
            "id": 16,
            "type": "process alert",
            "query": "processes('foo').over('env:prod').by('host').rollup('count').last('5m') < 1",
            "options": {"notify_by": ["*"]},
        }
        asyncio.run(monitors.pre_resource_action_hook("16", resource))
        assert resource["options"]["notify_by"] == ["*"]

    def test_notify_by_star_dropped_on_log_alert_ungrouped(self):
        """The actual failure class: log alert with no `.by(...)` and
        notify_by=['*']. This is the sentinel to drop."""
        monitors = self._make_monitors()
        resource = {
            "id": 17,
            "type": "log alert",
            "query": 'logs("service:foo").index("*").rollup("count").last("5m") >= 1',
            "options": {"notify_by": ["*"]},
        }
        asyncio.run(monitors.pre_resource_action_hook("17", resource))
        assert "notify_by" not in resource["options"]

    def test_notify_by_star_dropped_on_event_v2_ungrouped(self):
        """Same as above for event-v2 alerts — the other real failing type."""
        monitors = self._make_monitors()
        resource = {
            "id": 18,
            "type": "event-v2 alert",
            "query": 'events("tags:foo").rollup("count").last("15m") > 0',
            "options": {"notify_by": ["*"]},
        }
        asyncio.run(monitors.pre_resource_action_hook("18", resource))
        assert "notify_by" not in resource["options"]

    def test_notify_by_star_preserved_when_variables_have_group_by(self):
        """Formula/function monitors carry grouping in options.variables[*].group_by,
        NOT in the query string. Preserve notify_by=['*'] in that case — dropping
        would change the monitor's simple-alert notification behavior."""
        monitors = self._make_monitors()
        resource = {
            "id": 19,
            "type": "event-v2 alert",
            "query": 'formula("q1 > 0")',
            "options": {
                "notify_by": ["*"],
                "variables": [
                    {"name": "q1", "data_source": "events", "search": {"query": "svc:x"}, "group_by": "host"}
                ],
            },
        }
        asyncio.run(monitors.pre_resource_action_hook("19", resource))
        assert resource["options"]["notify_by"] == ["*"]

    @pytest.mark.parametrize(
        "metric",
        ["datadog.usage.apm.ingested_spans", "datadog.usage_v2.apm_ingested_spans"],
    )
    @pytest.mark.parametrize("notify_by", [["*"], ["service"]])
    def test_usage_monitor_preserves_notification_settings_for_grouped_variable_query(self, metric, notify_by):
        """Grouping in a usage query variable must not change simple or multi-alert notifications."""
        monitors = self._make_monitors()
        resource = {
            "id": 12345,
            "name": "Usage monitor",
            "type": "datadog-usage alert",
            "query": 'formula("query1").last("30d").change("relative") > 200',
            "options": {
                "thresholds": {"critical": 200},
                "notify_by": notify_by,
                "variables": [
                    {
                        "data_source": "datadog_usage",
                        "query": f"sum:{metric}{{*}} by {{service}}",
                        "name": "query1",
                        "aggregator": "sum",
                    }
                ],
            },
        }
        original = deepcopy(resource)

        asyncio.run(monitors.pre_resource_action_hook("12345", resource))

        assert resource == original

    @pytest.mark.parametrize(
        "grouped_query",
        ["sum:example.usage{*} BY {service}", 'events("*").rollup("count").by("service").last("5m")'],
    )
    def test_notify_by_star_preserved_when_later_variable_query_has_grouping(self, grouped_query):
        monitors = self._make_monitors()
        resource = {
            "type": "datadog-usage alert",
            "query": 'formula("query1 + query2").last("30d") > 200',
            "options": {
                "notify_by": ["*"],
                "variables": [
                    {"name": "query1", "query": "sum:example.usage{*}"},
                    {"name": "query2", "query": grouped_query},
                ],
            },
        }
        original = deepcopy(resource)

        asyncio.run(monitors.pre_resource_action_hook("12345", resource))

        assert resource == original

    @pytest.mark.parametrize(
        "variable_query",
        [
            None,
            {},
            [],
            42,
            "sum:example.usage{*}",
            "sum:example.standby{env:prod}",
            "sum:example.by{env:prod}",
            "sum:by{env:prod}",
        ],
    )
    def test_notify_by_star_dropped_when_variable_queries_have_no_grouping(self, variable_query):
        """Ungrouped or malformed variable queries must not bypass the existing cleanup."""
        monitors = self._make_monitors()
        resource = {
            "type": "datadog-usage alert",
            "query": 'formula("query1").last("30d") > 200',
            "options": {
                "notify_by": ["*"],
                "variables": [None, "not-a-variable", {"name": "query1", "query": variable_query}],
            },
        }

        asyncio.run(monitors.pre_resource_action_hook("12345", resource))

        assert "notify_by" not in resource["options"]

    def test_notify_by_star_dropped_when_variables_have_no_group_by(self):
        """Formula/function monitor with variables but no group_by on any
        variable → still ungrouped, drop applies."""
        monitors = self._make_monitors()
        resource = {
            "id": 20,
            "type": "event-v2 alert",
            "query": 'formula("q1 > 0")',
            "options": {
                "notify_by": ["*"],
                "variables": [{"name": "q1", "data_source": "events", "search": {"query": "svc:x"}}],
            },
        }
        asyncio.run(monitors.pre_resource_action_hook("20", resource))
        assert "notify_by" not in resource["options"]

    def test_notify_by_star_preserved_on_uppercase_by_group(self):
        """Case-insensitive: `BY {host}` (copy-pasted with capitalization)
        must still be recognized as a grouping clause."""
        monitors = self._make_monitors()
        resource = {
            "id": 21,
            "type": "query alert",
            "query": "avg(last_5m):avg:system.cpu.user{env:prod} BY {host} > 90",
            "options": {"notify_by": ["*"]},
        }
        asyncio.run(monitors.pre_resource_action_hook("21", resource))
        assert resource["options"]["notify_by"] == ["*"]


class TestMonitorsRestrictionPolicyPrincipals:
    """Test suite for restriction_policy principal remapping in monitors."""

    def _make_monitors(self, destination_state=None):
        from collections import defaultdict

        mock_config = MagicMock()
        mock_config.state = MagicMock()
        state = defaultdict(dict)
        if destination_state:
            state.update(destination_state)
        mock_config.state.destination = state
        monitors = Monitors(mock_config)
        return monitors

    # --- connect_id tests ---

    def test_connect_id_remaps_user_principal(self):
        """user: principal is remapped when user exists in destination state."""
        state = {
            "users": {"src-user-id": {"id": "dst-user-id"}},
            "roles": {},
            "teams": {},
        }
        monitors = self._make_monitors(state)
        binding = {"principals": ["user:src-user-id", "role:src-role-id"], "relation": "editor"}
        result = monitors.connect_id("principals", binding, "users")
        assert binding["principals"][0] == "user:dst-user-id"
        assert binding["principals"][1] == "role:src-role-id"
        assert result == []

    def test_connect_id_remaps_role_principal(self):
        """role: principal is remapped when role exists in destination state."""
        state = {
            "users": {},
            "roles": {"src-role-id": {"id": "dst-role-id"}},
            "teams": {},
        }
        monitors = self._make_monitors(state)
        binding = {"principals": ["role:src-role-id"], "relation": "viewer"}
        result = monitors.connect_id("principals", binding, "roles")
        assert binding["principals"][0] == "role:dst-role-id"
        assert result == []

    def test_connect_id_remaps_team_principal(self):
        """team: principal is remapped when team exists in destination state."""
        state = {
            "users": {},
            "roles": {},
            "teams": {"src-team-id": {"id": "dst-team-id"}},
        }
        monitors = self._make_monitors(state)
        binding = {"principals": ["team:src-team-id"], "relation": "editor"}
        result = monitors.connect_id("principals", binding, "teams")
        assert binding["principals"][0] == "team:dst-team-id"
        assert result == []

    def test_connect_id_missing_user_returns_failed(self):
        """user: principal not in destination state is added to failed_connections."""
        state = {"users": {}, "roles": {}, "teams": {}}
        monitors = self._make_monitors(state)
        binding = {"principals": ["user:missing-user-id"], "relation": "editor"}
        result = monitors.connect_id("principals", binding, "users")
        assert binding["principals"][0] == "user:missing-user-id"
        assert result == ["missing-user-id"]

    def test_connect_id_skips_non_matching_type(self):
        """user: principal is not modified when resource_to_connect is roles."""
        state = {"users": {}, "roles": {}, "teams": {}}
        monitors = self._make_monitors(state)
        binding = {"principals": ["user:some-user-id"], "relation": "editor"}
        result = monitors.connect_id("principals", binding, "roles")
        assert binding["principals"][0] == "user:some-user-id"
        assert result == []

    def test_connect_id_org_principal_passes_through_silently(self):
        """org: principal is not modified and not added to failed_connections."""
        state = {"users": {}, "roles": {}, "teams": {}}
        monitors = self._make_monitors(state)
        binding = {"principals": ["org:some-org-id"], "relation": "editor"}
        result = monitors.connect_id("principals", binding, "users")
        assert binding["principals"][0] == "org:some-org-id"
        assert result == []

    # --- pre_resource_action_hook tests ---

    def test_pre_resource_action_hook_replaces_org_principal(self):
        """org: principal in restriction_policy bindings is replaced when org_principal is set."""
        monitors = self._make_monitors()
        monitors.org_principal = "org:dest-pub-id"
        resource = {
            "type": "metric alert",
            "restriction_policy": {
                "bindings": [{"principals": ["org:src-pub-id", "user:some-user"], "relation": "editor"}]
            },
        }
        asyncio.run(monitors.pre_resource_action_hook("12345", resource))
        assert resource["restriction_policy"]["bindings"][0]["principals"][0] == "org:dest-pub-id"
        assert resource["restriction_policy"]["bindings"][0]["principals"][1] == "user:some-user"

    def test_pre_resource_action_hook_skips_org_when_no_org_principal(self):
        """org: principal is left unchanged when org_principal is None."""
        monitors = self._make_monitors()
        assert monitors.org_principal is None
        resource = {
            "type": "metric alert",
            "restriction_policy": {"bindings": [{"principals": ["org:src-pub-id"], "relation": "editor"}]},
        }
        asyncio.run(monitors.pre_resource_action_hook("12345", resource))
        assert resource["restriction_policy"]["bindings"][0]["principals"][0] == "org:src-pub-id"

    # --- pre_apply_hook tests ---

    def _seed_source_with_policy(self, monitors):
        """Populate source state with one monitor that carries a restriction_policy."""
        monitors.config.state.source = {
            "monitors": {"1": {"id": 1, "restriction_policy": {"bindings": [{"principals": ["org:src"]}]}}}
        }

    def _seed_source_without_policy(self, monitors):
        """Populate source state with one monitor lacking a restriction_policy."""
        monitors.config.state.source = {"monitors": {"1": {"id": 1}}}

    def test_pre_apply_hook_sets_org_principal_on_success(self):
        """Source carries a restriction_policy → GET fires → org_principal set."""
        from unittest.mock import AsyncMock

        monitors = self._make_monitors()
        self._seed_source_with_policy(monitors)
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            return_value={"data": {"relationships": {"org": {"data": {"id": "00000000-0000-beef-0000-000000000000"}}}}}
        )
        monitors.config.destination_client = mock_client
        asyncio.run(monitors.pre_apply_hook())
        assert monitors.org_principal == "org:00000000-0000-beef-0000-000000000000"
        mock_client.get.assert_awaited_once()

    def test_pre_apply_hook_leaves_org_principal_none_on_failure(self):
        """Source carries a policy but GET fails → org_principal stays None and error re-raised."""
        from unittest.mock import AsyncMock

        monitors = self._make_monitors()
        self._seed_source_with_policy(monitors)
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(side_effect=Exception("403 Forbidden"))
        monitors.config.destination_client = mock_client
        with pytest.raises(Exception, match="403 Forbidden"):
            asyncio.run(monitors.pre_apply_hook())
        assert monitors.org_principal is None

    def test_pre_apply_hook_skips_current_user_when_no_policy(self):
        """No source monitor carries a restriction_policy → GET is not called; org_principal stays None."""
        from unittest.mock import AsyncMock

        monitors = self._make_monitors()
        self._seed_source_without_policy(monitors)
        mock_client = AsyncMock()
        mock_client.get = AsyncMock()  # would raise AssertionError if awaited unexpectedly
        monitors.config.destination_client = mock_client
        asyncio.run(monitors.pre_apply_hook())
        assert monitors.org_principal is None
        mock_client.get.assert_not_awaited()

    def test_pre_apply_hook_skips_current_user_when_source_empty(self):
        """Empty source state → GET is not called; org_principal stays None."""
        from unittest.mock import AsyncMock

        monitors = self._make_monitors()
        monitors.config.state.source = {"monitors": {}}
        mock_client = AsyncMock()
        mock_client.get = AsyncMock()
        monitors.config.destination_client = mock_client
        asyncio.run(monitors.pre_apply_hook())
        assert monitors.org_principal is None
        mock_client.get.assert_not_awaited()


class TestMonitorsConnectResourcesDrop:
    """connect_resources drop/keep/hard-fail for monitors' access-control shapes:
    the flat `restricted_roles` list and `restriction_policy.bindings.principals` composites.
    'stale' == absent from destination AND source; 'valid' == present in destination.
    """

    def _make_monitors(self, drop=False, skip_failed=False):
        config = MagicMock()
        config.state = MagicMock()
        config.state.source = defaultdict(dict)
        config.state.destination = defaultdict(dict)
        config.state.ensure_resource_loaded = MagicMock()
        config.drop_unresolvable_principals = drop
        config.skip_failed_resource_connections = skip_failed
        config.counter = Counter()
        config.logger = MagicMock()
        return Monitors(config)

    def _seed_valid_role(self, m, src="role-good", dst="role-good-dst"):
        m.config.state.destination["roles"][src] = {"id": dst}

    def test_restriction_policy_flag_off_stale_hard_fails(self):
        m = self._make_monitors(drop=False)
        resource = {
            "id": 1,
            "query": "avg(last_5m):sum:x{*} > 1",
            "restriction_policy": {"bindings": [{"principals": ["role:role-gone"], "relation": "editor"}]},
        }
        with pytest.raises(ResourceConnectionError):
            m.connect_resources("1", resource)

    def test_restriction_policy_flag_on_drops_stale(self):
        m = self._make_monitors(drop=True)
        self._seed_valid_role(m)
        resource = {
            "id": 1,
            "query": "avg(last_5m):sum:x{*} > 1",
            "restriction_policy": {
                "bindings": [{"principals": ["role:role-good", "role:role-gone"], "relation": "editor"}]
            },
        }
        m.connect_resources("1", resource)  # no raise
        assert resource["restriction_policy"]["bindings"][0]["principals"] == ["role:role-good-dst"]
        assert m.config.counter.stale_principals_dropped_by_type["monitors"] == ["1"]

    def test_restriction_policy_empty_binding_raises_risk(self):
        m = self._make_monitors(drop=True)
        resource = {
            "id": 1,
            "restriction_policy": {"bindings": [{"principals": ["role:role-gone"], "relation": "editor"}]},
        }
        with pytest.raises(ResourceConnectionError) as exc_info:
            m.connect_resources("1", resource)
        assert exc_info.value.empty_binding_risk is True

    def test_restricted_roles_flat_flag_on_drops_stale(self):
        m = self._make_monitors(drop=True)
        self._seed_valid_role(m, src="role-good", dst="role-good-dst")
        resource = {"id": 1, "restricted_roles": ["role-good", "role-gone"]}
        m.connect_resources("1", resource)  # no raise
        assert resource["restricted_roles"] == ["role-good-dst"]

    def test_restricted_roles_flat_all_stale_empty_risk(self):
        m = self._make_monitors(drop=True)
        resource = {"id": 1, "restricted_roles": ["role-gone"]}
        with pytest.raises(ResourceConnectionError) as exc_info:
            m.connect_resources("1", resource)
        assert exc_info.value.empty_binding_risk is True
        assert resource["restricted_roles"] == []

    def test_restricted_roles_flat_empty_risk_is_returned_when_connection_failure_is_suppressed(self):
        m = self._make_monitors(drop=True, skip_failed=True)
        resource = {"id": 1, "restricted_roles": ["role-gone"]}

        assert m.connect_resources("1", resource).empty_binding_escalation is True
        assert resource["restricted_roles"] == []

    def test_restricted_roles_flat_middle_drop_keeps_neighbors(self):
        m = self._make_monitors(drop=True)
        self._seed_valid_role(m, src="ra", dst="ra-dst")
        self._seed_valid_role(m, src="rc", dst="rc-dst")
        resource = {"id": 1, "restricted_roles": ["ra", "role-gone", "rc"]}
        m.connect_resources("1", resource)  # no raise
        assert resource["restricted_roles"] == ["ra-dst", "rc-dst"]

    def test_flag_off_restricted_roles_unchanged_behavior(self):
        m = self._make_monitors(drop=False)
        resource = {"id": 1, "restricted_roles": ["role-gone"]}
        with pytest.raises(ResourceConnectionError):
            m.connect_resources("1", resource)
        # Flag off => not dropped
        assert resource["restricted_roles"] == ["role-gone"]

    def test_extract_source_ids_principals_unaffected(self):
        m = self._make_monitors(drop=True)
        binding = {"principals": ["role:role-gone"], "relation": "editor"}
        assert m.extract_source_ids("principals", binding, "roles") == ["role-gone"]


class TestMonitorsRumApplicationRemap:
    SRC = "11111111-1111-4111-8111-111111111111"
    SRC2 = "22222222-2222-4222-8222-222222222222"
    DST = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    DST2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

    def _make_monitors(self, skip_failed=False):
        config = MagicMock()
        config.state.source = defaultdict(dict)
        config.state.destination = defaultdict(dict)
        config.state.destination["rum_applications"] = {
            self.SRC: {"id": self.DST},
            self.SRC2: {"id": self.DST2},
        }
        config.skip_failed_resource_connections = skip_failed
        config.drop_unresolvable_principals = False
        return Monitors(config)

    @pytest.mark.parametrize("monitor_type", ["rum alert", "error-tracking alert"])
    @pytest.mark.parametrize("value", ["{a}", '"{a}"', "({a} OR {b})"])
    def test_remap_application_id_clauses(self, monitor_type, value):
        monitors = self._make_monitors()
        query = f"@application.id:{value.format(a=self.SRC, b=self.SRC2)}"
        resource = {"type": monitor_type, "query": query}

        assert monitors.connect_id("query", resource, "rum_applications") == []
        assert resource["query"] == query.replace(self.SRC, self.DST).replace(self.SRC2, self.DST2)

    def test_error_tracking_query(self):
        monitors = self._make_monitors()
        query = f'error-tracking("@application.id:{self.SRC}").source("all").rollup("count").last("5m") > 0'
        resource = {"type": "error-tracking alert", "query": query}

        monitors.connect_resources("1", resource)

        assert resource["query"] == query.replace(self.SRC, self.DST)

    @pytest.mark.parametrize("monitor_type", ["rum alert", "error-tracking alert"])
    def test_formula_variables_remapped(self, monitor_type):
        monitors = self._make_monitors()
        resource = {
            "type": monitor_type,
            "query": 'formula("query1 + query2").last("5m") > 0',
            "options": {
                "variables": [
                    {"name": "query1", "search": {"query": f"@application.id:{self.SRC}"}},
                    {"name": "query2", "search": {"query": f"@application.id:{self.SRC2}"}},
                ]
            },
        }

        monitors.connect_resources("1", resource)

        assert [v["search"]["query"] for v in resource["options"]["variables"]] == [
            f"@application.id:{self.DST}",
            f"@application.id:{self.DST2}",
        ]
        assert monitors.resource_config.resource_connections["rum_applications"] == [
            "query",
            "options.variables.search.query",
        ]

    @pytest.mark.parametrize("skip_failed", [False, True])
    @pytest.mark.parametrize("nested", [False, True])
    def test_unmapped_uuid_failure(self, skip_failed, nested):
        monitors = self._make_monitors(skip_failed=skip_failed)
        monitors.config.state.destination["rum_applications"].clear()
        search = {"query": f"@application.id:{self.SRC}"}
        resource = {"type": "rum alert", **search}
        if nested:
            resource["query"] = 'formula("query1").last("5m") > 0'
            resource["options"] = {"variables": [{"search": search}]}
        original = deepcopy(resource)

        if skip_failed:
            monitors.connect_resources("1", resource)
        else:
            with pytest.raises(ResourceConnectionError, match=f"rum_applications.*{self.SRC}"):
                monitors.connect_resources("1", resource)
        assert resource == original

    @pytest.mark.parametrize("monitor_type", ["log alert", "query alert"])
    def test_other_types_untouched(self, monitor_type):
        monitors = self._make_monitors()
        monitors.config.state.destination["rum_applications"].clear()
        resource = {
            "type": monitor_type,
            "query": f"@application.id:{self.SRC}",
            "options": {"variables": [{"search": {"query": f"@application.id:{self.SRC2}"}}]},
        }
        original = deepcopy(resource)

        monitors.connect_resources("1", resource)

        assert resource == original
        assert monitors.extract_source_ids("query", resource, "rum_applications") == []

    def test_composite_unaffected_by_rum_application_state(self):
        monitors = self._make_monitors()
        monitors.config.state.destination["monitors"] = {"123": {"id": "456"}}
        monitors.config.state.destination["rum_applications"]["456"] = {"id": "999"}
        resource = {"type": "composite", "query": "123"}

        monitors.connect_resources("1", resource)

        assert resource["query"] == "456"
        assert monitors.extract_source_ids("query", resource, "rum_applications") == []

    @pytest.mark.parametrize(
        "value", ["*", "not-a-uuid", '"*"', "(* OR not-a-uuid)", f"{SRC}*", f"*{SRC}", f"{SRC}?", f"prefix-{SRC}"]
    )
    def test_non_uuid_values_untouched(self, value):
        monitors = self._make_monitors()
        resource = {"type": "rum alert", "query": f"@application.id:{value}"}
        original = deepcopy(resource)

        assert monitors.connect_id("query", resource, "rum_applications") == []
        monitors.connect_resources("1", resource)

        assert resource == original
        assert monitors.extract_source_ids("query", resource, "rum_applications") == []

    def test_mapped_and_missing_ids_in_multiple_clauses(self):
        monitors = self._make_monitors()
        del monitors.config.state.destination["rum_applications"][self.SRC2]
        query = f'@application.id:({self.SRC} OR {self.SRC2}) @application.id:"{self.SRC}"'
        resource = {"type": "rum alert", "query": query}

        assert monitors.connect_id("query", resource, "rum_applications") == [self.SRC2]
        assert resource["query"] == query.replace(self.SRC, self.DST)

    def test_only_application_id_clauses_remapped(self):
        monitors = self._make_monitors()
        query = f'rum("@session.id:{self.SRC} @application.id:{self.SRC2}") > 0'
        resource = {"type": "rum alert", "query": query}

        monitors.connect_resources("1", resource)

        assert resource["query"] == query.replace(self.SRC2, self.DST2)
        assert monitors.extract_source_ids("query", {"type": "rum alert", "query": query}, "rum_applications") == [
            self.SRC2
        ]

    @pytest.mark.parametrize("monitor_type", ["rum alert", "error-tracking alert"])
    def test_extract_source_ids_including_variables(self, monitor_type):
        from datadog_sync.utils.resource_utils import find_attr

        monitors = self._make_monitors()
        resource = {
            "type": monitor_type,
            "query": f"@application.id:({self.SRC} OR {self.SRC2})",
            "options": {"variables": [{"search": {"query": f'@application.id:"{self.SRC}"'}}]},
        }
        original = deepcopy(resource)
        ids = []
        for path in monitors.resource_config.resource_connections.get("rum_applications", []):
            ids.extend(find_attr(path, "rum_applications", resource, monitors.extract_source_ids) or [])

        assert ids == [self.SRC, self.SRC2, self.SRC]
        assert resource == original
