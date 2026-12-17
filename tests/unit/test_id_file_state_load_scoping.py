# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

"""Tests for --id-file × --minimize-reads state-load ID-targeting on the sync command.

When --filter cannot produce exact IDs for a resource type (i.e. its state key
is not surfaced in the stored body — see extract_exact_id_filters fallback),
--id-file may supply those IDs directly. Verified here:

- host_tags, metrics_metadata, metric_percentiles, logs_indexes,
  logs_restriction_queries and users support state-load scoping only.
- id_payload scoped to --resources feeds _state_exact_ids when the filter
  path returns None.
- id_payload types outside --resources do not widen the load.
- id_payload has no effect when --minimize-reads is not set.
"""

import asyncio
from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest


# ─── Allowlist ──────────────────────────────────────────────────────────────


class TestIdFileSupportedTypesAllowlist:
    def test_host_tags_in_state_load_allowlist(self):
        from datadog_sync.utils.configuration import _ID_FILE_STATE_LOAD_SUPPORTED_TYPES

        assert "host_tags" in _ID_FILE_STATE_LOAD_SUPPORTED_TYPES

    @pytest.mark.parametrize(
        "resource_type", ["metrics_metadata", "metric_percentiles", "logs_indexes", "logs_restriction_queries"]
    )
    def test_state_only_types_in_state_load_allowlist(self, resource_type):
        from datadog_sync.utils.configuration import _ID_FILE_STATE_LOAD_SUPPORTED_TYPES

        assert resource_type in _ID_FILE_STATE_LOAD_SUPPORTED_TYPES

    def test_host_tags_NOT_in_import_allowlist(self):
        """host_tags has no working get_resources_by_ids fan-out (its
        import_resource returns None when _id is passed), so the import
        per-ID GET path would produce per-ID permanent errors. Keep it out
        of the import allowlist even though the parser accepts it."""
        from datadog_sync.utils.configuration import _ID_FILE_IMPORT_SUPPORTED_TYPES

        assert "host_tags" not in _ID_FILE_IMPORT_SUPPORTED_TYPES

    def test_metrics_metadata_NOT_in_import_allowlist(self):
        """metrics_metadata's import_resource does a real GET on _id and would
        functionally work on the import path, but keeping the two allowlists
        symmetric documents that this type was added purely for sync-command
        state-load scoping. Widen deliberately if import support is needed."""
        from datadog_sync.utils.configuration import _ID_FILE_IMPORT_SUPPORTED_TYPES

        assert "metrics_metadata" not in _ID_FILE_IMPORT_SUPPORTED_TYPES

    def test_original_import_types_still_in_import_allowlist(self):
        """Pre-existing import-command types must remain — this PR only extends."""
        from datadog_sync.utils.configuration import _ID_FILE_IMPORT_SUPPORTED_TYPES

        assert "monitors" in _ID_FILE_IMPORT_SUPPORTED_TYPES
        assert "authn_mappings" in _ID_FILE_IMPORT_SUPPORTED_TYPES
        assert "team_memberships" in _ID_FILE_IMPORT_SUPPORTED_TYPES

    def test_union_allowlist_is_union_of_both(self):
        """The parser accepts any type in either shape; runtime paths narrow."""
        from datadog_sync.utils.configuration import (
            _ID_FILE_IMPORT_SUPPORTED_TYPES,
            _ID_FILE_STATE_LOAD_SUPPORTED_TYPES,
            _ID_FILE_SUPPORTED_TYPES,
        )

        assert _ID_FILE_SUPPORTED_TYPES == _ID_FILE_IMPORT_SUPPORTED_TYPES | _ID_FILE_STATE_LOAD_SUPPORTED_TYPES

    def test_singletons_not_in_any_allowlist(self):
        """Order singletons have one resource per org; state-load scoping is a
        no-op and the import per-ID path was never wired for them. Keep excluded
        from both shapes."""
        from datadog_sync.utils.configuration import (
            _ID_FILE_IMPORT_SUPPORTED_TYPES,
            _ID_FILE_STATE_LOAD_SUPPORTED_TYPES,
        )

        for singleton in (
            "logs_indexes_order",
            "logs_archives_order",
            "logs_pipelines_order",
            "sensitive_data_scanner_groups_order",
        ):
            assert singleton not in _ID_FILE_IMPORT_SUPPORTED_TYPES
            assert singleton not in _ID_FILE_STATE_LOAD_SUPPORTED_TYPES


