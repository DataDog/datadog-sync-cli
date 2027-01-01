# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

from __future__ import annotations
from collections import defaultdict
import logging
import re
from typing import TYPE_CHECKING, Optional, List, Dict, Tuple, cast

from datadog_sync.constants import Origin, LOGGER_NAME
from datadog_sync.utils.base_resource import BaseResource, ResourceConfig, ResourceConnectionResult, TaggingConfig
from datadog_sync.utils.custom_client import PaginationConfig
from datadog_sync.utils.resource_utils import CustomClientHTTPError, SkipResource, find_attr

_log = logging.getLogger(LOGGER_NAME)

# Matches either monitor-query grouping syntax used across the supported types:
#   - `by {host, service}` (query / metric / service check alerts)
#   - `.by('host')` or `.by("host, service")` (log / event-v2 / process alerts)
# Case-insensitive to guard against `BY {...}` in copy-pasted queries.
_HAS_GROUP_RE = re.compile(r"by\s*\{[^}]+\}|\.by\s*\(", re.IGNORECASE)
# In variable metric queries, brace grouping must follow the metric's tag scope.
# Otherwise metric names such as "standby" or "example.by" look like grouping.
_VARIABLE_QUERY_GROUP_RE = re.compile(r"\}\s*by\s*\{[^}]+\}|\.by\s*\(", re.IGNORECASE)
_SERVICE_CHECK_GROUP_RE = re.compile(
    r"""\.by\s*\(\s*(?:"[^"\s]+"|'[^'\s]+')(?:\s*,\s*(?:"[^"\s]+"|'[^'\s]+'))*\s*\)""",
    re.IGNORECASE,
)


def _variables_have_group_by(variables) -> bool:
    """Recognize grouping in structured variables and variable query strings.

    Formula monitors may keep grouping in variables[*].group_by or inside
    variables[*].query, rather than in the top-level formula query.
    """
    if not isinstance(variables, list):
        return False
    for var in variables:
        if not isinstance(var, dict):
            continue
        if var.get("group_by"):
            return True
        query = var.get("query")
        if isinstance(query, str) and _VARIABLE_QUERY_GROUP_RE.search(query):
            return True
    return False


_RUM_APPLICATION_CLAUSE_RE = re.compile(r'@application\.id:(?:"[^"\\]*(?:\\.[^"\\]*)*"|\([^)]*\)|[^\s"()]+)')
_RUM_APPLICATION_UUID_RE = re.compile(r"(?<![\w*?-])[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}(?![\w*?-])")


def _rum_application_queries(resource: Dict) -> List[Dict]:
    if resource.get("type") not in ("rum alert", "error-tracking alert"):
        return []
    # Traverse variable queries from the enclosing monitor so their type gate needs no shared state.
    queries = [resource]

    def collect_query(key, r_obj, resource_to_connect):
        queries.append(r_obj)
        return []

    find_attr("options.variables.search.query", "rum_applications", resource, collect_query)
    return queries


if TYPE_CHECKING:
    from datadog_sync.utils.custom_client import CustomClient


