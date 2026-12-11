# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.
import hashlib
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from datadog_sync.constants import LOGGER_NAME, Origin, RESOURCE_PER_FILE
from datadog_sync.utils.storage._base_storage import (
    BaseStorage,
    StorageData,
    build_storage_backend,
)
from datadog_sync.utils.storage.storage_types import StorageType

log = logging.getLogger(LOGGER_NAME)


class State:
    @property
    def blob_storage(self) -> BaseStorage:
        return self._storage

    def __init__(self, type_: StorageType = StorageType.LOCAL_FILE, **kwargs: object) -> None:
        init_start = time.perf_counter()
        self._resource_types = kwargs.get("resource_types", None)  # type-scoped loading
        self._exact_ids = kwargs.get("exact_ids", None)  # ID-targeted loading
        self._minimize_reads = self._resource_types is not None or self._exact_ids is not None
        self._ensure_attempted: set = set()  # tracks IDs attempted by ensure_resource_loaded
        self._bulk_loaded_types: Set[Tuple[Origin, str]] = set()
        self._synthetics_test_keys: Dict[Origin, Optional[List[str]]] = {}
        self._bulk_loaded_fingerprints: Dict[Tuple[Origin, str], Dict[str, bytes]] = {}
        self._authoritative_source_types: Set[str] = set()
        resource_per_file = kwargs.get(RESOURCE_PER_FILE, False)
        self._storage: BaseStorage = build_storage_backend(type_, **kwargs)
        self._data: StorageData = StorageData()
        self.load_state()
        log.info(
            "sync-cli-timing phase=state_init storage_type=%s resource_per_file=%s minimize_reads=%s wall_ms=%d",
            type_.name,
            resource_per_file,
            self._minimize_reads,
            int((time.perf_counter() - init_start) * 1000),
        )

    @property
    def source(self):
        return self._data.source

    @property
    def destination(self):
        return self._data.destination

    def mark_source_authoritative(self, resource_types: List[str]) -> None:
        """Mark source resource types as complete enough to drive stale-file pruning."""
        self._authoritative_source_types.update(resource_types)

    def clear_source_authoritative(self, resource_types: List[str]) -> None:
        """Clear authoritative-source markers before reloading or re-importing source data."""
        for resource_type in resource_types:
            self._authoritative_source_types.discard(resource_type)

    def load_state(self, origin: Origin = Origin.ALL) -> None:
        load_start = time.perf_counter()
        self._authoritative_source_types.clear()
        if self._exact_ids is not None:
            # ID-targeted: fetch only specified resources by constructing keys directly
            strategy = "id_targeted"
            self._data = self._storage.get_by_ids(origin, self._exact_ids)
        else:
            # Type-scoped (resource_types set) or full load (resource_types=None)
            strategy = "type_scoped" if self._resource_types is not None else "full"
            self._data = self._storage.get(origin, resource_types=self._resource_types)
        log.info(
            "sync-cli-timing phase=load_state origin=%s strategy=%s wall_ms=%d",
            origin.value,
            strategy,
            int((time.perf_counter() - load_start) * 1000),
        )

    def set_source(self, resource_type: str, _id: str, resource: Dict[str, Any]) -> None:
        """Append/overwrite one resource in the in-memory source state.

        Provided to satisfy the SourceStateWriter protocol so import-path code
        can be written against the protocol and work with either State or
        ImportState. State's implementation mutates the underlying dict;
        ImportState's implementation does the same on an unloaded data store.

        Intended for the import command path only. Sync/diffs/migrate code
        continues to read and write `self.source[type][_id]` directly via the
        property accessors. This method is not a sync-path API and adding new
        sync-path callers is discouraged; the existing direct dict access is
        the established pattern for those code paths.
        """
        self._data.source[resource_type][_id] = resource

    def clear_source_type(self, resource_type: str) -> None:
        """Clear the in-memory source dict for one resource type.

        Provided to satisfy the SourceStateWriter protocol; see set_source for
        intent. Intended for the import command path only.
        """
        self._data.source[resource_type].clear()

    def synthetics_test_keys(self, origin: Origin) -> List[str]:
        """List lookup keys without fetching every synthetics test's value."""
        resource_type = "synthetics_tests"
        if self._minimize_reads:
            if self._storage.resource_per_file:
                if origin not in self._synthetics_test_keys:
                    try:
                        filenames = self._storage.list_filenames(origin, resource_type)
                    except NotImplementedError:
                        self._synthetics_test_keys[origin] = None
                    else:
                        # Public IDs, '#' and monitor IDs are unchanged by filename sanitization.
                        self._synthetics_test_keys[origin] = sorted(
                            name[len(resource_type) + 1:-5] for name in filenames
                        )
                keys = self._synthetics_test_keys[origin]
                if keys is not None:
                    return list(dict.fromkeys([*getattr(self._data, origin.value).get(resource_type, {}), *keys]))
            self.ensure_resource_type_loaded(resource_type, origin=origin)
        return list(getattr(self._data, origin.value).get(resource_type, {}))

    def ensure_resource_type_loaded(self, resource_type: str, origin: Origin = Origin.ALL) -> None:
        """Bulk-load a type for full-scan lookups, once per requested origin.

        No-op outside minimize-reads mode. Insert-if-absent preserves run-local
        edits. Mark origins before loading to avoid repeated storage failures.
        Fully synchronous, so concurrent asyncio workers cannot interleave loads.
        """
        if not self._minimize_reads:
            return
        if not self._storage.resource_per_file:
            origin = Origin.ALL
        origins = [
            o for o in (Origin.SOURCE, Origin.DESTINATION)
            if origin in (o, Origin.ALL) and (o, resource_type) not in self._bulk_loaded_types
        ]
        if not origins:
            return
        self._bulk_loaded_types.update((o, resource_type) for o in origins)
        load_origin = Origin.ALL if len(origins) == 2 else origins[0]
        log.debug("minimize-reads: bulk-loading %s origin=%s for full-scan lookups", resource_type, load_origin.value)
        data = self._storage.get(load_origin, resource_types=[resource_type])
        for o in origins:
            loaded = getattr(data, o.value).get(resource_type, {})
            for key, val in loaded.items():
                entries = getattr(self._data, o.value)[resource_type]
                if key not in entries:
                    entries[key] = val
                    if self._storage.resource_per_file:
                        # Serialized snapshots detect nested in-place edits, unlike object identity.
                        self._bulk_loaded_fingerprints.setdefault((o, resource_type), {})[key] = hashlib.blake2b(
                            json.dumps(val, sort_keys=True).encode(), digest_size=16
                        ).digest()
        # A one-origin load must not suppress a later lazy load of the other side.
        if all((o, resource_type) in self._bulk_loaded_types for o in (Origin.SOURCE, Origin.DESTINATION)):
            for side in (self.source, self.destination):
                self._ensure_attempted.update((resource_type, key) for key in side.get(resource_type, {}))

    def ensure_resource_loaded(self, resource_type: str, resource_id: str) -> None:
        """Lazily load source+destination state for one dependency resource.

        Called from _resource_connections() in resources_handler.py when a
        cross-type dependency is encountered that may not be in the initial
        (scoped) load. Loads both source and destination state so that
        connect_id() in _apply_resource_cb() can remap IDs correctly.

        Note: requires resource_per_file=True in the storage backend.
        get_single constructs per-resource filenames; monolithic layout
        will silently return (None, None) for every dependency.

        Contract:
        - Idempotent: no-op if (resource_type, resource_id) already attempted
        - No-op when not in minimize-reads mode (_minimize_reads=False)
        - Appends to state: never replaces existing entries
        - Missing file: (None, None) → resource stays absent (correct behavior)
        - asyncio-safe: fully synchronous, no await points
        """
        if not self._minimize_reads:
            return
        key = (resource_type, resource_id)
        if key in self._ensure_attempted:
            return
        self._ensure_attempted.add(key)
        log.debug(f"minimize-reads: lazy-loading dep {resource_type}.{resource_id}")
        src, dst = self._storage.get_single(resource_type, resource_id)
        if src is not None:
            self._data.source[resource_type].setdefault(resource_id, src)
        if dst is not None:
            self._data.destination[resource_type].setdefault(resource_id, dst)

    def reload_destination(self, resource_types: List[str]) -> Dict[str, int]:
        """Re-read destination-side blobs from storage for the given types.

        Motivating case: managed-sync (the wrapper that invokes sync-cli
        once per resource type as separate processes) can produce a race
        where an earlier process writes destination blobs to storage AFTER
        a later process already loaded ``state.destination`` at startup.
        The later process's in-memory view is stale and its
        ``connect_resources`` fails on dependency ids that ARE on disk but
        not in memory.

        This method refreshes the in-memory ``state.destination`` for the
        given types by re-reading from storage. Insert-if-absent semantics:
        entries already in memory (including writes from this run) are
        never overwritten — only newly-appeared blobs are picked up. This
        is intentional and not mtime-aware: a storage entry with a newer
        mtime than an in-memory entry is discarded, not merged. Safe to
        call from concurrent workers because the append pattern matches
        ``ensure_resource_type_loaded``.

        Populates ``_ensure_attempted`` for newly-loaded keys so downstream
        ``ensure_resource_loaded`` calls no-op instead of re-fetching, matching
        the invariant maintained by ``ensure_resource_type_loaded``.

        Returns a dict mapping resource_type -> count of NEWLY loaded
        destination entries, so callers can log the refresh outcome.

        Callers should gate this on an explicit opt-in flag (the refresh
        cost is proportional to blob count for those types, and running it
        on every apply is wasteful when there is no wrapper-orchestration
        race to worry about).
        """
        added: Dict[str, int] = {}
        if not resource_types:
            return added
        # Dedup while preserving order: duplicate types would otherwise
        # produce a second pass finding every key already present, overwriting
        # added[rt] with 0.
        unique_types = list(dict.fromkeys(resource_types))
        refreshed = self._storage.get(Origin.DESTINATION, resource_types=unique_types)
        for rt in unique_types:
            dst_loaded = refreshed.destination.get(rt, {})
            n_new = 0
            for key, val in dst_loaded.items():
                if key not in self._data.destination[rt]:
                    self._data.destination[rt][key] = val
                    n_new += 1
                # Populate _ensure_attempted for every dst key (new or pre-existing)
                # so a later ensure_resource_loaded(rt, key) is a no-op instead of
                # re-fetching via storage.get_single. Mirrors ensure_resource_type_loaded.
                self._ensure_attempted.add((rt, key))
            added[rt] = n_new
        return added

    def dump_state(self, origin: Origin = Origin.ALL) -> None:
        dump_start = time.perf_counter()
        data = self._data
        # Monolithic files must retain every entry when a type is rewritten.
        if self._minimize_reads and self._storage.resource_per_file and self._bulk_loaded_fingerprints:
            data = StorageData()
            for o in (Origin.SOURCE, Origin.DESTINATION):
                for resource_type, entries in getattr(self._data, o.value).items():
                    fingerprints = self._bulk_loaded_fingerprints.get((o, resource_type), {})
                    if not fingerprints:
                        getattr(data, o.value)[resource_type] = entries
                        continue
                    # Once changed or removed, an entry must stay writable even if later restored.
                    for key, fingerprint in list(fingerprints.items()):
                        try:
                            unchanged = key in entries and hashlib.blake2b(
                                json.dumps(entries[key], sort_keys=True).encode(), digest_size=16
                            ).digest() == fingerprint
                        except (TypeError, ValueError):
                            unchanged = False
                        if not unchanged:
                            del fingerprints[key]
                    # Check the full keyset before filtering out potential collision partners.
                    skip_ids = BaseStorage._check_id_collisions(entries, resource_type)
                    getattr(data, o.value)[resource_type] = {
                        key: val for key, val in entries.items() if key not in skip_ids and key not in fingerprints
                    }
        self._storage.put(origin, data)
        # Prune against the full in-memory source, not the filtered write view.
        pruned = self._prune_stale_files_after_put(origin)
        log.info(
            "sync-cli-timing phase=dump_state origin=%s prune_status=%s "
            "pruned_source=%d pruned_destination=%d wall_ms=%d",
            origin.value,
            pruned.get("status", "ok"),
            pruned.get(Origin.SOURCE, 0),
            pruned.get(Origin.DESTINATION, 0),
            int((time.perf_counter() - dump_start) * 1000),
        )

    def _prune_stale_files_after_put(self, origin: Origin) -> Dict[Any, Any]:
        """Delete per-resource cache files whose IDs are no longer in-memory.

        Restores what the legacy monolithic-cache layout achieved incidentally:
        a source ID that drops between two ``dump_state`` calls leaves no
        stale cache file behind. Under ``--resource-per-file`` the write path
        only writes files for currently-live IDs, so without this step stale
        files accumulate and get re-read as authoritative source content on
        the next ``load_state`` — see prune subcommand and its docstrings for
        the pre-existing manual escape hatch this makes automatic.

        Gate discipline: only prunes types marked authoritative via
        ``mark_source_authoritative``. Callers that write partial or
        filtered state (e.g. mid-run intermediate saves, ``--minimize-reads``
        type-scoped loads, ``--id-file`` targeted paths) do not mark
        authoritative for the scoped types, so this method silently no-ops
        for them and cannot over-prune.

        Destination-side pruning uses the same source-ID-keyed filename
        convention (state.py:275-277: "Destination state files are keyed by
        source IDs") and the same authoritative-source guard, so a source ID
        that dropped after a successful destination API DELETE + in-memory
        pop is cleaned from both sides on the same dump.

        Only active under ``--resource-per-file``. Legacy monolithic mode is
        naturally self-cleaning and needs no change.

        Kill switch: set ``DD_SYNC_CLI_DISABLE_DUMP_PRUNE=1`` in the
        environment to disable the new behavior at runtime without a code
        revert. Intended as an emergency escape hatch; not for routine use.

        Returns a dict with per-origin file-delete counts and a ``status``
        string that discriminates why prune returned zero (``ok``,
        ``gated_kill_switch``, ``gated_legacy_layout``,
        ``gated_no_authoritative``, ``no_stale``, ``compute_error``,
        ``delete_error``). Never raises: a best-effort cleanup; per-file
        failures are surfaced via ``delete_many`` return values and logged
        at DEBUG in ``delete_stale_files``.
        """
        result: Dict[Any, Any] = {Origin.SOURCE: 0, Origin.DESTINATION: 0, "status": "ok"}
        if os.environ.get("DD_SYNC_CLI_DISABLE_DUMP_PRUNE"):
            result["status"] = "gated_kill_switch"
            return result
        if not getattr(self._storage, "resource_per_file", False):
            result["status"] = "gated_legacy_layout"
            return result
        if not self._authoritative_source_types:
            result["status"] = "gated_no_authoritative"
            return result

        # Only prune origins that were actually written on this call.
        target_origins: List[Origin] = []
        if origin in (Origin.SOURCE, Origin.ALL):
            target_origins.append(Origin.SOURCE)
        if origin in (Origin.DESTINATION, Origin.ALL):
            target_origins.append(Origin.DESTINATION)
        if not target_origins:
            result["status"] = "no_stale"
            return result

        types = sorted(self._authoritative_source_types)
        try:
            stale = self.compute_stale_files(target_origins, types)
        except ValueError as e:
            # Race with concurrent authoritative-clear or missing source
            # state: skip pruning this cycle rather than raising into
            # dump_state's happy path. Next dump will retry. Log at WARNING
            # so a genuine invariant break (per compute_stale_files docstring)
            # is visible to operators rather than silently swallowed.
            log.warning("dump_state prune skipped due to compute_stale_files: %s", e)
            result["status"] = "compute_error"
            return result
        if not any(stale.values()):
            result["status"] = "no_stale"
            return result

        try:
            counts = self.delete_stale_files(stale)
        except Exception as e:
            # Backend errors during delete (transient GCS/S3 blip, permission
            # change mid-run) must not abort dump_state's happy path — the
            # write has already succeeded and callers rely on returning.
            # Stale files remain on disk; next dump_state retries.
            log.warning("dump_state prune failed during delete_stale_files: %s", e)
            result["status"] = "delete_error"
            return result
        for (o, _rt), (ok, _fail) in counts.items():
            result[o] = result.get(o, 0) + ok
        return result

    def get_all_resources(self, resources_types: List[str]) -> Dict[Tuple[str, str], Any]:
        """Returns all resources of the given types.

        Args:
            resources_types (List[str]): List of resource types.

        Returns:
            Dict[Tuple[str, str], Any]: Mapping of all resources.
            Key is a tuple of resource_type and resource id.
        """
        all_resources = {}

        for resource_type in resources_types:
            for _id, r in self._data.source[resource_type].items():
                all_resources[(resource_type, _id)] = r

        return all_resources

    def compute_stale_files(
        self, origins: List[Origin], resource_types: List[str]
    ) -> Dict[Tuple[Origin, str], Set[str]]:
        """For each (origin, resource_type), return the set of full filenames on
        disk that don't correspond to any in-memory source ID. Pure read; no mutation.

        Precondition: state.source[type] for each requested type must reflect the
        full authoritative source (post-import), with no filter applied — i.e.
        the dict's keyset must be the complete set of source IDs the caller
        wants to keep. Calling this with a partial/filtered state.source will
        mark legitimate files as stale.

        Raises ValueError if a requested type is absent from state.source —
        never silently no-ops, so missing-import bugs surface loudly rather
        than as silent over-pruning.

        Destination state files are keyed by source IDs (verified at
        base_resource.py:184-186 and model/monitors.py:113), so the same
        authoritative ID set covers both Origin.SOURCE and Origin.DESTINATION.
        """
        from datadog_sync.utils.storage._base_storage import BaseStorage

        result: Dict[Tuple[Origin, str], Set[str]] = {}
        for rt in resource_types:
            if rt not in self._authoritative_source_types:
                raise ValueError(f"authoritative source not loaded for type '{rt}'; refusing to compute stale set")
            ids_dict = self._data.source.get(rt, {})
            skip = BaseStorage._check_id_collisions(ids_dict, rt)
            expected = {
                f"{rt}.{BaseStorage._sanitize_id_for_filename(_id)}.json" for _id in ids_dict if _id not in skip
            }
            for origin in origins:
                on_disk = self._storage.list_filenames(origin, rt)
                result[(origin, rt)] = on_disk - expected
        return result

    def delete_stale_files(
        self, stale: Dict[Tuple[Origin, str], Set[str]]
    ) -> Dict[Tuple[Origin, str], Tuple[int, int]]:
        """Delete files via storage.delete_many(). Returns (success, failure)
        per (origin, resource_type). Per-file failure messages from delete_many
        are logged at DEBUG level (one log line per failed filename); aggregate
        counts are returned for the caller to log at INFO level. Never raises
        — partial failures are normal.

        Iteration order: for each resource_type, Origin.DESTINATION is processed
        before Origin.SOURCE. Rationale: if interrupted mid-prune, the operator
        can re-run without first having to recover from a partially-pruned
        source/ directory.
        """
        # Group filenames by resource_type so we can sequence DESTINATION-before-SOURCE per type.
        by_type: Dict[str, Dict[Origin, Set[str]]] = {}
        for (origin, rt), filenames in stale.items():
            by_type.setdefault(rt, {})[origin] = filenames

        counts: Dict[Tuple[Origin, str], Tuple[int, int]] = {}
        # Within each resource_type: DESTINATION first, then SOURCE. Order across types is unconstrained.
        for rt, by_origin in by_type.items():
            for origin in (Origin.DESTINATION, Origin.SOURCE):
                if origin not in by_origin:
                    continue
                filenames = by_origin[origin]
                if not filenames:
                    counts[(origin, rt)] = (0, 0)
                    continue
                results = self._storage.delete_many(origin, filenames)
                ok = sum(1 for v in results.values() if v == "ok")
                fail = len(results) - ok
                for fn, status in results.items():
                    if status != "ok":
                        log.debug(
                            "prune: failed to delete %s/%s: %s",
                            origin.value,
                            fn,
                            status,
                        )
                counts[(origin, rt)] = (ok, fail)
        return counts

    def get_resources_to_cleanup(self, resources_types: List[str]) -> Dict[Tuple[str, str], Any]:
        """Returns all resources to cleanup.

        Args:
            resources_types (List[str]): List of resource types.

        Returns:
            Dict[Tuple[str, str], Any]: Mapping of all resources.
            Key is a tuple of resource_type and resource id.
        """
        cleanup_resources = {}

        for resource_type in resources_types:
            source_resources = set(self.source[resource_type].keys())
            destination_resources = set(self.destination[resource_type].keys())

            for _id in destination_resources.difference(source_resources):
                cleanup_resources[(resource_type, _id)] = None

        return cleanup_resources