# ─── _parse_id_file with the extended allowlist ─────────────────────────────


def _write_payload(tmp_path: Path, payload: dict) -> Path:
    path = tmp_path / "id-file.json"
    path.write_text(json.dumps(payload))
    return path


class TestParseIdFileAcceptsNewTypes:
    def test_host_tags_accepted(self, tmp_path):
        from datadog_sync.utils.configuration import _parse_id_file
        import logging

        payload_path = _write_payload(tmp_path, {"host_tags": ["host-a", "host-b"]})
        result = _parse_id_file(str(payload_path), logging.getLogger("test"))
        assert result == {"host_tags": ["host-a", "host-b"]}

    @pytest.mark.parametrize(
        "resource_type", ["metrics_metadata", "metric_percentiles", "logs_indexes", "logs_restriction_queries"]
    )
    def test_state_only_types_accepted(self, tmp_path, resource_type):
        from datadog_sync.utils.configuration import _parse_id_file
        import logging

        payload_path = _write_payload(tmp_path, {resource_type: ["metric.a", "metric.b"]})
        result = _parse_id_file(str(payload_path), logging.getLogger("test"))
        assert result == {resource_type: ["metric.a", "metric.b"]}

    @pytest.mark.parametrize("state_key", ["abc-def-ghi", ""])
    def test_synthetics_tests_requires_composite_key(self, tmp_path, state_key):
        import click

        from datadog_sync.utils.configuration import _parse_id_file

        payload_path = _write_payload(tmp_path, {"synthetics_tests": [state_key]})
        with pytest.raises(click.UsageError, match="<public_id>#<monitor_id>"):
            _parse_id_file(str(payload_path), Mock())

    def test_other_types_still_accept_bare_ids(self, tmp_path):
        from datadog_sync.utils.configuration import _ID_FILE_SUPPORTED_TYPES, _parse_id_file

        payload = {resource_type: ["abc-def-ghi"] for resource_type in _ID_FILE_SUPPORTED_TYPES - {"synthetics_tests"}}
        payload_path = _write_payload(tmp_path, payload)
        assert _parse_id_file(str(payload_path), Mock()) == payload

    def test_mixed_types_all_supported(self, tmp_path):
        from datadog_sync.utils.configuration import _parse_id_file
        import logging

        payload_path = _write_payload(
            tmp_path,
            {"host_tags": ["h1"], "monitors": ["m1", "m2"]},
        )
        result = _parse_id_file(str(payload_path), logging.getLogger("test"))
        assert result == {"host_tags": ["h1"], "monitors": ["m1", "m2"]}

    def test_unsupported_type_still_rejected(self, tmp_path):
        """Guard against accidental over-widening: a random type still hard-fails."""
        import click

        from datadog_sync.utils.configuration import _parse_id_file
        import logging

        payload_path = _write_payload(tmp_path, {"notebooks": ["nb-1"]})
        with pytest.raises(click.UsageError):
            _parse_id_file(str(payload_path), logging.getLogger("test"))


# ─── Help text and runtime state-load scoping ────────────────────────────────


class TestOptionsHelpText:
    def test_id_file_help_mentions_sync_command_state_load(self):
        """Help text must document the new sync-command state-load scoping path
        so operators can discover it. Guard against silent regression on doc.

        Read the source file directly — Click stores decorators as callables in
        the module's lists, not resolved Option instances, so introspection via
        the module isn't ergonomic. The source-text check is sufficient because
        this is a doc-drift guard, not a behavior test."""
        import datadog_sync.commands.shared.options as options_module
        import inspect

        source = inspect.getsource(options_module)
        # Locate the --id-file help block by anchoring on its decl line.
        idx = source.find('"--id-file"')
        assert idx >= 0, "--id-file option missing from options.py"
        # Grab enough context to cover the help= argument.
        window = source[idx : idx + 1000]
        assert "sync command" in window.lower(), "help text must mention sync command"
        assert "--minimize-reads" in window, "help text must mention --minimize-reads gating"


def _users_config(tmp_path, **kwargs):
    from datadog_sync.constants import Command
    from datadog_sync.utils.configuration import build_config

    return build_config(
        Command.SYNC,
        resources="users",
        resource_per_file=True,
        source_resources_path=str(tmp_path / "source"),
        destination_resources_path=str(tmp_path / "destination"),
        filter_operator="AND",
        cleanup=kwargs.pop("cleanup", "false"),
        **kwargs,
    )


