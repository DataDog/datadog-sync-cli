# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

from __future__ import annotations
import asyncio
import re
import logging
from copy import deepcopy
from graphlib import TopologicalSorter, CycleError
from dateutil.parser import parse

import aiohttp
from deepdiff import DeepDiff
from deepdiff.operator import BaseOperator

from datadog_sync.constants import LOGGER_NAME
from typing import Callable, List, Optional, Set, TYPE_CHECKING, Any, Dict, Tuple

if TYPE_CHECKING:
    from datadog_sync.utils.configuration import Configuration


log = logging.getLogger(LOGGER_NAME)


DEFAULT_TAGS = ["managed_by:datadog-sync"]

FAILURE_CLASS_DESTINATION_LIST_UNAVAILABLE = "destination_list_unavailable"
FAILURE_CLASS_DESTINATION_METRIC_MISSING = "destination_metric_missing"
FAILURE_CLASS_INTEGRATION_PIPELINE_BOOTSTRAP_REQUIRED = "integration_pipeline_bootstrap_required"
FAILURE_CLASS_STALE_DEPENDENCY = "stale_dependency"


# aiohttp timeout family — both have empty ``str()``.
_TIMEOUT_EXC_TYPES = (asyncio.TimeoutError, aiohttp.ServerTimeoutError)


def format_exc_for_log(exc: BaseException) -> str:
    """Render an exception for ERROR-level logging without producing an empty body.

    Bare ``str(exc)`` is empty for ``aiohttp.ServerTimeoutError()`` /
    ``asyncio.TimeoutError()`` / ``aiohttp.ClientOSError()`` with no args,
    producing log lines ending in ``-`` with no diagnostic.

    Rules: timeout family → ``timeout: <ClassName>[: <msg>]`` (greppable token);
    non-empty ``str(exc)`` → verbatim; empty ``str(exc)`` → class name fallback.
    """
    if isinstance(exc, _TIMEOUT_EXC_TYPES):
        msg = str(exc)
        cls = type(exc).__name__
        return f"timeout: {cls}: {msg}" if msg else f"timeout: {cls}"
    msg = str(exc)
    if msg:
        return msg
    return type(exc).__name__


class SkipResource(Exception):
    def __init__(
        self,
        _id: str,
        _type: str,
        msg: str,
        *,
        failure_class: str = "",
        reason: Optional[str] = None,
        outcome_details: Optional[Dict[str, str]] = None,
    ):
        self.failure_class = failure_class
        self.outcome_reason = reason
        self.outcome_details = outcome_details or {}
        super(SkipResource, self).__init__(f"Skipping {_type} with id: {_id}. {msg}")


class FilteredResource(Exception):
    """Raised by base_resource._import_resource when ResourceConfig.list_omitted_attr_prefixes
    is non-empty and --filter rejected the resource after the per-id GET.

    For models that declare list_omitted_attr_prefixes (notebooks, dashboards),
    the resources_handler defers list-unsafe filters (those whose attr_name
    references an omitted prefix) to the post-GET pass; this exception is
    raised when that pass rejects the resource.

    Distinct from SkipResource so the resources_handler counter accounting can
    bucket it as `filtered` (matching the LIST-time pre-filter path) rather
    than `skipped`. State is not written for filtered resources.
    """

    def __init__(self, _id: str, _type: str):
        super(FilteredResource, self).__init__(
            f"Filtered {_type} with id: {_id} after detail fetch (LIST-omitted fields)"
        )


class ResourceConnectionError(Exception):
    def __init__(self, failed_connections_dict, empty_binding_risk: bool = False):
        super(ResourceConnectionError, self).__init__(f"Failed to connect resource. {dict(failed_connections_dict)}")
        # empty_binding_risk flags the access-elevation case: a restriction-policy
        # binding (or a restricted_roles list) whose source-side list was non-empty
        # but became empty after dropping unresolvable principals. Read by
        # ResourcesHandler._apply_resource_cb to add a distinguishing metric tag.
        self.empty_binding_risk = empty_binding_risk


class QuotaReachedSkip(Exception):
    """An unattempted create that must still count as a failure."""

    def __init__(self, refusal: Exception) -> None:
        super().__init__(f"not attempted: destination quota reached ({str(refusal)[:200]})")


class CustomClientHTTPError(Exception):
    def __init__(self, response, message=None):
        super().__init__(f"{response.status} {response.message} - {message}")
        self.status_code = response.status
        self.response_body = message


class DestinationListUnavailable(Exception):
    """A pipeline list failure with diagnostics safe for logs and resource outcomes."""

    def __init__(self, error: Exception):
        if isinstance(error, CustomClientHTTPError):
            diagnostic = f"HTTP {error.status_code}"
            if error.status_code == 403:
                diagnostic += "; check logs_read_config permission"
        elif isinstance(error, aiohttp.ClientResponseError):
            diagnostic = f"HTTP {error.status}"
            if error.status == 403:
                diagnostic += "; check logs_read_config permission"
        elif isinstance(error, asyncio.TimeoutError):
            diagnostic = "timeout"
        elif isinstance(error, aiohttp.ClientError):
            diagnostic = "transport error"
        else:
            diagnostic = "unexpected list error"
        super().__init__(f"Destination integration pipeline list unavailable: {diagnostic}")