class Monitors(BaseResource):
    resource_type = "monitors"
    resource_config = ResourceConfig(
        resource_connections={
            "monitors": ["query"],
            "roles": ["restricted_roles", "restriction_policy.bindings.principals"],
            "rum_applications": ["query", "options.variables.search.query"],
            "service_level_objectives": ["query"],
            "synthetics_tests": [],  # implicit dep: composite monitors scan all synthetics_tests entries
            "users": ["restriction_policy.bindings.principals"],
            "teams": ["restriction_policy.bindings.principals"],
        },
        base_path="/api/v1/monitor",
        excluded_attributes=[
            "id",
            "assets",
            "matching_downtimes",
            "creator",
            "created",
            "deleted",
            "org_id",
            "created_at",
            "modified",
            "overall_state",
            "overall_state_modified",
        ],
        non_nullable_attr=["restriction_policy", "draft_status"],
        null_values={"draft_status": "published"},
        tagging_config=TaggingConfig(path="tags"),
        skip_resource_mapping=True,
        # max_concurrent is left unset by default so wrappers (e.g. dd-source
        # managed-sync) can plumb it through per-org via Vault config without
        # requiring a sync-cli release cycle.
        #
        # Motivating case (HAMR-392): destination monitor-create edge/proxy
        # timeout storms (HTTP 512 "Timeout") on Allstate scale when the
        # global 32-way worker pool queues too many concurrent
        # POST/PUT /api/v1/monitor requests. Server-side monitor-app returned
        # 200/400 normally throughout -- 512 was emitted by the edge proxy on
        # request-queue overflow, not by the monitor-app itself. Recommended
        # starting value for that org: 8 (each monitor sync issues a
        # GET-check-existence + POST/PUT, so 8 workers -> ~16 in-flight
        # destination requests, a ~4x drop from the ~64 at --max-workers=32).
    )
    # Additional Monitors specific attributes
    pagination_config = PaginationConfig(
        page_size=1000,
        page_number_param="page",
        page_size_param="page_size",
        remaining_func=lambda *args: 1,
        response_list_accessor=None,
    )
    current_user_path: str = "/api/v2/current_user"
    org_principal: Optional[str] = None

    async def get_resources(self, client: CustomClient) -> List[Dict]:
        resp = await client.paginated_request(client.get)(
            self.resource_config.base_path, pagination_config=self.pagination_config, require_complete=True
        )

        return resp

    async def import_resource(self, _id: Optional[str] = None, resource: Optional[Dict] = None) -> Tuple[str, Dict]:
        if _id:
            source_client = self.config.source_client
            resource = await source_client.get(self.resource_config.base_path + f"/{_id}")

        resource = cast(dict, resource)
        if resource["type"] == "synthetics alert":
            raise SkipResource(
                str(resource["id"]), self.resource_type, "Synthetics monitors are created by synthetics tests."
            )

        return str(resource["id"]), resource

    async def pre_resource_action_hook(self, _id, resource: Dict) -> None:
        if resource.get("type") == "service check":
            groupby = (resource.get("options") or {}).get("groupby", [])
            query = resource.get("query")
            query_grouped = isinstance(query, str) and bool(_SERVICE_CHECK_GROUP_RE.search(query))
            if not groupby and not query_grouped:
                raise SkipResource(
                    _id,
                    self.resource_type,
                    "Deprecated resource configuration: Custom check monitor requires at least one group-by. "
                    "Update the source monitor's query grouping with .by(...) before syncing.",
                )

        # Schema migrations for source/destination API drift. Older source payloads
        # may omit fields the destination API now requires, or carry orphan fields
        # the destination rejects. Fix the payload before push.
        options = resource.get("options")
        if isinstance(options, dict):
            # custom_schedule now requires on_missing_data. Inject the API's documented
            # default so the payload is accepted and semantics match the pre-migration
            # behavior on the source side.
            scheduling_options = options.get("scheduling_options")
            if (
                isinstance(scheduling_options, dict)
                and scheduling_options.get("custom_schedule")
                and options.get("on_missing_data") is None
            ):
                options["on_missing_data"] = "default"
                self.config.logger.info(f"monitor {_id}: injected options.on_missing_data=default for custom_schedule")

            # warning_recovery without warning is semantically meaningless: there is
            # no warning threshold to recover from. Destination rejects; drop the orphan.
            # Treat an explicit None as absent (older payloads sometimes emit
            # {"warning": None, "warning_recovery": N}), but keep 0 as a valid threshold.
            thresholds = options.get("thresholds")
            if (
                isinstance(thresholds, dict)
                and thresholds.get("warning_recovery") is not None
                and thresholds.get("warning") is None
            ):
                thresholds.pop("warning_recovery")
                self.config.logger.info(f"monitor {_id}: dropped orphan options.thresholds.warning_recovery")

            # notify_by=["*"] on an ungrouped query is a no-op ("simple monitor"
            # sentinel). Some destinations enable a validator that rejects any
            # non-empty notify_by when the query has no grouping clause. Drop
            # the sentinel in that case — the effective behavior is identical
            # to omitting notify_by on an ungrouped monitor. Narrow to exactly
            # ["*"] so any concrete group-key list (e.g. ["host"]) still errors
            # and surfaces a real misconfiguration.
            #
            # Grouping syntax varies by monitor type:
            #   - query / metric alert:   `by {host, service}`
            #   - log / event / process:  `.by('host')` or `.by("host, service")`
            # Formula/function monitors can express grouping in
            # options.variables[*].group_by or inside variables[*].query.
            # A top-level formula query alone cannot establish that the monitor
            # is ungrouped. Preserve the sentinel if any variable has grouping.
            notify_by = options.get("notify_by")
            query = resource.get("query")
            if (
                notify_by == ["*"]
                and isinstance(query, str)
                and not _HAS_GROUP_RE.search(query)
                and not _variables_have_group_by(options.get("variables"))
            ):
                options.pop("notify_by")
                self.config.logger.info(f"monitor {_id}: dropped no-op options.notify_by=['*'] on ungrouped query")

        # org: principals are remapped here (before connect_resources runs).
        # user:/role:/team: principals are remapped by connect_id via resource_connections paths.
        if self.org_principal and resource.get("restriction_policy"):
            for binding in resource["restriction_policy"].get("bindings") or []:
                for i, principal in enumerate(binding.get("principals") or []):
                    if principal.startswith("org:"):
                        binding["principals"][i] = self.org_principal
                        break

    async def pre_apply_hook(self) -> None:
        # Only fetch destination org UUID when at least one source monitor
        # carries a restriction_policy. Policy-free syncs skip the API call
        # and don't inherit a failure dependency on /api/v2/current_user.
        self.org_principal = await self._fetch_destination_org_principal(
            has_policy=lambda r: bool(r.get("restriction_policy")),
            current_user_path=self.current_user_path,
        )

    async def create_resource(self, _id: str, resource: Dict) -> Tuple[str, Dict]:
        destination_client = self.config.destination_client
        try:
            resp = await destination_client.post(self.resource_config.base_path, resource)
        except CustomClientHTTPError as e:
            if e.status_code == 400:
                match = re.search(r"Duplicate of an existing monitor_id:(\d+)", str(e))
                if match:
                    existing_id = match.group(1)
                    existing = await destination_client.get(f"{self.resource_config.base_path}/{existing_id}")
                    return _id, existing
            _log_monitor_http_error(_id, "create", resource, e)
            raise
        return _id, resp

    async def update_resource(self, _id: str, resource: Dict) -> Tuple[str, Dict]:
        destination_client = self.config.destination_client
        try:
            resp = await destination_client.put(
                self.resource_config.base_path + f"/{self.config.state.destination[self.resource_type][_id]['id']}",
                resource,
            )
        except CustomClientHTTPError as e:
            _log_monitor_http_error(_id, "update", resource, e)
            raise

        return _id, resp

    async def delete_resource(self, _id: str) -> None:
        destination_client = self.config.destination_client
        await destination_client.delete(
            self.resource_config.base_path + f"/{self.config.state.destination[self.resource_type][_id]['id']}",
            params={"force": "true"},
        )

    def filter(self, resource: Dict) -> bool:
        if not super().filter(resource):
            return False

        if getattr(self.config, "skip_monitors_with_restricted_roles", False) is True and _has_access_restrictions(
            resource
        ):
            self.config.logger.info(
                "filtering monitor with access restrictions because --skip-monitors-with-restricted-roles is enabled",
                resource_type=self.resource_type,
                _id=str(resource.get("id", "")),
            )
            return False

        return True

    def connect_resources(self, _id: str, resource: Dict) -> ResourceConnectionResult:
        """Drop-aware override.

        query / composite-monitor / slo-alert connections keep the generic
        find_attr/connect_id path. The two access-control shapes -- the flat
        `restricted_roles` list and the `restriction_policy.bindings.principals` composites
        -- go through the shared drop-aware filters so permanently-stale references can be
        dropped (under --drop-unresolvable-principals) while an emptied binding/list still
        hard-fails as an access-elevation guard.
        """
        if not self.resource_config.resource_connections:
            return ResourceConnectionResult()

        failed_connections_dict = defaultdict(list)
        for resource_to_connect, attrs in self.resource_config.resource_connections.items():
            for attr_connection in attrs:
                if attr_connection in ("restricted_roles", "restriction_policy.bindings.principals"):
                    continue  # handled by the drop-aware filters below
                c = find_attr(attr_connection, resource_to_connect, resource, self.connect_id)
                if c:
                    failed_connections_dict[resource_to_connect].extend(c)

        empty_risk = False
        restriction_policy = resource.get("restriction_policy")
        if restriction_policy:
            principal_failed, binding_risk = self._filter_stale_binding_principals(
                _id, restriction_policy.get("bindings")
            )
            for rt, ids in principal_failed.items():
                failed_connections_dict[rt].extend(ids)
            empty_risk = empty_risk or binding_risk

        role_failed, roles_risk = self._filter_stale_flat_roles(_id, resource, "restricted_roles")
        if role_failed:
            failed_connections_dict["roles"].extend(role_failed)
        empty_risk = empty_risk or roles_risk

        return ResourceConnectionResult(
            empty_binding_escalation=self._raise_connection_error_if_any(_id, failed_connections_dict, empty_risk)
        )

    def connect_id(self, key: str, r_obj: Dict, resource_to_connect: str) -> Optional[List[str]]:
        monitors = self.config.state.destination[resource_to_connect]

        if resource_to_connect == "rum_applications":
            failed_connections = []

            def replace_uuid(match):
                _id = match.group(0)
                if _id in monitors:
                    return monitors[_id]["id"]
                failed_connections.append(_id)
                return _id

            for query_obj in _rum_application_queries(r_obj):
                query_obj["query"] = _RUM_APPLICATION_CLAUSE_RE.sub(
                    lambda clause: _RUM_APPLICATION_UUID_RE.sub(replace_uuid, clause.group(0)), query_obj["query"]
                )
            return failed_connections
        elif r_obj.get("type") == "composite" and key == "query" and resource_to_connect != "service_level_objectives":
            failed_connections = []
            ids = re.findall("[0-9]+", r_obj[key])
            for _id in ids:
                found = False
                if _id in monitors:
                    found = True
                    new_id = f"{monitors[_id]['id']}"
                    r_obj[key] = re.sub(_id + r"([^#]|$)", lambda match: f"{new_id}#{match.group(1)}", r_obj[key])
                else:
                    for k in self.config.state.synthetics_test_keys(Origin.DESTINATION):
                        if k.endswith(_id):
                            self.config.state.ensure_resource_loaded("synthetics_tests", k)
                            v = self.config.state.destination["synthetics_tests"].get(k)
                            if v is None:
                                continue
                            found = True
                            r_obj[key] = re.sub(
                                _id + r"([^#]|$)", lambda match: f"{str(v['monitor_id'])}#{match.group(1)}", r_obj[key]
                            )
                if not found:
                    failed_connections.append(_id)
            r_obj[key] = (r_obj[key].replace("#", "")).strip()
            return failed_connections
        elif resource_to_connect == "service_level_objectives" and r_obj.get("type") == "slo alert" and key == "query":
            slos = self.config.state.destination["service_level_objectives"]
            failed_connections = []
            if res := re.search(r"(?:error_budget|burn_rate)\(\"(.*?)\"\)\.", r_obj[key]):
                _id = res.group(1)
                if _id in slos:
                    r_obj[key] = re.sub(_id, slos[_id]["id"], r_obj[key])
                else:
                    failed_connections.append(_id)
            return failed_connections
        elif key == "query":
            return None
        elif key == "principals":
            # Remap user:/role:/team: principals in restriction_policy bindings.
            # org: principals are handled in pre_resource_action_hook before this runs.
            # Each resource_to_connect pass handles only its type; other types pass through silently.
            users = self.config.state.destination["users"]
            roles = self.config.state.destination["roles"]
            teams = self.config.state.destination["teams"]
            failed_connections = []
            for i, principal in enumerate(r_obj[key]):
                _type, _id = principal.split(":", 1)
                if resource_to_connect == "users" and _type == "user":
                    if _id in users:
                        r_obj[key][i] = f"user:{users[_id]['id']}"
                    else:
                        failed_connections.append(_id)
                elif resource_to_connect == "roles" and _type == "role":
                    if _id in roles:
                        r_obj[key][i] = f"role:{roles[_id]['id']}"
                    else:
                        failed_connections.append(_id)
                elif resource_to_connect == "teams" and _type == "team":
                    if _id in teams:
                        r_obj[key][i] = f"team:{teams[_id]['id']}"
                    else:
                        failed_connections.append(_id)
            return failed_connections
        else:
            # Use default connect_id method in base class when not handling special case for `query`
            return super(Monitors, self).connect_id(key, r_obj, resource_to_connect)

    def extract_source_ids(self, key: str, r_obj: Dict, resource_to_connect: str) -> Optional[List[str]]:
        # Mirror of connect_id -- keep in sync when connect_id changes.
        # Intentionally UNAFFECTED by --drop-unresolvable-principals: must keep returning
        # every referenced id (including ones connect_resources will later drop) so
        # --minimize-reads lazy-loading can look them up in source to make the drop decision.
        if resource_to_connect == "rum_applications":
            return [
                _id
                for query_obj in _rum_application_queries(r_obj)
                for clause in _RUM_APPLICATION_CLAUSE_RE.finditer(query_obj["query"])
                for _id in _RUM_APPLICATION_UUID_RE.findall(clause.group(0))
            ]
        elif key == "query" and r_obj.get("type") == "composite" and resource_to_connect != "service_level_objectives":
            return re.findall("[0-9]+", r_obj[key])
        elif key == "query" and resource_to_connect == "service_level_objectives" and r_obj.get("type") == "slo alert":
            if res := re.search(r'(?:error_budget|burn_rate)\("(.*?)"\)\.', r_obj[key]):
                return [res.group(1)]
            return []
        elif key == "query":
            return []
        elif key == "principals":
            type_map = {"user": "users", "role": "roles", "team": "teams"}
            return [
                _id
                for p in r_obj[key]
                for _type, _id in [p.split(":", 1)]
                if type_map.get(_type) == resource_to_connect
            ]
        return super(Monitors, self).extract_source_ids(key, r_obj, resource_to_connect)