def test_users_id_file_is_state_only(tmp_path):
    from datadog_sync.utils.configuration import (
        _ID_FILE_IMPORT_SUPPORTED_TYPES,
        _ID_FILE_STATE_LOAD_SUPPORTED_TYPES,
    )
    from datadog_sync.utils.resources_handler import ResourcesHandler

    assert "users" in _ID_FILE_STATE_LOAD_SUPPORTED_TYPES
    assert "users" not in _ID_FILE_IMPORT_SUPPORTED_TYPES
    cfg = _users_config(tmp_path, id_file=str(_write_payload(tmp_path, {"users": ["user-1"]})))
    users = cfg.resources["users"]
    users.get_resources = AsyncMock(return_value=[])
    users.get_resources_by_ids = AsyncMock(side_effect=AssertionError("not an ID-targeted import type"))
    handler = ResourcesHandler(cfg)
    handler.worker = Mock()
    asyncio.run(handler._import_get_resources_cb("users", {}))
    users.get_resources.assert_awaited_once_with(cfg.source_client)
    users.get_resources_by_ids.assert_not_awaited()


@pytest.mark.parametrize("cleanup", ["true", "force"])
def test_users_id_targeted_cleanup_rejected(tmp_path, cleanup):
    import click

    with pytest.raises(click.UsageError, match="cannot be combined with --cleanup"):
        _users_config(
            tmp_path,
            minimize_reads=True,
            id_file=str(_write_payload(tmp_path, {"users": ["user-1"]})),
            cleanup=cleanup,
        )


def test_users_id_file_requires_minimize_reads_and_cleanup_keeps_full_type(tmp_path):
    from datadog_sync.constants import Origin
    from datadog_sync.utils.storage._base_storage import StorageData
    from datadog_sync.utils.storage.local_file import LocalFile

    data = StorageData()
    data.source["users"] = {"user-1": {"id": "user-1"}, "other": {"id": "other"}}
    LocalFile(str(tmp_path / "source"), str(tmp_path / "destination"), resource_per_file=True).put(Origin.ALL, data)
    cfg = _users_config(tmp_path, id_file=str(_write_payload(tmp_path, {"users": ["user-1"]})))
    assert cfg.state._exact_ids is None
    assert set(cfg.state.source["users"]) == {"user-1", "other"}
    cleanup_cfg = _users_config(tmp_path, minimize_reads=True, cleanup="force")
    assert cleanup_cfg.state._exact_ids is None
    assert cleanup_cfg.state._resource_types == ["users"]
    assert cleanup_cfg.state.source["users"] == cfg.state.source["users"]


def test_metric_percentiles_id_file_scopes_state_load_and_dump(tmp_path, mock_config):
    from datadog_sync.constants import Command, Origin
    from datadog_sync.model.metric_percentiles import MetricPercentiles
    from datadog_sync.utils.configuration import _ID_FILE_IMPORT_SUPPORTED_TYPES, build_config
    from datadog_sync.utils.storage._base_storage import StorageData
    from datadog_sync.utils.storage.local_file import LocalFile

    resource_type = "metric_percentiles"
    assert resource_type not in _ID_FILE_IMPORT_SUPPORTED_TYPES
    ids = ["metric.a", "metric.b", "metric.missing"]
    data = StorageData()
    model = MetricPercentiles(mock_config)
    for metric in ("metric.a", "metric.b", "metric.unrelated"):
        key, body = asyncio.run(model.import_resource(resource={"metric_name": metric, "include_percentiles": True}))
        assert key == metric
        data.source[resource_type][key] = body
        data.destination[resource_type][key] = {**body, "include_percentiles": False}
    src, dst = tmp_path / "source", tmp_path / "destination"
    backend = LocalFile(str(src), str(dst), resource_per_file=True)
    backend.put(Origin.ALL, data)
    unrelated_before = {base: (base / "metric_percentiles.metric.unrelated.json").read_bytes() for base in (src, dst)}
    payload = _write_payload(tmp_path, {resource_type: ids, "monitors": ["outside-scope"]})

    with patch.object(LocalFile, "get_single", autospec=True, side_effect=LocalFile.get_single) as single, patch.object(
        LocalFile, "get", side_effect=AssertionError("must not load full state")
    ), patch.object(LocalFile, "delete") as delete, patch("builtins.open", wraps=open) as file_io:
        cfg = build_config(
            Command.SYNC,
            resources=resource_type,
            resource_per_file=True,
            minimize_reads=True,
            id_file=str(payload),
            source_resources_path=str(src),
            destination_resources_path=str(dst),
            cleanup="false",
        )
        assert cfg.state._exact_ids == {resource_type: ids}
        assert set(cfg.state.source[resource_type]) == {"metric.a", "metric.b"}
        assert set(cfg.state.destination[resource_type]) == {"metric.a", "metric.b"}
        cfg.state.dump_state()

    assert [(c.args[1], c.args[2]) for c in single.call_args_list] == [(resource_type, metric) for metric in ids]
    written = {Path(c.args[0]) for c in file_io.call_args_list if len(c.args) > 1 and "w" in c.args[1]}
    assert written == {base / f"metric_percentiles.{metric}.json" for base in (src, dst) for metric in ids[:2]}
    delete.assert_not_called()
    assert all(
        (base / "metric_percentiles.metric.unrelated.json").read_bytes() == body
        for base, body in unrelated_before.items()
    )