class LogsPipelinesOrderIdsComparator(BaseOperator):
    def match(self, level):
        if "pipeline_ids" in level.t1 and "pipeline_ids" in level.t2:
            # make copy so we do not mutate the original
            level.t1 = deepcopy(level.t1)
            level.t2 = deepcopy(level.t2)

            # If we are at the top level, modify the list to exclude extra pipelines in destination.
            t1 = set(level.t1["pipeline_ids"])
            t2 = set(level.t2["pipeline_ids"])
            d_ignore = t1 - t2

            level.t1["pipeline_ids"] = [_id for _id in level.t1["pipeline_ids"] if _id not in d_ignore]
        return True

    def give_up_diffing(self, level, diff_instance) -> bool:
        return False


class LogsIndexesOrderNameComparator(BaseOperator):
    def match(self, level):
        if "index_names" in level.t1 and "index_names" in level.t2:
            # make copy so we do not mutate the original
            level.t1 = deepcopy(level.t1)
            level.t2 = deepcopy(level.t2)

            # If we are at the top level, modify the list to exclude extra index in destination.
            t1 = set(level.t1["index_names"])
            t2 = set(level.t2["index_names"])
            d_ignore = t1 - t2

            level.t1["index_names"] = [_id for _id in level.t1["index_names"] if _id not in d_ignore]
        return True

    def give_up_diffing(self, level, diff_instance) -> bool:
        return False


RECURRENCE_START_ATTR_PATH_RE = r"root\['attributes'\]\['schedule'\](?:\['recurrences'\]\[[0-9]+\])?\['start'\]"


class DowntimeSchedulesDateOperator(BaseOperator):
    def match(self, level):
        if re.match(RECURRENCE_START_ATTR_PATH_RE, level.path()):
            return True
        return False

    def give_up_diffing(self, level, diff_instance) -> bool:
        try:
            t1 = parse(level.t1)
            t2 = parse(level.t2)

            if t1 == t2:
                return True
        except Exception:
            pass

        return False

    def normalize_value_for_hashing(self, parent: Any, obj: Any) -> Any:
        """
        Used for ignore_order=True (required in later versions of deepdiff)
        """
        return obj


async def create_global_downtime(config: Configuration):
    """Create global downtime"""
    payload = {
        "data": {
            "attributes": {
                "message": "Downtime created by datadog-sync-cli to mute all monitors synced. "
                "To be manually removed during failover when monitors have enough telemetry"
                "to trigger appropriately.",
                "monitor_identifier": {"monitor_tags": DEFAULT_TAGS},
                "scope": "*",
                "schedule": {
                    "start": None,
                },
            },
            "type": "downtime",
        }
    }

    try:
        resp = await config.destination_client.post(
            config.resources["downtime_schedules"].resource_config.base_path, payload
        )
        config.logger.info(f"Global downtime for datadog-sync-cli created successfully - {resp['data']['id']}")
    except CustomClientHTTPError as e:
        if e.status_code == 400 and "downtime being created is a duplicate" in str(e):
            config.logger.info("Global downtime for datadog-sync-cli already exists")
        else:
            config.logger.error(f"Error creating global downtime for datadog-sync-cli: {str(e)}")
    except Exception as e:
        config.logger.error(f"Error creating global downtime for datadog-sync-cli: {str(e)}")


def find_attr(keys_list_str: str, resource_to_connect: str, r_obj: Any, connect_func: Callable) -> Optional[List[str]]:
    if not r_obj:
        return None

    if isinstance(r_obj, list):
        failed_connections = []
        for k in r_obj:
            failed = find_attr(keys_list_str, resource_to_connect, k, connect_func)
            if failed:
                failed_connections.extend(failed)
        return failed_connections
    else:
        keys_list = keys_list_str.split(".", 1)

        if len(keys_list) == 1 and keys_list[0] in r_obj:
            if not r_obj[keys_list[0]]:
                return None
            return connect_func(keys_list[0], r_obj, resource_to_connect)

        if isinstance(r_obj, dict):
            if keys_list[0] in r_obj:
                return find_attr(keys_list[1], resource_to_connect, r_obj[keys_list[0]], connect_func)
        return None


def prep_resource(resource_config, resource):
    remove_excluded_attr(resource_config, resource)
    if resource_config.included_attributes:
        for key, included in resource_config.included_attributes.items():
            attributes = resource.get(key, {})
            if isinstance(attributes, dict):
                for attribute in list(attributes):
                    if attribute not in included:
                        attributes.pop(attribute)
    remove_non_nullable_attributes(resource_config, resource)
    remove_non_nullable_list_vals(resource_config, resource)