def _has_access_restrictions(resource: Dict) -> bool:
    if resource.get("restricted_roles"):
        return True

    restriction_policy = resource.get("restriction_policy")
    if not isinstance(restriction_policy, dict):
        return False

    for binding in restriction_policy.get("bindings") or []:
        if isinstance(binding, dict) and binding.get("principals"):
            return True
    return False


_MONITOR_LOG_QUERY_MAX_CHARS = 2000
_MONITOR_LOG_REASON_MAX_CHARS = 200
_MONITOR_APPLICATION_ID_RE = re.compile(r"@application\.id:[A-Za-z0-9\-]+")


def _summarize_query_for_log(query) -> Optional[str]:
    """Truncate a monitor query for logging while preserving any
    ``@application.id:<uuid>`` fragment.

    The @application.id token is the load-bearing identifier for RUM alert
    monitors: it maps the failure to a specific RUM app that may or may not
    exist in the destination. A naive length-based truncation can drop the
    token when the query has a long leading filter chain. When present, the
    token is preserved inline and the rest of the query is truncated around
    it.

    Accepts non-string inputs (formula/multi-query alerts can populate
    ``queries: [...]`` instead of ``query``) and stringifies them before
    truncation.
    """
    if query is None:
        return None
    q = query if isinstance(query, str) else repr(query)
    if len(q) <= _MONITOR_LOG_QUERY_MAX_CHARS:
        return q
    match = _MONITOR_APPLICATION_ID_RE.search(q)
    if match is None:
        return q[: _MONITOR_LOG_QUERY_MAX_CHARS - 3] + "..."
    # Preserve the @application.id token by keeping a window around it. Cap
    # the token first so a maliciously-long or malformed value can't bypass
    # the overall length bound (real Datadog app IDs are UUIDs, ~52 chars
    # including the "@application.id:" prefix). Then build a fixed-length
    # window from the ORIGINAL string on either side of the (capped) token
    # position, so the total output length is bounded by
    # _MONITOR_LOG_QUERY_MAX_CHARS + a small constant for ellipses.
    _MAX_TOKEN = 96
    raw_token = match.group(0)
    capped_token = raw_token if len(raw_token) <= _MAX_TOKEN else raw_token[: _MAX_TOKEN - 3] + "..."
    keep = _MONITOR_LOG_QUERY_MAX_CHARS - len(capped_token) - len("...") - len("...")
    if keep < 0:
        # Token alone (post-cap) is already at/above the bound. Return just
        # the token bracketed — bounded because token is bounded above.
        return "..." + capped_token + "..."
    half = keep // 2
    before_start = max(0, match.start() - half)
    before_slice = q[before_start : match.start()]
    remaining = keep - len(before_slice)
    after_end = min(len(q), match.end() + remaining)
    after_slice = q[match.end() : after_end]
    prefix = "..." if before_start > 0 else ""
    suffix = "..." if after_end < len(q) else ""
    return prefix + before_slice + capped_token + after_slice + suffix