def test_logs_restriction_queries_id_file_scopes_state_load_and_dump(tmp_path, mock_config):
    from datadog_sync.constants import Command, Origin
    from datadog_sync.model.logs_restriction_queries import LogsRestrictionQueries
    from datadog_sync.utils.configuration import _ID_FILE_IMPORT_SUPPORTED_TYPES, build_config
    from datadog_sync.utils.storage._base_storage import StorageData
    from datadog_sync.utils.storage.local_file import LocalFile

    resource_type = "logs_restriction_queries"
    assert resource_type not in _ID_FILE_IMPORT_SUPPORTED_TYPES
    ids = ["query-a", "query-b", "query-missing"]
    data = StorageData()
    model = LogsRestrictionQueries(mock_config)
    for query_id in ("query-a", "query-b", "query-unrelated"):
        mock_config.source_client.get = AsyncMock(return_value={"data": {"id": query_id}})
        key, body = asyncio.run(model.import_resource(resource={"id": query_id}))
        assert key == query_id
        data.source[resource_type][key] = body
        data.destination[resource_type][key] = {"data": {"id": f"destination-{query_id}"}}
    src, dst = tmp_path / "source", tmp_path / "destination"
    backend = LocalFile(str(src), str(dst), resource_per_file=True)
    backend.put(Origin.ALL, data)
    unrelated_before = {
        base: (base / "logs_restriction_queries.query-unrelated.json").read_bytes() for base in (src, dst)
    }
    payload = _write_payload(tmp_path, {resource_type: ids, "monitors": ["outside-scope"]})

    with patch.object(LocalFile, "get_single", autospec=True, side_effect=LocalFile.get_single) as single, patch.object(
        LocalFile, "get", side_effect=AssertionError("must not load full state")
    ), patch.object(LocalFile, "delete") as delete, patch("builtins.open", wraps=open) as file_io:
        cfg = build_config(
            Command.SYNC,
            resources=resource_type,
            resource_per_file=True,
            minimize_reads=True,
            id_file=str(payload),
            source_resources_path=str(src),
            destination_resources_path=str(dst),
            cleanup="false",
        )
        assert cfg.state._exact_ids == {resource_type: ids}
        assert set(cfg.state.source[resource_type]) == {"query-a", "query-b"}
        assert set(cfg.state.destination[resource_type]) == {"query-a", "query-b"}
        cfg.state.dump_state()

    assert [(c.args[1], c.args[2]) for c in single.call_args_list] == [(resource_type, query_id) for query_id in ids]
    written = {Path(c.args[0]) for c in file_io.call_args_list if len(c.args) > 1 and "w" in c.args[1]}
    assert written == {
        base / f"logs_restriction_queries.{query_id}.json" for base in (src, dst) for query_id in ids[:2]
    }
    delete.assert_not_called()
    assert all(
        (base / "logs_restriction_queries.query-unrelated.json").read_bytes() == body
        for base, body in unrelated_before.items()
    )