def remove_excluded_attr(resource_config, resource):
    if resource_config.excluded_attributes:
        for key in resource_config.excluded_attributes:
            k_list = re.findall("\\['(.*?)'\\]", key)
            del_attr(k_list, resource)


def remove_non_nullable_attributes(resource_config, resource):
    if resource_config.non_nullable_attr:
        for key in resource_config.non_nullable_attr:
            k_list = key.split(".")
            del_null_attr(resource_config, k_list, resource)


def remove_non_nullable_list_vals(resource_config, resource):
    if resource_config.non_nullable_list_vals:
        for key, val in resource_config.non_nullable_list_vals:
            k_list = key.split(".")
            del_list_val(k_list, resource, None, val)


def del_list_val(k_list, resource, key, val):
    if len(k_list) > 0:
        key = k_list.pop(0)
        del_list_val(k_list, resource[key], key, val)
        return

    if not isinstance(resource, list):
        log.error(f"resource: {resource} is not a list")

    try:
        index_of_val = resource.index(val)
        resource.pop(index_of_val)
        log.debug(f"Removed {val} from list {key}")
    except ValueError as err:
        log.debug(f"{val} not in list {key}, err: {err}")


def del_attr(k_list, resource):
    if isinstance(resource, list):
        for r in resource:
            del_attr(k_list, r)
        return

    if len(k_list) == 1:
        resource.pop(k_list[0], None)
    else:
        if k_list[0] not in resource:
            return
        del_attr(k_list[1:], resource[k_list[0]])


def del_null_attr(resource_config, k_list, resources):
    # the nulls get converted to "something", this converts them back
    if not isinstance(resources, list):
        resources = [resources]

    for resource in resources:
        if resource_config.null_values and len(k_list) == 1 and k_list[0] in resource_config.null_values:
            if k_list[0] in resource and resource[k_list[0]] in resource_config.null_values[k_list[0]]:
                resource[k_list[0]] = None

        if len(k_list) == 1 and k_list[0] in resource and resource[k_list[0]] is None:
            resource.pop(k_list[0], None)
        elif len(k_list) > 1 and k_list[0] in resource and resource[k_list[0]] is not None:
            del_null_attr(resource_config, k_list[1:], resource[k_list[0]])


def _drop_empty_equivalent_attrs(resource_config, resource):
    keys = getattr(resource_config, "diff_empty_equivalent_attrs", None)
    if not isinstance(keys, (list, tuple)) or not keys or not isinstance(resource, dict):
        return resource
    if not any(key in resource and resource[key] in (None, []) for key in keys):
        return resource
    # Shallow copy: only top-level keys are removed, so callers' objects are not mutated.
    normalized = dict(resource)
    for key in keys:
        if key in normalized and normalized[key] in (None, []):
            del normalized[key]
    return normalized


def check_diff(resource_config, resource, state):
    resource = _drop_empty_equivalent_attrs(resource_config, resource)
    state = _drop_empty_equivalent_attrs(resource_config, state)
    diff = DeepDiff(
        resource,
        state,
        exclude_paths=resource_config.excluded_attributes,
        **resource_config.deep_diff_config,
    )
    # log.info(f"diff: {diff}") # this debug statement will break tests that look for diffs
    return diff


def init_topological_sorter(
    graph: Dict[Tuple[str, str], Set[Tuple[str, str]]],
) -> TopologicalSorter:
    sorter = TopologicalSorter(graph)
    sorter.prepare()
    return sorter


def detect_circular_dependencies(graph: Dict[Tuple[str, str], Set[Tuple[str, str]]]) -> Optional[List[Tuple[str, str]]]:
    """Detect circular dependencies in a dependency graph.

    Args:
        graph: Dependency graph to check

    Returns:
        None if no cycles, or a list showing one cycle path if found

    Example:
        >>> graph = {("monitors", "A"): {("monitors", "B")}, ("monitors", "B"): {("monitors", "A")}}
        >>> detect_circular_dependencies(graph)
        [("monitors", "A"), ("monitors", "B"), ("monitors", "A")]
    """
    try:
        sorter = TopologicalSorter(graph)
        sorter.prepare()
        # If prepare() succeeds, no cycles
        return None
    except CycleError:
        # Cycle detected - try to find it using DFS
        visited = set()
        path = []

        def find_cycle(node):
            if node in path:
                # Found cycle!
                cycle_start = path.index(node)
                return path[cycle_start:] + [node]

            if node in visited:
                return None

            visited.add(node)
            path.append(node)

            for neighbor in graph.get(node, []):
                cycle = find_cycle(neighbor)
                if cycle:
                    return cycle

            path.pop()
            return None

        for node in graph:
            if node not in visited:
                cycle = find_cycle(node)
                if cycle:
                    return cycle

        return None