def _log_monitor_http_error(_id: str, action: str, resource: Dict, err: CustomClientHTTPError) -> None:
    """Emit the outbound monitor's identifying fields on any HTTP error so the
    cause is diagnosable from logs alone.

    Prior behaviour logged only the destination's response body (e.g. HAMR-392
    "Invalid query: Check for invalid tags or facets in your query"), forcing
    operators to reach into cloud-storage state to see which monitor query the
    validator rejected. The gate fires on any status_code >= 400 (both 4xx and
    5xx): 4xx validation failures where the query is the direct cause, and 5xx
    upstream/edge overload where the type + query help classify the batch. The
    server's failure reason (from the exception message) is included, truncated
    so a large/HTML/empty response body can neither bloat nor break the log.
    """
    if err.status_code < 400:
        return
    # Formula / multi-query monitors carry `queries: [...]` instead of a single
    # `query` string. Fall back so those types still log a meaningful payload.
    query = resource.get("query")
    if query is None:
        query = resource.get("queries")
    m_type = resource.get("type")
    try:
        reason_text = str(err)
    except Exception:  # never let logging diagnostics crash the sync path
        reason_text = ""
    reason = (reason_text or "")[:_MONITOR_LOG_REASON_MAX_CHARS]
    _log.warning(
        "monitor %s failed status=%s id=%s type=%r query=%r reason=%r",
        action,
        err.status_code,
        _id,
        m_type,
        _summarize_query_for_log(query),
        reason,
    )