def test_logs_indexes_id_file_scopes_state_load_and_dump(tmp_path, mock_config):
    from datadog_sync.constants import Command, Origin
    from datadog_sync.model.logs_indexes import LogsIndexes
    from datadog_sync.utils.configuration import _ID_FILE_IMPORT_SUPPORTED_TYPES, build_config
    from datadog_sync.utils.storage._base_storage import StorageData
    from datadog_sync.utils.storage.local_file import LocalFile

    resource_type = "logs_indexes"
    assert resource_type not in _ID_FILE_IMPORT_SUPPORTED_TYPES
    ids = ["index-a", "index-b", "index-missing"]
    data = StorageData()
    model = LogsIndexes(mock_config)
    for name in ("index-a", "index-b", "index-unrelated"):
        key, body = asyncio.run(model.import_resource(resource={"name": name, "daily_limit": 10}))
        assert key == name
        data.source[resource_type][key] = body
        data.destination[resource_type][key] = {**body, "daily_limit": 20}
    src, dst = tmp_path / "source", tmp_path / "destination"
    backend = LocalFile(str(src), str(dst), resource_per_file=True)
    backend.put(Origin.ALL, data)
    unrelated_before = {base: (base / "logs_indexes.index-unrelated.json").read_bytes() for base in (src, dst)}
    payload = _write_payload(tmp_path, {resource_type: ids, "monitors": ["outside-scope"]})

    with patch.object(LocalFile, "get_single", autospec=True, side_effect=LocalFile.get_single) as single, patch.object(
        LocalFile, "get", side_effect=AssertionError("must not load full state")
    ), patch.object(LocalFile, "delete") as delete, patch("builtins.open", wraps=open) as file_io:
        cfg = build_config(
            Command.SYNC,
            resources=resource_type,
            resource_per_file=True,
            minimize_reads=True,
            id_file=str(payload),
            source_resources_path=str(src),
            destination_resources_path=str(dst),
            cleanup="false",
        )
        assert cfg.state._exact_ids == {resource_type: ids}
        assert set(cfg.state.source[resource_type]) == {"index-a", "index-b"}
        assert set(cfg.state.destination[resource_type]) == {"index-a", "index-b"}
        cfg.state.dump_state()

    assert [(c.args[1], c.args[2]) for c in single.call_args_list] == [(resource_type, name) for name in ids]
    written = {Path(c.args[0]) for c in file_io.call_args_list if len(c.args) > 1 and "w" in c.args[1]}
    assert written == {base / f"logs_indexes.{name}.json" for base in (src, dst) for name in ids[:2]}
    delete.assert_not_called()
    assert all(
        (base / "logs_indexes.index-unrelated.json").read_bytes() == body for base, body in unrelated_before.items()
    )


@pytest.mark.parametrize("storage_type", ["local", "gcs"])
def test_synthetics_tests_id_file_scopes_state_load_and_dump(tmp_path, storage_type):
    from datadog_sync.constants import Command, Origin
    from datadog_sync.utils.configuration import _ID_FILE_IMPORT_SUPPORTED_TYPES, build_config
    from datadog_sync.utils.storage._base_storage import StorageData
    from datadog_sync.utils.storage.gcs_bucket import GCSBucket
    from datadog_sync.utils.storage.local_file import LocalFile

    resource_type = "synthetics_tests"
    state_key = "abc-def-ghi#123"
    assert resource_type not in _ID_FILE_IMPORT_SUPPORTED_TYPES
    data = StorageData()
    for key in (state_key, "jkl-mno-pqr#456"):
        data.source[resource_type][key] = {"public_id": key.split("#")[0], "monitor_id": int(key.split("#")[1])}
        data.destination[resource_type][key] = {"public_id": "dst-abc-def", "monitor_id": 789}
    src, dst = str(tmp_path / "source"), str(tmp_path / "destination")
    payload = _write_payload(tmp_path, {resource_type: [state_key]})
    blobs = {}
    if storage_type == "local":
        backend = LocalFile(src, dst, resource_per_file=True)
    else:
        with patch("datadog_sync.utils.storage.gcs_bucket.gcs_storage.Client") as client:
            backend = GCSBucket(src, dst, resource_per_file=True, config={"gcs_bucket_name": "test-bucket"})
        for origin, base in ((Origin.SOURCE, src), (Origin.DESTINATION, dst)):
            for key, body in getattr(data, origin.value)[resource_type].items():
                blob = Mock()
                blob.download_as_text.return_value = json.dumps({key: body})
                blobs[f"{base}/{resource_type}.{key}.json"] = blob
        client.return_value.bucket.return_value.blob.side_effect = blobs.__getitem__
    backend.put(Origin.ALL, data)
    for blob in blobs.values():
        blob.reset_mock()
    if storage_type == "gcs":
        backend.bucket.blob.reset_mock()

    with patch("datadog_sync.utils.state.build_storage_backend", return_value=backend), patch.object(
        backend, "get", side_effect=AssertionError("must not load full state")
    ), patch.object(backend, "get_single", wraps=backend.get_single) as single, patch.object(
        backend, "put", wraps=backend.put
    ) as put, patch.object(
        backend, "list_filenames", side_effect=AssertionError("must not list state")
    ), patch(
        "datadog_sync.utils.state.log.info"
    ) as timing, patch(
        "builtins.open", wraps=open
    ) as file_io:
        cfg = build_config(
            Command.SYNC,
            resources=resource_type,
            resource_per_file=True,
            minimize_reads=True,
            filter=("Type=synthetics_tests;Name=public_id;Value=abc-def-ghi;Operator=ExactMatch",),
            id_file=str(payload),
            source_resources_path=src,
            destination_resources_path=dst,
            cleanup="false",
        )
        assert cfg.state._exact_ids == {resource_type: [state_key]}
        assert cfg.state._resource_types is None
        assert cfg.state.source[resource_type] == {state_key: data.source[resource_type][state_key]}
        assert cfg.state.destination[resource_type] == {state_key: data.destination[resource_type][state_key]}
        assert any("phase=load_state" in c.args[0] and c.args[2] == "id_targeted" for c in timing.call_args_list)
        cfg.state.dump_state()

    single.assert_called_once_with(resource_type, state_key)
    put.assert_called_once_with(Origin.ALL, cfg.state._data)
    expected = {f"{base}/{resource_type}.{state_key}.json" for base in (src, dst)}
    if storage_type == "local":
        assert {c.args[0] for c in file_io.call_args_list if len(c.args) > 1 and "w" in c.args[1]} == expected
    else:
        assert {c.args[0] for c in backend.bucket.blob.call_args_list} == expected
        for key, blob in blobs.items():
            assert blob.download_as_text.call_count == (1 if key in expected else 0)
            assert blob.upload_from_string.call_count == (1 if key in expected else 0)
        backend.bucket.list_blobs.assert_not_called()


