# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

"""Tests for PR 2: type-scoped loading via --minimize-reads flag (type-scoped strategy)."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from datadog_sync.cli import cli
from datadog_sync.constants import Origin
from datadog_sync.utils.storage._base_storage import StorageData
from datadog_sync.utils.storage.local_file import LocalFile
from datadog_sync.utils.storage.storage_types import StorageType


@pytest.fixture
def runner():
    return CliRunner(mix_stderr=True)


class TestStateTypeScopedLoading:
    def test_state_loads_only_requested_types_when_type_scoped(self, tmp_path):
        """State with resource_types only loads those types from storage."""
        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()

        # Write two resource types to storage
        backend = LocalFile(source_resources_path=src_path, destination_resources_path=dst_path, resource_per_file=True)
        data = StorageData()
        data.source["roles"]["role-1"] = {"id": "role-1", "name": "Admin"}
        data.source["dashboards"]["dash-1"] = {"id": "dash-1", "title": "My Dash"}
        backend.put(Origin.SOURCE, data)

        # Load only roles
        result = backend.get(Origin.SOURCE, resource_types=["roles"])
        assert "role-1" in result.source["roles"]
        assert "dash-1" not in result.source["dashboards"], "dashboards should not be loaded"

    def test_state_loads_all_when_no_resource_types(self, tmp_path):
        """Regression: no resource_types loads all (existing behavior unchanged)."""
        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()

        backend = LocalFile(source_resources_path=src_path, destination_resources_path=dst_path, resource_per_file=True)
        data = StorageData()
        data.source["roles"]["role-1"] = {"id": "role-1"}
        data.source["dashboards"]["dash-1"] = {"id": "dash-1"}
        backend.put(Origin.SOURCE, data)

        result = backend.get(Origin.SOURCE, resource_types=None)
        assert "role-1" in result.source["roles"]
        assert "dash-1" in result.source["dashboards"]

    def test_state_minimize_reads_flag(self, tmp_path):
        """State._minimize_reads is True when resource_types is set."""
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()

        state = State(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_types=["roles"],
        )
        assert state._minimize_reads is True

    def test_state_no_minimize_reads_by_default(self, tmp_path):
        """Regression: State._minimize_reads is False when resource_types is None."""
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()

        state = State(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
        )
        assert state._minimize_reads is False


class TestMinimizeReadsCLIValidation:
    def test_minimize_reads_requires_resource_per_file(self, runner):
        """--minimize-reads without --resource-per-file must fail with error."""
        result = runner.invoke(
            cli,
            [
                "sync",
                "--minimize-reads",
                "--resources=roles",
                "--source-api-key=x",
                "--destination-api-key=y",
            ],
        )
        assert result.exit_code != 0
        assert "resource-per-file" in (result.output + str(result.exception)).lower()

    def test_minimize_reads_requires_resources_flag(self, runner):
        """--minimize-reads without --resources must fail with error."""
        result = runner.invoke(
            cli,
            [
                "sync",
                "--minimize-reads",
                "--resource-per-file",
                "--source-api-key=x",
                "--destination-api-key=y",
            ],
        )
        assert result.exit_code != 0
        assert "resources" in (result.output + str(result.exception)).lower()

    def test_minimize_reads_not_available_on_diffs_command(self, runner):
        """--minimize-reads must not be accepted by the diffs command."""
        result = runner.invoke(
            cli,
            ["diffs", "--minimize-reads", "--source-api-key=x", "--destination-api-key=y"],
        )
        assert result.exit_code != 0
        assert "no such option" in result.output.lower()

    def test_minimize_reads_not_available_on_import_command(self, runner):
        """--minimize-reads must not be accepted by the import command."""
        result = runner.invoke(
            cli,
            ["import", "--minimize-reads", "--source-api-key=x"],
        )
        assert result.exit_code != 0
        assert "no such option" in result.output.lower()

    def test_minimize_reads_type_scoped_with_cleanup_is_accepted(self, runner, tmp_path):
        """--minimize-reads without --filter/--id-file selects the type-scoped
        sub-mode, which loads full state.destination[type] via prefix listing.
        The cleanup diff destination[type] - source[type] is well-defined in
        this sub-mode, so the guardrail must accept the combination.

        Regression guard for the sub-mode-aware refinement: prior blanket
        rejection incorrectly blocked this safe case, forcing wrapper-side
        strips that reintroduced the O(N)→O(K) state-load regression for
        types where --id-file is otherwise the fast path.
        """
        # Use tmp local storage so the command actually initializes State
        # instead of erroring on missing storage config. We assert exit
        # against the guard specifically — the run will fail later on
        # missing API creds, that's fine; the guard is validated
        # separately below.
        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()
        dst.mkdir()
        result = runner.invoke(
            cli,
            [
                "sync",
                "--minimize-reads",
                "--resource-per-file",
                "--resources=roles",
                "--cleanup=Force",
                "--source-api-key=x",
                "--source-app-key=x",
                "--destination-api-key=y",
                "--destination-app-key=y",
                "--source-resources-path",
                str(src),
                "--destination-resources-path",
                str(dst),
            ],
        )
        # The sub-mode-aware guard must NOT fire on type-scoped + cleanup.
        # Assert BOTH the negative (guard message absent) AND the positive
        # (invocation progressed past validation into runtime — evidenced by
        # a downstream failure surface, not by exit_code == 0 which would
        # require live API creds). This dual assertion prevents a future
        # guard-message rename from silently satisfying only the negative
        # substring check.
        combined_output = (result.output + str(result.exception)).lower()
        assert "cannot be combined with --cleanup" not in combined_output, (
            "sub-mode-aware guard incorrectly rejected type-scoped + cleanup: " + combined_output
        )
        # Positive marker: some downstream indication that build_config
        # returned and the sync command began running. UsageError from
        # earlier validation stages surfaces as "usage:" in the click output;
        # its absence combined with an alternative failure (network, auth,
        # or successful exit) confirms we reached runtime.
        assert "usage:" not in combined_output, (
            "unexpected earlier UsageError blocked the type-scoped path: " + combined_output
        )

    def test_minimize_reads_id_file_with_cleanup_is_rejected(self, runner, tmp_path):
        """--minimize-reads + --id-file (or exact-id --filter) selects the
        ID-targeted sub-mode, which loads only listed IDs into
        state.destination[type]. Cleanup's diff would delete legitimate
        destination records outside the ID scope — the guardrail must fire.
        """
        id_file = tmp_path / "ids.json"
        id_file.write_text('{"monitors": ["12345"]}')
        result = runner.invoke(
            cli,
            [
                "sync",
                "--minimize-reads",
                "--resource-per-file",
                "--resources=monitors",
                "--id-file",
                str(id_file),
                "--cleanup=Force",
                "--source-api-key=x",
                "--source-app-key=x",
                "--destination-api-key=y",
                "--destination-app-key=y",
            ],
        )
        assert result.exit_code != 0
        combined_output = (result.output + str(result.exception)).lower()
        assert "id-file" in combined_output or "exact-id" in combined_output, (
            "guard message must name the actual trigger (id-file or exact-id filter): " + combined_output
        )
        assert "cleanup" in combined_output

    def test_minimize_reads_exact_id_filter_with_cleanup_is_rejected(self, runner):
        """Exact-id --filter also selects ID-targeted sub-mode; same guard
        must fire with the sub-mode-aware message.
        """
        result = runner.invoke(
            cli,
            [
                "sync",
                "--minimize-reads",
                "--resource-per-file",
                "--resources=roles",
                "--filter",
                "Type=roles;Name=id;Value=role-1;Operator=exactmatch",
                "--cleanup=Force",
                "--source-api-key=x",
                "--source-app-key=x",
                "--destination-api-key=y",
                "--destination-app-key=y",
            ],
        )
        assert result.exit_code != 0
        combined_output = (result.output + str(result.exception)).lower()
        # Assert on the specific sub-mode-aware guard message, not a generic
        # "cleanup or filter" substring — otherwise an unrelated failure that
        # happens to mention "filter" would pass this test.
        assert "cannot be combined with --cleanup" in combined_output, combined_output
        assert "id-file or exact-id" in combined_output, combined_output

    def test_minimize_reads_id_file_disjoint_types_with_cleanup_is_accepted(self, runner, tmp_path):
        """Regression guard for the disjoint-types case: --id-file supplies
        IDs for types that are NOT in --resources. Sub-mode selection at
        configuration.py:636-643 intersects id_payload with --resources; the
        empty intersection leaves _state_exact_ids at None and falls through
        to type-scoped loading. Guard must NOT fire — the effective sub-mode
        is type-scoped, which is safe with --cleanup.

        Prior draft of the guard gated on ``bool(id_payload)`` and would
        incorrectly fire here.
        """
        id_file = tmp_path / "ids.json"
        # id-file lists monitors, but --resources requests roles only.
        # Intersection is empty; _state_exact_ids stays None; sub-mode is
        # type-scoped.
        id_file.write_text('{"monitors": ["12345"]}')
        src = tmp_path / "src"
        dst = tmp_path / "dst"
        src.mkdir()
        dst.mkdir()
        result = runner.invoke(
            cli,
            [
                "sync",
                "--minimize-reads",
                "--resource-per-file",
                "--resources=roles",
                "--id-file",
                str(id_file),
                "--cleanup=Force",
                "--source-api-key=x",
                "--source-app-key=x",
                "--destination-api-key=y",
                "--destination-app-key=y",
                "--source-resources-path",
                str(src),
                "--destination-resources-path",
                str(dst),
            ],
        )
        combined_output = (result.output + str(result.exception)).lower()
        assert "cannot be combined with --cleanup" not in combined_output, (
            "sub-mode-aware guard incorrectly rejected disjoint-id-file + type-scoped + cleanup: "
            + combined_output
        )
        # Positive marker: no earlier UsageError, so build_config progressed
        # past all validation blocks (see companion test for rationale).
        assert "usage:" not in combined_output, (
            "unexpected earlier UsageError blocked the disjoint-id-file path: " + combined_output
        )


class TestS3TypeScopedGet:
    def test_s3_get_type_scoped_uses_per_type_prefix(self):
        """S3 get() with resource_types uses type-specific prefix, not broad prefix."""
        with patch("datadog_sync.utils.storage.aws_s3_bucket.boto3") as mock_boto3:
            mock_client = MagicMock()
            mock_boto3.client.return_value = mock_client

            # Empty paginated response
            mock_client.list_objects_v2.return_value = {"IsTruncated": False}

            from datadog_sync.utils.storage.aws_s3_bucket import AWSS3Bucket

            backend = AWSS3Bucket(
                source_resources_path="resources/source",
                destination_resources_path="resources/destination",
                config={
                    "aws_bucket_name": "test-bucket",
                    "aws_region_name": "us-east-1",
                    "aws_access_key_id": "",
                    "aws_secret_access_key": "",
                    "aws_session_token": "",
                },
            )

            backend.get(Origin.SOURCE, resource_types=["roles"])

            # Should list with type-specific prefix, not broad prefix
            call_kwargs = mock_client.list_objects_v2.call_args_list[0][1]
            assert call_kwargs["Prefix"] == "resources/source/roles."
            assert "dashboard" not in call_kwargs["Prefix"]

    def test_s3_get_broad_prefix_when_no_resource_types(self):
        """S3 get() without resource_types uses the broad prefix (existing behavior)."""
        with patch("datadog_sync.utils.storage.aws_s3_bucket.boto3") as mock_boto3:
            mock_client = MagicMock()
            mock_boto3.client.return_value = mock_client
            mock_client.list_objects_v2.return_value = {"IsTruncated": False}

            from datadog_sync.utils.storage.aws_s3_bucket import AWSS3Bucket

            backend = AWSS3Bucket(
                source_resources_path="resources/source",
                destination_resources_path="resources/destination",
                config={
                    "aws_bucket_name": "test-bucket",
                    "aws_region_name": "us-east-1",
                    "aws_access_key_id": "",
                    "aws_secret_access_key": "",
                    "aws_session_token": "",
                },
            )

            backend.get(Origin.SOURCE, resource_types=None)

            call_kwargs = mock_client.list_objects_v2.call_args_list[0][1]
            assert call_kwargs["Prefix"] == "resources/source"


# ---------------------------------------------------------------------------
# GREEN/GREEN Regression Tests — must pass BEFORE and AFTER the fix
# ---------------------------------------------------------------------------


class TestMonitorsConnectIdRegression:
    """Existing monitors connect_id behavior must be unchanged after the synthetics fix."""

    def _make_monitors(self, destination_state=None):
        from collections import defaultdict
        from datadog_sync.model.monitors import Monitors

        mock_config = MagicMock()
        state = defaultdict(dict)
        if destination_state:
            state.update(destination_state)
        mock_config.state.destination = state
        mock_config.state.synthetics_test_keys.side_effect = lambda origin: state.get("synthetics_tests", {})
        return Monitors(mock_config)

    def test_composite_monitor_remaps_regular_monitor_id(self):
        """Composite monitor query remapped via monitors dict when ID found directly."""
        dst = {
            "monitors": {"12345": {"id": "99999"}},
            "synthetics_tests": {},
            "service_level_objectives": {},
        }
        monitors = self._make_monitors(dst)
        r_obj = {"type": "composite", "query": "12345"}
        result = monitors.connect_id("query", r_obj, "monitors")
        assert r_obj["query"] == "99999"
        assert result == []

    def test_slo_alert_monitor_remaps_slo_id(self):
        """SLO alert monitor query remapped via service_level_objectives lookup."""
        dst = {
            "monitors": {},
            "synthetics_tests": {},
            "service_level_objectives": {"slo-src-id": {"id": "slo-dest-id"}},
        }
        monitors = self._make_monitors(dst)
        r_obj = {"type": "slo alert", "query": 'error_budget("slo-src-id").'}
        result = monitors.connect_id("query", r_obj, "service_level_objectives")
        assert "slo-dest-id" in r_obj["query"]
        assert result == []

    def test_non_composite_query_returns_none(self):
        """Non-composite, non-slo-alert query key returns None (base class fallthrough)."""
        dst = {"monitors": {}, "synthetics_tests": {}, "service_level_objectives": {}}
        monitors = self._make_monitors(dst)
        r_obj = {"type": "metric alert", "query": "avg:system.cpu.user{*}"}
        result = monitors.connect_id("query", r_obj, "monitors")
        assert result is None

    def test_principals_remapping_unchanged(self):
        """Principal remapping is unaffected by the synthetics bypass fix."""
        dst = {
            "monitors": {},
            "synthetics_tests": {},
            "service_level_objectives": {},
            "users": {"src-user-id": {"id": "dst-user-id"}},
            "roles": {},
            "teams": {},
        }
        monitors = self._make_monitors(dst)
        r_obj = {"principals": ["user:src-user-id"]}
        result = monitors.connect_id("principals", r_obj, "users")
        assert r_obj["principals"][0] == "user:dst-user-id"
        assert result == []


class TestSLOConnectIdRegression:
    """Existing SLO connect_id behavior must be unchanged after the fix."""

    def _make_slo(self, destination_state=None):
        from collections import defaultdict
        from datadog_sync.model.service_level_objectives import ServiceLevelObjectives

        mock_config = MagicMock()
        state = defaultdict(dict)
        if destination_state:
            state.update(destination_state)
        mock_config.state.destination = state
        mock_config.state.synthetics_test_keys.side_effect = lambda origin: state.get("synthetics_tests", {})
        return ServiceLevelObjectives(mock_config)

    def test_slo_remaps_regular_monitor_id(self):
        """SLO monitor_ids remapped when monitor found directly in destination state."""
        dst = {"monitors": {"12345": {"id": "99999"}}, "synthetics_tests": {}}
        slo = self._make_slo(dst)
        r_obj = {"monitor_ids": [12345]}
        result = slo.connect_id("monitor_ids", r_obj, "monitors")
        assert r_obj["monitor_ids"][0] == "99999"
        assert result == []

    def test_slo_remaps_synthetics_monitor_in_full_load(self):
        """SLO falls back to synthetics_tests scan when monitor not found directly."""
        dst = {
            "monitors": {},
            "synthetics_tests": {"pub-abc#12345": {"monitor_id": 99999}},
        }
        slo = self._make_slo(dst)
        r_obj = {"monitor_ids": [12345]}
        result = slo.connect_id("monitor_ids", r_obj, "monitors")
        assert r_obj["monitor_ids"][0] == 99999
        assert result == []


class TestSyntheticsTestSuitesConnectIdRegression:
    """Existing SyntheticsTestSuites connect_id behavior unchanged after fix."""

    def _make_test_suites(self, destination_state=None):
        from collections import defaultdict
        from datadog_sync.model.synthetics_test_suites import SyntheticsTestSuites

        mock_config = MagicMock()
        state = defaultdict(dict)
        if destination_state:
            state.update(destination_state)
        mock_config.state.destination = state
        mock_config.state.synthetics_test_keys.side_effect = lambda origin: state.get("synthetics_tests", {})
        return SyntheticsTestSuites(mock_config)

    def test_connect_id_remaps_in_full_load(self):
        """connect_id remaps public_id via startswith scan when all data is loaded."""
        dst = {"synthetics_tests": {"pub-abc#12345": {"public_id": "dest-pub-abc"}}}
        suites = self._make_test_suites(dst)
        r_obj = {"public_id": "pub-abc"}
        result = suites.connect_id("public_id", r_obj, "synthetics_tests")
        assert r_obj["public_id"] == "dest-pub-abc"
        assert result == []


class TestSyntheticsGlobalVariablesConnectIdRegression:
    """Existing SyntheticsGlobalVariables connect_id behavior unchanged after fix."""

    def _make_global_vars(self, destination_state=None):
        from collections import defaultdict
        from datadog_sync.model.synthetics_global_variables import SyntheticsGlobalVariables

        mock_config = MagicMock()
        state = defaultdict(dict)
        if destination_state:
            state.update(destination_state)
        mock_config.state.destination = state
        mock_config.state.synthetics_test_keys.side_effect = lambda origin: state.get("synthetics_tests", {})
        return SyntheticsGlobalVariables(mock_config)

    def test_connect_id_remaps_in_full_load(self):
        """connect_id remaps value via startswith scan when all data is loaded."""
        dst = {"synthetics_tests": {"pub-abc#12345": {"public_id": "dest-pub-abc"}}}
        gvars = self._make_global_vars(dst)
        r_obj = {"formula": "pub-abc"}
        result = gvars.connect_id("formula", r_obj, "synthetics_tests")
        assert r_obj["formula"] == "dest-pub-abc"
        assert result == []


# ---------------------------------------------------------------------------
# RED/GREEN Tests — fail BEFORE fix, pass AFTER
# ---------------------------------------------------------------------------


class TestEnsureResourceTypeLoaded:
    """State.ensure_resource_type_loaded() — new bulk-load method."""

    def _make_state(self, tmp_path, resource_types=None):
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir(exist_ok=True)
        Path(dst_path).mkdir(exist_ok=True)
        kwargs = dict(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
        )
        if resource_types is not None:
            kwargs["resource_types"] = resource_types
        return State(**kwargs)

    def _write_synthetics(self, tmp_path, src=True, dst=True):
        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir(exist_ok=True)
        Path(dst_path).mkdir(exist_ok=True)
        backend = LocalFile(
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
        )
        data = StorageData()
        if src:
            data.source["synthetics_tests"]["pub-id#12345"] = {"public_id": "pub-id", "monitor_id": 12345}
        if dst:
            data.destination["synthetics_tests"]["pub-id#12345"] = {"public_id": "dest-pub-id", "monitor_id": 99999}
        if src and dst:
            origin = Origin.ALL
        elif src:
            origin = Origin.SOURCE
        else:
            origin = Origin.DESTINATION
        backend.put(origin, data)

    def test_noop_when_not_minimize_reads(self, tmp_path):
        """ensure_resource_type_loaded is a no-op when _minimize_reads is False."""
        state = self._make_state(tmp_path)  # no resource_types → full load
        assert state._minimize_reads is False
        with patch.object(state._storage, "get", wraps=state._storage.get) as mock_get:
            state.ensure_resource_type_loaded("synthetics_tests")
            mock_get.assert_not_called()

    def test_loads_source_and_destination(self, tmp_path):
        """ensure_resource_type_loaded loads both source and destination into state."""
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        assert not state._data.source.get("synthetics_tests")

        state.ensure_resource_type_loaded("synthetics_tests")

        assert "pub-id#12345" in state._data.source["synthetics_tests"]
        assert "pub-id#12345" in state._data.destination["synthetics_tests"]

    def test_idempotent_second_call(self, tmp_path):
        """ensure_resource_type_loaded calls _storage.get exactly once on repeated calls."""
        self._write_synthetics(tmp_path, dst=False)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        with patch.object(state._storage, "get", wraps=state._storage.get) as mock_get:
            state.ensure_resource_type_loaded("synthetics_tests")
            state.ensure_resource_type_loaded("synthetics_tests")
            assert mock_get.call_count == 1

    def test_does_not_overwrite_existing_entries(self, tmp_path):
        """ensure_resource_type_loaded uses insert-if-absent: never overwrites modified entries."""
        self._write_synthetics(tmp_path, src=False, dst=True)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        # Simulate a mid-sync modification
        modified = {"public_id": "MODIFIED", "monitor_id": 0}
        state._data.destination["synthetics_tests"]["pub-id#12345"] = modified

        state.ensure_resource_type_loaded("synthetics_tests")

        assert state._data.destination["synthetics_tests"]["pub-id#12345"] == modified

    def test_handles_empty_storage_gracefully(self, tmp_path):
        """ensure_resource_type_loaded handles missing resource type without error."""
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        # No synthetics_tests files in storage — should not raise
        state.ensure_resource_type_loaded("synthetics_tests")
        # defaultdict should NOT be polluted with an empty entry
        assert state._data.source.get("synthetics_tests") is None

    def test_destination_only_bulk_load_leaves_source_unread(self, tmp_path):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        with patch.object(state._storage, "get", wraps=state._storage.get) as get:
            state.ensure_resource_type_loaded("synthetics_tests", origin=Origin.DESTINATION)
            state.ensure_resource_type_loaded("synthetics_tests", origin=Origin.DESTINATION)
        get.assert_called_once_with(Origin.DESTINATION, resource_types=["synthetics_tests"])
        assert "synthetics_tests" not in state.source
        assert "pub-id#12345" in state.destination["synthetics_tests"]

    @pytest.mark.parametrize("first", [Origin.SOURCE, Origin.DESTINATION])
    def test_bulk_load_all_after_one_origin_loads_only_missing_origin(self, tmp_path, first):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests", origin=first)
        other = Origin.SOURCE if first == Origin.DESTINATION else Origin.DESTINATION
        with patch.object(state._storage, "get", wraps=state._storage.get) as get:
            state.ensure_resource_type_loaded("synthetics_tests")
        get.assert_called_once_with(other, resource_types=["synthetics_tests"])
        assert "pub-id#12345" in state.source["synthetics_tests"]
        assert "pub-id#12345" in state.destination["synthetics_tests"]

    def test_destination_bulk_load_does_not_suppress_lazy_source_or_overwrite_edits(self, tmp_path):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests", origin=Origin.DESTINATION)
        state.destination["synthetics_tests"]["pub-id#12345"]["public_id"] = "edited"
        state.ensure_resource_loaded("synthetics_tests", "pub-id#12345")
        assert state.source["synthetics_tests"]["pub-id#12345"]["public_id"] == "pub-id"
        assert state.destination["synthetics_tests"]["pub-id#12345"]["public_id"] == "edited"

    def test_destination_bulk_load_then_lazy_source_dump_writes_only_source(self, tmp_path):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests", origin=Origin.DESTINATION)
        state.ensure_resource_loaded("synthetics_tests", "pub-id#12345")
        with patch.object(state._storage, "put", wraps=state._storage.put) as put:
            state.dump_state()
        written = put.call_args.args[1]
        assert written.source["synthetics_tests"] == state.source["synthetics_tests"]
        assert "pub-id#12345" in written.source["synthetics_tests"]
        assert not written.destination.get("synthetics_tests")

    @pytest.mark.parametrize("origin", [Origin.ALL, Origin.SOURCE, Origin.DESTINATION])
    def test_dump_excludes_unmodified_bulk_entries(self, tmp_path, origin):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests")
        with patch.object(state._storage, "put", wraps=state._storage.put) as put:
            state.dump_state(origin)
        assert not put.call_args.args[1].source.get("synthetics_tests")
        assert not put.call_args.args[1].destination.get("synthetics_tests")
        assert "pub-id#12345" in state.source["synthetics_tests"]
        assert "pub-id#12345" in state.destination["synthetics_tests"]

    @pytest.mark.parametrize("side", ["source", "destination"])
    @pytest.mark.parametrize("in_place", [False, True])
    def test_dump_writes_modified_bulk_entry_and_other_run_entries(self, tmp_path, side, in_place):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests")
        entries = getattr(state, side)["synthetics_tests"]
        if in_place:
            entries["pub-id#12345"].update({"config": {"steps": [{"name": "edited"}]}})
        else:
            entries["pub-id#12345"] = {"public_id": "edited"}
        state.source["dashboards"]["new"] = {"id": "new"}
        with patch.object(state._storage, "put", wraps=state._storage.put) as put:
            state.dump_state()
        written = put.call_args.args[1]
        assert getattr(written, side)["synthetics_tests"] == entries
        other_side = "destination" if side == "source" else "source"
        assert not getattr(written, other_side).get("synthetics_tests")
        assert written.source["dashboards"] == {"new": {"id": "new"}}
        if in_place:
            entries["pub-id#12345"]["config"]["steps"][0]["name"] = "edited again"
            state.dump_state()
        persisted = state._storage.get(Origin.ALL)
        assert getattr(persisted, side)["synthetics_tests"] == entries

    def test_bulk_fingerprints_are_16_byte_blake2b_digests(self, tmp_path):
        import hashlib
        import json

        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests", origin=Origin.DESTINATION)
        fingerprint = state._bulk_loaded_fingerprints[(Origin.DESTINATION, "synthetics_tests")]["pub-id#12345"]
        entry = state.destination["synthetics_tests"]["pub-id#12345"]
        assert isinstance(fingerprint, bytes)
        assert len(fingerprint) == 16
        assert fingerprint == hashlib.blake2b(json.dumps(entry, sort_keys=True).encode(), digest_size=16).digest()

    def test_dump_writes_bulk_entry_with_mixed_type_keys(self, tmp_path):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests", origin=Origin.DESTINATION)
        entry = state.destination["synthetics_tests"]["pub-id#12345"]
        entry["config"] = {1: "integer key", "a": "string key"}
        with patch.object(state._storage, "put", wraps=state._storage.put) as put:
            state.dump_state()
        assert put.call_args.args[1].destination["synthetics_tests"]["pub-id#12345"] == entry
        assert "pub-id#12345" not in state._bulk_loaded_fingerprints[(Origin.DESTINATION, "synthetics_tests")]
        persisted = state._storage.get(Origin.DESTINATION)
        assert persisted.destination["synthetics_tests"]["pub-id#12345"]["config"] == {
            "1": "integer key", "a": "string key"
        }

    def test_dump_treats_sorted_json_value_error_as_changed(self, tmp_path):
        import json

        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests", origin=Origin.DESTINATION)
        dumps = json.dumps

        def reject_sorted(value, **kwargs):
            if kwargs.get("sort_keys"):
                raise ValueError("cannot compare sorted JSON")
            return dumps(value, **kwargs)

        with (
            patch("datadog_sync.utils.state.json.dumps", side_effect=reject_sorted),
            patch.object(state._storage, "put", wraps=state._storage.put) as put,
        ):
            state.dump_state()
        assert "pub-id#12345" in put.call_args.args[1].destination["synthetics_tests"]
        assert "pub-id#12345" not in state._bulk_loaded_fingerprints[(Origin.DESTINATION, "synthetics_tests")]

    def test_dump_persists_revert_after_modified_entry_was_written(self, tmp_path):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests")
        entry = state.destination["synthetics_tests"]["pub-id#12345"]
        original = entry["public_id"]
        entry["public_id"] = "edited"
        state.dump_state(Origin.DESTINATION)
        entry["public_id"] = original
        state.dump_state(Origin.DESTINATION)
        assert state._storage.get(Origin.DESTINATION).destination["synthetics_tests"]["pub-id#12345"] == entry

    def test_dump_recreates_bulk_entry_restored_after_pruning(self, tmp_path):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests")
        state.mark_source_authoritative(["synthetics_tests"])
        original = state.source["synthetics_tests"].pop("pub-id#12345")
        state.dump_state(Origin.SOURCE)
        assert not (tmp_path / "source" / "synthetics_tests.pub-id#12345.json").exists()
        state.source["synthetics_tests"]["pub-id#12345"] = original
        state.dump_state(Origin.SOURCE)
        assert state._storage.get(Origin.SOURCE).source["synthetics_tests"]["pub-id#12345"] == original

    def test_dump_writes_preexisting_entry_not_overwritten_by_bulk_load(self, tmp_path):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.destination["synthetics_tests"]["pub-id#12345"] = {"public_id": "edited"}
        state.ensure_resource_type_loaded("synthetics_tests")
        with patch.object(state._storage, "put", wraps=state._storage.put) as put:
            state.dump_state()
        assert put.call_args.args[1].destination["synthetics_tests"] == {
            "pub-id#12345": {"public_id": "edited"}
        }

    def test_prune_preserves_excluded_bulk_entries(self, tmp_path):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests")
        state.mark_source_authoritative(["synthetics_tests"])
        stale = tmp_path / "dest" / "synthetics_tests.stale.json"
        stale.write_text('{"stale": {"public_id": "stale"}}')
        with patch.object(state._storage, "put", wraps=state._storage.put) as put:
            state.dump_state()
        assert not put.call_args.args[1].source.get("synthetics_tests")
        assert not put.call_args.args[1].destination.get("synthetics_tests")
        assert not stale.exists()
        for folder in ("source", "dest"):
            assert (tmp_path / folder / "synthetics_tests.pub-id#12345.json").exists()
        reloaded = state._storage.get(Origin.ALL)
        assert "pub-id#12345" in reloaded.source["synthetics_tests"]
        assert "pub-id#12345" in reloaded.destination["synthetics_tests"]

    def test_dump_preserves_full_load_behavior(self, tmp_path):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path)
        state.ensure_resource_type_loaded("synthetics_tests", origin=Origin.DESTINATION)
        with patch.object(state._storage, "put", wraps=state._storage.put) as put:
            state.dump_state()
        assert put.call_args.args[1] is state._data
        assert "pub-id#12345" in put.call_args.args[1].source["synthetics_tests"]

    def test_dump_keeps_legacy_monolithic_type_complete(self, tmp_path):
        self._write_synthetics(tmp_path)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state._storage.resource_per_file = False
        state.ensure_resource_type_loaded("synthetics_tests")
        state.source["synthetics_tests"]["new"] = {"public_id": "new"}
        state.dump_state()
        data = state._storage.get(Origin.ALL)
        assert set(data.source["synthetics_tests"]) == {"pub-id#12345", "new"}
        assert "pub-id#12345" in data.destination["synthetics_tests"]

    @pytest.mark.parametrize("lookup_names", [False, True])
    def test_monolithic_destination_load_preserves_both_origins_on_dump(self, tmp_path, lookup_names):
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state._storage.resource_per_file = False
        data = StorageData()
        data.source["synthetics_tests"]["pub-id#12345"] = {"public_id": "pub-id", "monitor_id": 12345}
        data.destination["synthetics_tests"]["pub-id#12345"] = {"public_id": "dest-pub-id", "monitor_id": 99999}
        state._storage.put(Origin.ALL, data)
        with (
            patch.object(state._storage, "get", wraps=state._storage.get) as get,
            patch.object(state._storage, "list_filenames", wraps=state._storage.list_filenames) as listing,
        ):
            if lookup_names:
                assert state.synthetics_test_keys(Origin.DESTINATION) == ["pub-id#12345"]
            else:
                state.ensure_resource_type_loaded("synthetics_tests", origin=Origin.DESTINATION)
        get.assert_called_once_with(Origin.ALL, resource_types=["synthetics_tests"])
        listing.assert_not_called()
        assert state.source["synthetics_tests"] == data.source["synthetics_tests"]
        assert state.destination["synthetics_tests"] == data.destination["synthetics_tests"]
        state.dump_state()
        reloaded = state._storage.get(Origin.ALL)
        assert reloaded.source["synthetics_tests"] == data.source["synthetics_tests"]
        assert reloaded.destination["synthetics_tests"] == data.destination["synthetics_tests"]

    def test_dump_preserves_filename_collision_guard_with_excluded_entry(self, tmp_path):
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        data = StorageData()
        data.source["synthetics_tests"]["test:id"] = {"public_id": "original"}
        state._storage.put(Origin.SOURCE, data)
        state.ensure_resource_type_loaded("synthetics_tests")
        state.source["synthetics_tests"]["test.id"] = {"public_id": "collision"}
        state.dump_state(Origin.SOURCE)
        assert state._storage.get(Origin.SOURCE).source["synthetics_tests"] == data.source["synthetics_tests"]

    def test_populates_ensure_attempted_for_bulk_loaded_keys(self, tmp_path):
        """Bulk-loaded keys are added to _ensure_attempted to prevent redundant I/O."""
        self._write_synthetics(tmp_path, dst=False)
        state = self._make_state(tmp_path, resource_types=["dashboards"])
        state.ensure_resource_type_loaded("synthetics_tests")
        assert ("synthetics_tests", "pub-id#12345") in state._ensure_attempted


class TestMonitorsCompositeMinimizeReads:
    """Monitors composite connect_id remaps synthetics monitor IDs in minimize-reads mode."""

    def _setup(self, tmp_path):
        from datadog_sync.model.monitors import Monitors
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()
        backend = LocalFile(
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
        )
        data = StorageData()
        data.destination["synthetics_tests"]["pub-abc#12345"] = {"public_id": "pub-abc", "monitor_id": 99999}
        backend.put(Origin.DESTINATION, data)

        state = State(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
            resource_types=["monitors"],
        )
        mock_config = MagicMock()
        mock_config.state = state
        return state, Monitors(mock_config)

    def test_composite_monitor_remaps_synthetics_monitor_id(self, tmp_path):
        """Composite monitor query remapped via synthetics_tests names in minimize-reads mode."""
        state, monitors = self._setup(tmp_path)
        r_obj = {"type": "composite", "query": "12345"}
        with patch.object(state._storage, "get", wraps=state._storage.get) as get:
            result = monitors.connect_id("query", r_obj, "monitors")
        get.assert_not_called()
        assert r_obj["query"] == "99999"
        assert result == []

    def test_non_composite_does_not_trigger_bulk_load(self, tmp_path):
        """Non-composite monitors do not trigger ensure_resource_type_loaded."""
        state, monitors = self._setup(tmp_path)
        r_obj = {"type": "metric alert", "query": "avg:system.cpu.user{*}"}
        monitors.connect_id("query", r_obj, "monitors")
        assert (Origin.DESTINATION, "synthetics_tests") not in state._bulk_loaded_types

    def test_slo_alert_monitor_accesses_slo_state_lazily(self, tmp_path):
        """SLO alert branch accesses service_level_objectives without crashing in minimize-reads mode."""
        state, monitors = self._setup(tmp_path)
        # SLO not in state — should return failed connection, not crash
        r_obj = {"type": "slo alert", "query": 'error_budget("slo-src-id").'}
        result = monitors.connect_id("query", r_obj, "service_level_objectives")
        assert "slo-src-id" in result


class TestSLOConnectIdMinimizeReads:
    """SLO connect_id remaps synthetics monitor IDs in minimize-reads mode."""

    def _setup(self, tmp_path):
        from datadog_sync.model.service_level_objectives import ServiceLevelObjectives
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()
        backend = LocalFile(
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
        )
        data = StorageData()
        data.destination["synthetics_tests"]["pub-abc#12345"] = {"public_id": "pub-abc", "monitor_id": 99999}
        backend.put(Origin.DESTINATION, data)

        state = State(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
            resource_types=["service_level_objectives"],
        )
        mock_config = MagicMock()
        mock_config.state = state
        return state, ServiceLevelObjectives(mock_config)

    def test_slo_monitor_ids_remaps_synthetics_monitor(self, tmp_path):
        """SLO monitor_ids remapped via synthetics_tests fallback in minimize-reads mode."""
        state, slo = self._setup(tmp_path)
        r_obj = {"monitor_ids": [12345]}
        with patch.object(state._storage, "get", wraps=state._storage.get) as get:
            result = slo.connect_id("monitor_ids", r_obj, "monitors")
        get.assert_not_called()
        assert r_obj["monitor_ids"][0] == 99999
        assert result == []

    def test_destination_monitor_helper_remaps_synthetics_monitor(self, tmp_path):
        state, slo = self._setup(tmp_path)
        with patch.object(state._storage, "get", wraps=state._storage.get) as get:
            assert slo._destination_monitor_id_for_slo("12345") == 99999
        get.assert_not_called()

    def test_source_only_synthetics_monitor_is_failed_connection_not_stale(self, tmp_path):
        from datadog_sync.utils.resource_utils import ResourceConnectionError

        state, slo = self._setup(tmp_path)
        source = StorageData()
        source.source["synthetics_tests"]["unsynced#67890"] = {"public_id": "unsynced", "monitor_id": 67890}
        state._storage.put(Origin.SOURCE, source)
        slo.config.skip_failed_resource_connections = False
        resource = {"monitor_ids": [67890]}
        with pytest.raises(ResourceConnectionError):
            slo.connect_resources("slo-id", resource)
        assert resource["monitor_ids"] == [67890]
        assert not state.source.get("synthetics_tests")
        with patch.object(state._storage, "put", wraps=state._storage.put) as put:
            state.dump_state()
        assert not put.call_args.args[1].source.get("synthetics_tests")

    def test_slo_regular_monitor_does_not_trigger_bulk_load(self, tmp_path):
        """SLO does not trigger ensure_resource_type_loaded when monitor found directly."""
        from datadog_sync.model.service_level_objectives import ServiceLevelObjectives
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()
        state = State(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
            resource_types=["service_level_objectives"],
        )
        # Simulate resource_connections pipeline having loaded the monitor
        state._data.destination["monitors"]["12345"] = {"id": "99999"}

        mock_config = MagicMock()
        mock_config.state = state
        slo = ServiceLevelObjectives(mock_config)

        r_obj = {"monitor_ids": [12345]}
        slo.connect_id("monitor_ids", r_obj, "monitors")
        assert (Origin.DESTINATION, "synthetics_tests") not in state._bulk_loaded_types


class TestSyntheticsTestSuitesMinimizeReads:
    """SyntheticsTestSuites connect_id remaps public_id in minimize-reads mode."""

    def test_connect_id_remaps_via_startswith_after_name_listing(self, tmp_path):
        """connect_id remaps public_id after listing synthetics_tests names."""
        from datadog_sync.model.synthetics_test_suites import SyntheticsTestSuites
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()
        backend = LocalFile(
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
        )
        data = StorageData()
        data.destination["synthetics_tests"]["pub-abc#12345"] = {"public_id": "dest-pub-abc"}
        backend.put(Origin.DESTINATION, data)

        state = State(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
            resource_types=["synthetics_test_suites"],
        )
        mock_config = MagicMock()
        mock_config.state = state
        suites = SyntheticsTestSuites(mock_config)

        r_obj = {"public_id": "pub-abc"}
        with patch.object(state._storage, "get", wraps=state._storage.get) as get:
            result = suites.connect_id("public_id", r_obj, "synthetics_tests")
        get.assert_not_called()
        assert r_obj["public_id"] == "dest-pub-abc"
        assert result == []

    @pytest.mark.parametrize("listing_supported", [False, True])
    def test_suite_lookup_dump_does_not_write_unrelated_synthetics(self, tmp_path, listing_supported):
        from datadog_sync.model.synthetics_test_suites import SyntheticsTestSuites

        helper = TestEnsureResourceTypeLoaded()
        helper._write_synthetics(tmp_path)
        state = helper._make_state(tmp_path, resource_types=["synthetics_test_suites"])
        unrelated = StorageData()
        unrelated.destination["synthetics_tests"]["unrelated#54321"] = {"public_id": "unrelated"}
        state._storage.put(Origin.DESTINATION, unrelated)
        config = MagicMock()
        config.state = state
        suite = SyntheticsTestSuites(config)
        with patch.object(state._storage, "list_filenames", wraps=state._storage.list_filenames) as listing:
            if not listing_supported:
                listing.side_effect = NotImplementedError
            obj = {"public_id": "pub-id"}
            assert suite.connect_id("public_id", obj, "synthetics_tests") == []
        assert obj["public_id"] == "dest-pub-id"
        state.destination["synthetics_test_suites"]["new-suite"] = {"id": "new-suite"}
        with patch.object(state._storage, "put", wraps=state._storage.put) as put:
            state.dump_state()
        written = put.call_args.args[1]
        assert written.source["synthetics_tests"] == state.source["synthetics_tests"]
        assert "pub-id#12345" in written.source["synthetics_tests"]
        assert written.destination["synthetics_test_suites"] == {"new-suite": {"id": "new-suite"}}
        expected = {"pub-id#12345"} if listing_supported else set()
        assert set(written.destination.get("synthetics_tests", {})) == expected
        assert state._storage.get(Origin.DESTINATION).destination["synthetics_tests"]["unrelated#54321"] == {
            "public_id": "unrelated"
        }


class TestSyntheticsGlobalVariablesMinimizeReads:
    """SyntheticsGlobalVariables connect_id remaps via startswith in minimize-reads mode."""

    def test_connect_id_remaps_via_startswith_after_name_listing(self, tmp_path):
        """connect_id remaps value after listing synthetics_tests names."""
        from datadog_sync.model.synthetics_global_variables import SyntheticsGlobalVariables
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()
        backend = LocalFile(
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
        )
        data = StorageData()
        data.destination["synthetics_tests"]["pub-abc#12345"] = {"public_id": "dest-pub-abc"}
        backend.put(Origin.DESTINATION, data)

        state = State(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
            resource_types=["synthetics_global_variables"],
        )
        mock_config = MagicMock()
        mock_config.state = state
        gvars = SyntheticsGlobalVariables(mock_config)

        r_obj = {"formula": "pub-abc"}
        with patch.object(state._storage, "get", wraps=state._storage.get) as get:
            result = gvars.connect_id("formula", r_obj, "synthetics_tests")
        get.assert_not_called()
        assert r_obj["formula"] == "dest-pub-abc"
        assert result == []


class TestSyntheticsTestsConnectIdRegression:
    """Existing SyntheticsTests self-referential connect_id behavior unchanged after fix."""

    def _make_synthetics_tests(self, destination_state=None):
        from collections import defaultdict

        from datadog_sync.model.synthetics_tests import SyntheticsTests

        mock_config = MagicMock()
        state = defaultdict(dict)
        if destination_state:
            state.update(destination_state)
        mock_config.state.destination = state
        mock_config.state.synthetics_test_keys.side_effect = lambda origin: state.get("synthetics_tests", {})
        return SyntheticsTests(mock_config)

    def test_connect_id_remaps_subtest_public_id_in_full_load(self):
        """connect_id remaps subtestPublicId via startswith scan when all data is loaded."""
        dst = {"synthetics_tests": {"pub-abc#12345": {"public_id": "dest-pub-abc"}}}
        st = self._make_synthetics_tests(dst)
        r_obj = {"subtestPublicId": "pub-abc"}
        result = st.connect_id("subtestPublicId", r_obj, "synthetics_tests")
        assert r_obj["subtestPublicId"] == "dest-pub-abc"
        assert result == []

    def test_connect_id_returns_failed_when_subtest_not_found(self):
        """connect_id returns failed connection when subtest not in destination state."""
        dst = {"synthetics_tests": {}}
        st = self._make_synthetics_tests(dst)
        r_obj = {"subtestPublicId": "pub-missing"}
        result = st.connect_id("subtestPublicId", r_obj, "synthetics_tests")
        assert r_obj["subtestPublicId"] == "pub-missing"  # unchanged
        assert result == ["pub-missing"]

    def test_connect_id_private_locations_unchanged(self):
        """Private locations branch is unaffected by the synthetics_tests fix."""
        dst = {
            "synthetics_private_locations": {"pl:my-loc": {"id": "pl:dest-loc"}},
            "synthetics_tests": {},
        }
        st = self._make_synthetics_tests(dst)
        st.config.resources["synthetics_private_locations"].pl_id_regex.match.return_value = True
        r_obj = {"locations": ["pl:my-loc"]}
        result = st.connect_id("locations", r_obj, "synthetics_private_locations")
        assert r_obj["locations"][0] == "pl:dest-loc"
        assert result == []


# ---------------------------------------------------------------------------
# RED/GREEN Tests — TestSyntheticsTestsSelfRefMinimizeReads fails BEFORE fix
# ---------------------------------------------------------------------------


class TestSyntheticsTestsSelfRefMinimizeReads:
    """SyntheticsTests self-referential connect_id remaps subtestPublicId in minimize-reads mode."""

    def test_connect_id_remaps_subtest_after_name_listing(self, tmp_path):
        """connect_id remaps subtestPublicId after listing synthetics_tests names in minimize-reads mode."""
        from datadog_sync.model.synthetics_tests import SyntheticsTests
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()
        backend = LocalFile(
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
        )
        data = StorageData()
        data.destination["synthetics_tests"]["pub-abc#12345"] = {"public_id": "dest-pub-abc", "monitor_id": 99999}
        backend.put(Origin.DESTINATION, data)

        state = State(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
            resource_types=["synthetics_tests"],
        )
        # Simulate ID-targeted mode: only a different test was loaded, subtest is absent
        state._data.destination["synthetics_tests"].clear()

        mock_config = MagicMock()
        mock_config.state = state
        st = SyntheticsTests(mock_config)

        r_obj = {"subtestPublicId": "pub-abc"}
        with patch.object(state._storage, "get", wraps=state._storage.get) as get:
            result = st.connect_id("subtestPublicId", r_obj, "synthetics_tests")
        get.assert_not_called()
        assert r_obj["subtestPublicId"] == "dest-pub-abc"
        assert result == []

    def test_subtest_missing_after_name_listing_returns_failed(self, tmp_path):
        """connect_id returns failed connection when subtest is absent from the name listing."""
        from datadog_sync.model.synthetics_tests import SyntheticsTests
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()
        # No synthetics_tests data in storage — graceful failure path
        state = State(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
            resource_types=["synthetics_tests"],
        )
        mock_config = MagicMock()
        mock_config.state = state
        st = SyntheticsTests(mock_config)

        r_obj = {"subtestPublicId": "pub-missing"}
        result = st.connect_id("subtestPublicId", r_obj, "synthetics_tests")
        assert r_obj["subtestPublicId"] == "pub-missing"  # unchanged
        assert result == ["pub-missing"]

    def test_bulk_load_not_triggered_for_private_locations(self, tmp_path):
        """Private locations branch does not trigger ensure_resource_type_loaded for synthetics_tests."""
        from datadog_sync.model.synthetics_tests import SyntheticsTests
        from datadog_sync.utils.state import State

        src_path = str(tmp_path / "source")
        dst_path = str(tmp_path / "dest")
        Path(src_path).mkdir()
        Path(dst_path).mkdir()
        state = State(
            type_=StorageType.LOCAL_FILE,
            source_resources_path=src_path,
            destination_resources_path=dst_path,
            resource_per_file=True,
            resource_types=["synthetics_tests"],
        )
        mock_config = MagicMock()
        mock_config.state = state
        st = SyntheticsTests(mock_config)

        r_obj = {"locations": []}  # empty list — for loop never runs
        st.connect_id("locations", r_obj, "synthetics_private_locations")
        assert (Origin.DESTINATION, "synthetics_tests") not in state._bulk_loaded_types


class TestSyntheticsNameLookups:
    @pytest.mark.parametrize("caller", ["monitors", "slo_connect", "slo_helper", "subtest", "suites", "globals"])
    def test_destination_lookup_lists_once_and_loads_only_match(self, tmp_path, caller):
        from datadog_sync.model.monitors import Monitors
        from datadog_sync.model.service_level_objectives import ServiceLevelObjectives
        from datadog_sync.model.synthetics_global_variables import SyntheticsGlobalVariables
        from datadog_sync.model.synthetics_test_suites import SyntheticsTestSuites
        from datadog_sync.model.synthetics_tests import SyntheticsTests

        helper = TestEnsureResourceTypeLoaded()
        helper._write_synthetics(tmp_path)
        state = helper._make_state(tmp_path, resource_types=["dashboards"])
        unrelated = StorageData()
        unrelated.destination["synthetics_tests"]["other#54321"] = {"public_id": "other", "monitor_id": 54321}
        state._storage.put(Origin.DESTINATION, unrelated)
        config = MagicMock()
        config.state = state
        with (
            patch.object(state._storage, "get", wraps=state._storage.get) as get,
            patch.object(state._storage, "list_filenames", wraps=state._storage.list_filenames) as listing,
            patch.object(state._storage, "get_single", wraps=state._storage.get_single) as single,
        ):
            for _ in range(2):
                if caller == "monitors":
                    obj = {"type": "composite", "query": "12345"}
                    assert Monitors(config).connect_id("query", obj, "monitors") == []
                    assert obj["query"] == "99999"
                elif caller == "slo_connect":
                    obj = {"monitor_ids": [12345]}
                    assert ServiceLevelObjectives(config).connect_id("monitor_ids", obj, "monitors") == []
                    assert obj["monitor_ids"] == [99999]
                elif caller == "slo_helper":
                    assert ServiceLevelObjectives(config)._destination_monitor_id_for_slo("12345") == 99999
                else:
                    model, key = {
                        "subtest": (SyntheticsTests, "subtestPublicId"),
                        "suites": (SyntheticsTestSuites, "public_id"),
                        "globals": (SyntheticsGlobalVariables, "parse_test_public_id"),
                    }[caller]
                    obj = {key: "pub-id"}
                    assert model(config).connect_id(key, obj, "synthetics_tests") == []
                    assert obj[key] == "dest-pub-id"
            get.assert_not_called()
            listing.assert_called_once_with(Origin.DESTINATION, "synthetics_tests")
        synthetics_calls = [c for c in single.call_args_list if c.args[0] == "synthetics_tests"]
        assert len(synthetics_calls) == 1
        assert synthetics_calls[0].args == ("synthetics_tests", "pub-id#12345")
        assert set(state.destination["synthetics_tests"]) == {"pub-id#12345"}

    def test_source_dependency_uses_names_without_fetching_values(self, tmp_path):
        from datadog_sync.model.service_level_objectives import ServiceLevelObjectives

        helper = TestEnsureResourceTypeLoaded()
        helper._write_synthetics(tmp_path)
        state = helper._make_state(tmp_path, resource_types=["dashboards"])
        config = MagicMock()
        config.state = state
        slo = ServiceLevelObjectives(config)
        with (
            patch.object(state._storage, "get", wraps=state._storage.get) as get,
            patch.object(state._storage, "get_single", wraps=state._storage.get_single) as single,
            patch.object(state._storage, "list_filenames", wraps=state._storage.list_filenames) as listing,
        ):
            assert slo._source_has_slo_monitor_dependency("12345")
            assert not slo._source_has_slo_monitor_dependency("2345")
            assert not slo._source_has_slo_monitor_dependency("missing")
        get.assert_not_called()
        single.assert_not_called()
        listing.assert_called_once_with(Origin.SOURCE, "synthetics_tests")
        assert not state.source.get("synthetics_tests")

    def test_name_listing_includes_new_in_memory_keys(self, tmp_path):
        helper = TestEnsureResourceTypeLoaded()
        helper._write_synthetics(tmp_path)
        state = helper._make_state(tmp_path, resource_types=["dashboards"])
        assert "pub-id#12345" in state.synthetics_test_keys(Origin.DESTINATION)
        state.destination["synthetics_tests"]["new#67890"] = {"public_id": "new"}
        assert set(state.synthetics_test_keys(Origin.DESTINATION)) == {"pub-id#12345", "new#67890"}
        assert set(state.synthetics_test_keys(Origin.SOURCE)) == {"pub-id#12345"}

    @pytest.mark.parametrize("origin", [Origin.SOURCE, Origin.DESTINATION])
    def test_unavailable_name_listing_falls_back_to_scoped_bulk_load(self, tmp_path, origin):
        helper = TestEnsureResourceTypeLoaded()
        helper._write_synthetics(tmp_path)
        state = helper._make_state(tmp_path, resource_types=["dashboards"])
        with (
            patch.object(state._storage, "list_filenames", side_effect=NotImplementedError) as listing,
            patch.object(state._storage, "get", wraps=state._storage.get) as get,
        ):
            for _ in range(2):
                assert list(state.synthetics_test_keys(origin)) == ["pub-id#12345"]
        listing.assert_called_once_with(origin, "synthetics_tests")
        get.assert_called_once_with(origin, resource_types=["synthetics_tests"])


    def test_full_load_name_lookup_uses_memory_without_storage_io(self, tmp_path):
        helper = TestEnsureResourceTypeLoaded()
        helper._write_synthetics(tmp_path)
        state = helper._make_state(tmp_path)
        with (
            patch.object(state._storage, "get", side_effect=AssertionError("unexpected bulk load")),
            patch.object(state._storage, "list_filenames", side_effect=AssertionError("unexpected listing")),
        ):
            for origin in (Origin.SOURCE, Origin.DESTINATION):
                assert state.synthetics_test_keys(origin) == ["pub-id#12345"]

    def test_subtest_with_listed_but_missing_blob_returns_failed(self, tmp_path):
        from datadog_sync.model.synthetics_tests import SyntheticsTests

        state = TestEnsureResourceTypeLoaded()._make_state(tmp_path, resource_types=["dashboards"])
        config = MagicMock()
        config.state = state
        with patch.object(
            state._storage, "list_filenames", return_value={"synthetics_tests.deleted#12345.json"}
        ):
            obj = {"subtestPublicId": "deleted"}
            assert SyntheticsTests(config).connect_id("subtestPublicId", obj, "synthetics_tests") == ["deleted"]
        assert not state.destination.get("synthetics_tests")