def test_synthetics_tests_public_id_filter_without_id_file_keeps_type_scoped_load(tmp_path):
    from datadog_sync.constants import Command, Origin
    from datadog_sync.utils.configuration import build_config
    from datadog_sync.utils.storage._base_storage import StorageData
    from datadog_sync.utils.storage.local_file import LocalFile

    resource_type = "synthetics_tests"
    data = StorageData()
    for key in ("abc-def-ghi#123", "jkl-mno-pqr#456"):
        data.source[resource_type][key] = {"public_id": key.split("#")[0]}
        data.destination[resource_type][key] = {"public_id": "dst-abc-def"}
    backend = LocalFile(str(tmp_path / "source"), str(tmp_path / "destination"), resource_per_file=True)
    backend.put(Origin.ALL, data)

    with patch("datadog_sync.utils.state.build_storage_backend", return_value=backend), patch.object(
        backend, "get", wraps=backend.get
    ) as bulk, patch.object(backend, "get_single") as single, patch("datadog_sync.utils.state.log.info") as timing:
        cfg = build_config(
            Command.SYNC,
            resources=resource_type,
            resource_per_file=True,
            minimize_reads=True,
            filter=("Type=synthetics_tests;Name=public_id;Value=abc-def-ghi;Operator=ExactMatch",),
            cleanup="false",
        )

    assert cfg.state._exact_ids is None
    assert cfg.state._resource_types == [resource_type]
    assert cfg.state.source[resource_type] == data.source[resource_type]
    assert cfg.state.destination[resource_type] == data.destination[resource_type]
    bulk.assert_called_once_with(Origin.ALL, resource_types=[resource_type])
    single.assert_not_called()
    assert any("phase=load_state" in c.args[0] and c.args[2] == "type_scoped" for c in timing.call_args_list)


def test_logs_indexes_api_mapping_reconciles_with_scoped_state(tmp_path):
    from datadog_sync.constants import Command
    from datadog_sync.utils.configuration import build_config

    cfg = build_config(
        Command.SYNC,
        resources="logs_indexes",
        resource_per_file=True,
        minimize_reads=True,
        id_file=str(_write_payload(tmp_path, {"logs_indexes": ["index-a"]})),
        source_resources_path=str(tmp_path / "source"),
        destination_resources_path=str(tmp_path / "destination"),
        cleanup="false",
    )
    model = cfg.resources["logs_indexes"]
    cfg.destination_client.get = AsyncMock(return_value={"indexes": [{"name": "index-a", "daily_limit": 10}]})
    cfg.destination_client.put = AsyncMock(return_value={"name": "index-a", "daily_limit": 20})
    cfg.destination_client.post = AsyncMock(side_effect=AssertionError("must reconcile existing index"))
    with patch.object(
        cfg.state,
        "ensure_resource_type_loaded",
        side_effect=AssertionError("must not bulk-load state"),
    ):
        assert cfg.state.destination["logs_indexes"] == {}
        asyncio.run(model.map_existing_resources())
        key, body = asyncio.run(model.create_resource("index-a", {"name": "index-a", "daily_limit": 20}))
    cfg.destination_client.get.assert_awaited_once_with("/api/v1/logs/config/indexes")
    cfg.destination_client.put.assert_awaited_once_with("/api/v1/logs/config/indexes/index-a", {"daily_limit": 20})
    cfg.destination_client.post.assert_not_awaited()
    assert key == "index-a"
    assert body == cfg.state.destination["logs_indexes"]["index-a"] == {"name": "index-a", "daily_limit": 20}


def _batch_user(index, *, destination=False):
    handle = f"fixture-{index}@example.invalid"
    return {
        "id": f"destination-{index}" if destination else f"user-{index}",
        "type": "users",
        "attributes": {
            "handle": handle,
            "email": handle,
            "name": "Before" if destination and index != 5 else "After",
            "disabled": False,
            "status": "Inactive" if index == 3 else "Active",
        },
        "relationships": {
            "roles": {"data": [{"id": "destination-role" if destination else "batch-role", "type": "roles"}]}
        },
    }


def test_users_batch_cli_state_and_apply_parity(tmp_path, monkeypatch):
    """Run real sync/filter/dependency/apply/storage paths; only API transport is fake."""
    from click.testing import CliRunner

    from datadog_sync.cli import cli
    from datadog_sync.constants import Origin
    from datadog_sync.utils.custom_client import CustomClient
    from datadog_sync.utils.state import State
    from datadog_sync.utils.storage._base_storage import StorageData
    from datadog_sync.utils.storage.local_file import LocalFile

    ids = [f"user-{i}" for i in range(100)]
    data = StorageData()
    data.source["users"] = {f"user-{i}": _batch_user(i) for i in range(1, 102)}  # user-0's source is missing
    data.destination["users"] = {f"user-{i}": _batch_user(i, destination=True) for i in range(102) if i not in (1, 2)}
    data.source["users"]["user-4"]["relationships"]["roles"]["data"][0]["id"] = "missing-role"
    data.source["users"]["user-3"]["relationships"]["roles"]["data"][0]["id"] = "inactive-role"
    for role in ("batch-role", "unrelated-role"):
        data.source["roles"][role] = {"id": role, "type": "roles"}
        data.destination["roles"][role] = {"id": "destination-role", "type": "roles"}

    monkeypatch.setattr(CustomClient, "_init_session", AsyncMock())
    monkeypatch.setattr(CustomClient, "_end_session", AsyncMock())
    # Fail closed on any unexpected transport rather than reaching a live endpoint.
    monkeypatch.setattr(CustomClient, "get", AsyncMock(side_effect=AssertionError("unexpected GET")))
    monkeypatch.setattr(CustomClient, "delete", AsyncMock(side_effect=AssertionError("unexpected DELETE")))
    runs = []
    for targeted in (False, True):
        root = tmp_path / ("targeted" if targeted else "type-scoped")
        root.mkdir()
        src, dst = root / "source", root / "destination"
        backend = LocalFile(str(src), str(dst), resource_per_file=True)
        backend.put(Origin.ALL, deepcopy(data))
        unrelated_before = {
            p: p.read_bytes()
            for base in (src, dst)
            for p in base.glob("*.json")
            if p.name.startswith(("users.user-100.", "users.user-101.", "roles.unrelated-role."))
        }
        api_users = {f"destination-{i}": _batch_user(i, destination=True) for i in range(102) if i != 1}
        writes = []

        async def post(path, body):
            assert path == "/api/v2/users"
            user = deepcopy(body["data"])
            index = int(user["attributes"]["email"].split("@")[0].removeprefix("fixture-"))
            assert index == 1, "existing destination handle must not create a duplicate"
            user["id"] = f"destination-{index}"
            writes.append(("create", user["id"], deepcopy(body)))
            api_users[user["id"]] = user
            return {"data": deepcopy(user)}

        async def patch_user(path, body):
            user_id = path.removeprefix("/api/v2/users/")
            user = api_users[user_id]
            user["attributes"].update(body["data"]["attributes"])
            writes.append(("update", user_id, deepcopy(body)))
            return {"data": deepcopy(user)}

        def paginate(_client, _method):
            async def request(path, **kwargs):
                assert path in ("/api/v2/users", "/api/v2/roles")
                return deepcopy(list(api_users.values())) if path.endswith("users") else []

            return request

        monkeypatch.setattr(CustomClient, "post", AsyncMock(side_effect=post))
        monkeypatch.setattr(CustomClient, "patch", AsyncMock(side_effect=patch_user))
        monkeypatch.setattr(CustomClient, "paginated_request", paginate)
        loaded = []
        original_load = State.load_state

        def load(state, *args, **kwargs):
            original_load(state, *args, **kwargs)
            loaded.append((state, set(state.source["users"])))

        args = [
            "--json",
            "sync",
            "--resources=users",
            "--resource-per-file",
            "--minimize-reads",
            "--filter-operator=AND",
            "--filter",
            f"Type=users;Name=id;Value=({'|'.join(ids)});Operator=ExactMatch",
            "--filter",
            "Type=users;Name=attributes.status;Value=Active;Operator=ExactMatch",
            "--source-resources-path",
            str(src),
            "--destination-resources-path",
            str(dst),
            "--no-validate",
            "--no-verify-ddr-status",
            "--no-send-metrics",
            "--no-create-global-downtime",
        ]
        if targeted:
            # Disjoint types must not widen the users load.
            args += ["--id-file", str(_write_payload(root, {"users": ids, "monitors": ["not-in-scope"]}))]
        with patch.object(State, "load_state", load), patch.object(
            LocalFile, "get_single", autospec=True, side_effect=LocalFile.get_single
        ) as single, patch.object(LocalFile, "get", autospec=True, side_effect=LocalFile.get) as bulk, patch.object(
            LocalFile, "delete"
        ) as delete, patch(
            "builtins.open", wraps=open
        ) as file_io:
            result = CliRunner().invoke(cli, args)
        # Existing CLI behavior: a missing-role error fails the invocation,
        # while unrelated users still complete and state is persisted.
        assert result.exit_code == 1, result.output + str(result.exception)
        state, initially_loaded = loaded[0]
        events = [json.loads(line) for line in result.output.splitlines()]
        outcomes = {e["id"]: e for e in events if e.get("type") == "outcome" and e.get("id") in ids}
        assert len(outcomes) == 99  # missing source is not applied, even with destination state
        assert outcomes["user-3"]["status"] == "filtered"
        assert outcomes["user-4"]["status"] == "skipped"
        assert outcomes["user-4"]["failure_class"] == "connection_error"
        assert outcomes["user-5"]["status"] == "skipped"
        assert sum(e["status"] == "success" for e in outcomes.values()) == 96
        assert len(writes) == 96
        assert {uid for _, uid, _ in writes} == {f"destination-{i}" for i in (1, 2, *range(6, 100))}
        assert set(state.source["roles"]) == {"batch-role"}
        assert set(state.destination["roles"]) == {"batch-role"}
        assert {(c.args[1], c.args[2]) for c in single.call_args_list if c.args[1] == "roles"} == {
            ("roles", "batch-role"),
            ("roles", "missing-role"),
        }
        delete.assert_not_called()
        assert "prune_status=gated_no_authoritative" in result.output
        if targeted:
            assert state._exact_ids == {"users": ids}
            assert initially_loaded == set(ids) - {"user-0"}
            assert "strategy=id_targeted" in result.output
            bulk.assert_not_called()
            assert single.call_count == 102  # 100 users + two lazy role lookups (two origins each)
            written_paths = {Path(c.args[0]) for c in file_io.call_args_list if len(c.args) > 1 and "w" in c.args[1]}
            expected_paths = {src / f"users.{uid}.json" for uid in ids if uid != "user-0"}
            expected_paths |= {dst / f"users.{uid}.json" for uid in ids}
            expected_paths |= {src / "roles.batch-role.json", dst / "roles.batch-role.json"}
            assert written_paths == expected_paths
            assert all(p.read_bytes() == content for p, content in unrelated_before.items())
        else:
            assert state._exact_ids is None
            assert "strategy=type_scoped" in result.output
            assert len(initially_loaded) == 101
        persisted = backend.get(Origin.ALL)
        runs.append((outcomes, sorted(writes), {uid: persisted.destination["users"][uid] for uid in ids}))
    assert runs[0] == runs[1]  # identical batch outcomes, API diffs/payloads, and persisted user mappings
