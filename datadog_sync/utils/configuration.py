# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

from __future__ import annotations
from dataclasses import dataclass, field, replace
import logging
import sys
import time
from typing import Any, Optional, Sequence, TYPE_CHECKING, Tuple, Union, Dict, List

import click

from datadog_sync.constants import (
    Command,
    AWS_CONFIG_PROPERTIES,
    AZURE_CONFIG_PROPERTIES,
    AZURE_STORAGE_TYPE,
    DESTINATION_PATH_DEFAULT,
    DESTINATION_PATH_PARAM,
    FALSE,
    FORCE,
    GCS_CONFIG_PROPERTIES,
    GCS_STORAGE_TYPE,
    LOCAL_STORAGE_TYPE,
    LOGGER_NAME,
    RESOURCE_PER_FILE,
    S3_STORAGE_TYPE,
    SOURCE_PATH_DEFAULT,
    SOURCE_PATH_PARAM,
    TRUE,
    VALIDATE_ENDPOINT,
    VALID_DDR_STATES,
)
from datadog_sync import models
from datadog_sync.model.logs_pipelines import LogsPipelines
from datadog_sync.model.logs_custom_pipelines import LogsCustomPipelines
from datadog_sync.model.downtimes import Downtimes
from datadog_sync.model.downtime_schedules import DowntimeSchedules
from datadog_sync.utils.custom_client import CustomClient
from datadog_sync.utils.base_resource import BaseResource
from datadog_sync.utils.log import Log, log_once
from datadog_sync.utils.filter import Filter, load_filter_file, process_filters, EXACT_MATCH_OPERATOR
from datadog_sync.utils.resource_utils import CustomClientHTTPError
from datadog_sync.utils.import_state import ImportState
from datadog_sync.utils.state import State
from datadog_sync.utils.storage.storage_types import StorageType

if TYPE_CHECKING:
    from datadog_sync.utils.workers import Counter


@dataclass
class Configuration(object):
    logger: Union[Log, logging.Logger]
    source_client: CustomClient
    destination_client: CustomClient
    filters: Dict[str, List[Filter]]
    filter_operator: str
    force_missing_dependencies: bool
    skip_failed_resource_connections: bool
    max_workers: int
    cleanup: int
    create_global_downtime: bool
    validate: bool
    send_metrics: bool
    # Typed as Union so the field accepts both State (the common case — all
    # commands except --skip-state-load-on-import use this) and ImportState
    # (a write-only specialization for the import command with --skip-state-load).
    # State has the full read+write surface; ImportState exposes only the write
    # methods declared by the SourceStateWriter protocol. Sync/diffs/migrate/
    # reset/prune code paths assume State; that's enforced at runtime by the
    # Click decorator (which only registers --skip-state-load on import) plus a
    # defensive isinstance check in _handle_deprecated.
    state: Union[State, ImportState]
    verify_ddr_status: bool
    backup_before_reset: bool
    show_progress_bar: bool
    allow_self_lockout: bool
    user_role_removal_mode: str = "off"
    user_role_removal_max_percent: int = 5
    datadog_host_override: Optional[str] = None
    alter_flex_logs_retention_days: Optional[int] = None
    alter_logs_indexes_retention_days: Optional[int] = None
    emit_json: bool = False
    # Opt-in: drop principal/role references that are absent from BOTH destination and
    # source state (permanently gone -- e.g. deleted before this org's first-ever import)
    # instead of hard-failing the whole resource. When False (default) behavior is
    # byte-for-byte unchanged. The shared BaseResource drop-aware helpers consume this
    # flag; model-specific connection wiring is intentionally separate.
    drop_unresolvable_principals: bool = False
    sync_dashboards_with_missing_dependencies: bool = False
    # Set at runtime by Workers.__init__ so resource models (which only hold self.config)
    # can record dropped stale principals into the apply-run Counter from inside
    # connect_id/connect_resources. None until a Workers is constructed for the command.
    counter: Optional["Counter"] = None
    # Opt-in refresh of state.destination from storage before apply_resources
    # dispatches workers. Motivating case: an external orchestrator runs
    # sync-cli once per resource type as separate processes reading a shared
    # storage backend. An earlier process may write destination blobs AFTER
    # a later process loaded state at startup, so the later process sees a
    # stale view. When True, this flag triggers a dest-side reload for the
    # relevant resource types just before workers run. Default False so
    # single-process users don't pay the refresh cost.
    refresh_destination_state_before_apply: bool = False
    # Per-resource-type concurrency cap. Populated from --max-workers-per-type
    # after CLI parse. Empty dict = pure global --max-workers behavior. Applied
    # at init_resources time by overriding each matched resource's
    # ResourceConfig.max_concurrent (see base_resource.py), which is picked up
    # by init_async() as an asyncio.Semaphore around _apply_resource_cb. CLI
    # wins unconditionally over any hard-coded model default so operators
    # retain a page-time escape hatch.
    max_workers_per_type: Dict[str, int] = field(default_factory=dict)
    command: str = ""
    allow_partial_permissions_roles: List[str] = field(default_factory=list)
    resources: Dict[str, BaseResource] = field(default_factory=dict)
    resources_arg: List[str] = field(default_factory=list)
    # --id-file: id-targeted import and sync state-load scoping via stdin or
    # file payload. Supported resource types are explicitly allowlisted in
    # _ID_FILE_SUPPORTED_TYPES; runtime paths narrow that union to the
    # command-specific import and state-load sets.
    id_payload: Optional[Dict[str, List[str]]] = None
    max_concurrent_reads: int = 30
    transient_failure_threshold_pct: int = 5
    fatal_error: bool = False
    stage_synthetics_binaries: bool = False
    synthetics_binaries_max_bytes: int = 10 * 1024**3
    resource_per_file: bool = False
    prune_force: bool = False
    prune_dry_run: bool = False
    destination_logs_intake_url: Optional[str] = None
    skip_monitors_with_restricted_roles: bool = False
    repair_metric_tag_configuration_metadata_type_conflicts: bool = False

    async def init_async(self, cmd: Command):
        await self.source_client._init_session()
        await self.destination_client._init_session()
        for resource in self.resources.values():
            await resource.init_async()

        # Validate the clients.
        if self.validate:
            if cmd in [Command.SYNC, Command.DIFFS, Command.MIGRATE, Command.RESET]:
                try:
                    await _validate_client(self.destination_client)
                except Exception:
                    sys.exit(1)
            if cmd in [Command.IMPORT, Command.MIGRATE, Command.RESET, Command.PRUNE]:
                try:
                    await _validate_client(self.source_client)
                except Exception:
                    sys.exit(1)
            self.logger.info("clients validated successfully")

        # Don't sync if DDR is active
        if self.verify_ddr_status:
            if cmd in [Command.SYNC, Command.DIFFS, Command.MIGRATE, Command.RESET]:
                try:
                    await _verify_ddr_status(self.destination_client)
                except Exception as err:
                    self.logger.error(
                        f"The destination DDR verification failed. {err} Use the --verify-ddr-status flag to override."
                    )
                    sys.exit(1)
            if cmd in [Command.IMPORT, Command.DIFFS, Command.MIGRATE, Command.PRUNE]:
                try:
                    await _verify_ddr_status(self.source_client)
                except Exception as err:
                    self.logger.error(
                        f"The source DDR verification failed. {err} Use the --verify-ddr-status flag to override."
                    )
                    sys.exit(1)
            self.logger.info("DDR verified successfully")
        else:
            log_once(self.logger, "info", "DDR verification skipped.")

        if cmd in [Command.IMPORT] and self.send_metrics:
            await self.source_client.send_metric(f"{cmd.value}.start")
            try:
                await self.destination_client.send_metric(f"{cmd.value}.start")
            except Exception:
                self.logger.info("Optional destination not defined")
        if cmd in [Command.SYNC, Command.RESET] and self.send_metrics:
            await self.destination_client.send_metric(f"{cmd.value}.start")
            try:
                await self.source_client.send_metric(f"{cmd.value}.start")
            except Exception:
                self.logger.info("Optional source not defined")
        if cmd in [Command.MIGRATE] and self.send_metrics:
            await self.source_client.send_metric(f"{cmd.value}.start")
            await self.destination_client.send_metric(f"{cmd.value}.start")

    async def exit_async(self):
        await self.source_client._end_session()
        await self.destination_client._end_session()


# Regex metacharacters that, when unescaped in an ExactMatch body, mean the
# value is a genuine regex rather than a regex-escaped literal id. Mirrors the
# metacharacter set escaped by Go's regexp.QuoteMeta (and a subset of the
# non-alphanumerics escaped by Python's re.escape).
_REGEX_METACHARS = frozenset(r".^$*+?()[]{}|")


def _regex_literal_from_exact_match_body(body: str) -> str:
    """Recover the literal string an ExactMatch pattern body matches exactly.

    ExactMatch wraps the filter Value in ``^...$`` and compiles it as a regex,
    so producers must regex-escape metacharacters in the Value for the match to
    be literal (e.g. Go ``regexp.QuoteMeta`` / Python ``re.escape`` turn the
    metric id ``svc.request.count`` into ``svc\\.request\\.count``). The
    ID-targeted state load reuses the Value as a literal storage key, so the
    escaping must be reversed here — otherwise the escaped body is looked up as
    a key that never matches the real (unescaped) blob, silently dropping the
    resource from state.

    Raises ValueError when the body is not a pure literal — an unescaped
    metacharacter, a semantic or ambiguous alphanumeric escape, or a dangling
    backslash. Callers treat that as "not ID-targetable" and fall back to
    type-scoped loading, which matches via the compiled regex and stays correct.
    """
    out = []
    i = 0
    n = len(body)
    while i < n:
        c = body[i]
        if c == "\\":
            if i + 1 >= n:
                raise ValueError(f"dangling escape in ExactMatch pattern body: {body!r}")
            escaped = body[i + 1]
            # Alphanumeric escapes can change regex semantics (for example
            # \d, \w, \x41, \n, and backreferences). Without the original
            # unescaped value, they cannot safely be converted to a storage ID.
            if escaped.isalnum():
                raise ValueError(f"semantic or ambiguous escape \\{escaped} in ExactMatch pattern body: {body!r}")
            out.append(escaped)
            i += 2
            continue
        if c in _REGEX_METACHARS:
            raise ValueError(f"unescaped metacharacter {c!r} in ExactMatch pattern body: {body!r}")
        out.append(c)
        i += 1
    return "".join(out)


def _unwrap_exact_match_pattern(pattern: str) -> str:
    """Extract the literal ID value from an ExactMatch ^...$-wrapped regex pattern.

    The value between the anchors is regex-escaped by the producer, so it is
    un-escaped back to the literal id (see _regex_literal_from_exact_match_body).
    Raises ValueError when the pattern is not ^...$-anchored or its body is not a
    pure literal, so callers can fall back to type-scoped loading.
    """
    if not (pattern.startswith("^") and pattern.endswith("$")):
        raise ValueError(f"Expected ExactMatch regex ^...$, got: {pattern!r}")
    return _regex_literal_from_exact_match_body(pattern[1:-1])


_ID_FILE_IMPORT_SUPPORTED_TYPES = frozenset({"monitors", "authn_mappings", "team_memberships", "dashboards"})
"""Resource types eligible for --id-file on the import command.

The import path fans out to per-ID GETs via BaseResource.get_resources_by_ids.
A type belongs here only when its model implements that path meaningfully
(overrides get_resources_by_ids, or its default import_resource(_id=id) does
a real GET). Adding a type here without that support produces per-ID
permanent errors at runtime.

Widening this set requires per-model verification of the fan-out path.
Do NOT widen by config — code-level allowlist forces explicit review.

dashboards: Dashboards.import_resource(_id=...) performs a real GET to
/api/v1/dashboard/{id} for the full body (widgets are omitted by the LIST
endpoint). The model also short-circuits when the caller passes a body
already carrying widgets, so the id-file path's get_resources_by_ids ->
import_resource(_id=...) -> queue-handler _import_resource(resource=body)
sequence does exactly one GET per dashboard (no double-fetch). Verified via
tests/unit/test_dashboards_id_file.py.
"""


_ID_FILE_STATE_LOAD_SUPPORTED_TYPES = frozenset(
    {
        "monitors",
        "authn_mappings",
        "team_memberships",
        "host_tags",
        "metrics_metadata",
        "metric_percentiles",
        "logs_indexes",
        "logs_restriction_queries",
        "dashboards",
        "users",
        "synthetics_tests",
    }
)
"""Resource types eligible for --id-file on the sync command with --minimize-reads.

The sync-with-minimize-reads path uses --id-file only to scope state-load —
State.get_by_ids constructs storage keys directly from (resource_type, id) and
never invokes the model's per-ID GET path. A type belongs here when its state
key is derivable from the ID (matches storage.get_single's key construction).

- monitors, authn_mappings, team_memberships: reuse the import-eligible set
  (their state keys are also ID-derivable).
- host_tags: state key is hostname; import_resource returns (host, tags).
  Storage layout: resources/source/host_tags.<hostname>.json.
- metrics_metadata: state key is metric name; import_resource returns
  (metric_name, resource). Storage layout: resources/source/metrics_metadata.
  <metric_name>.json.
- metric_percentiles: state key is metric name; import_resource returns
  (metric_name, resource). Storage layout: resources/source/metric_percentiles.
  <metric_name>.json. No full-population mapping is required during sync.
- logs_indexes: state key is the index name; import_resource returns
  (name, resource). Storage layout: resources/source/logs_indexes.<name>.json.
  Destination mapping uses the API, not the full state population.
- logs_restriction_queries: state key is the source query ID; import_resource
  returns (query_id, resource). Storage layout: resources/source/
  logs_restriction_queries.<query_id>.json. No full-population mapping is required.
- dashboards: state key is the dashboard id (e.g. abc-def-ghi). Storage
  layout: resources/source/dashboards.<id>.json. ID-derivable, so
  State.get_by_ids constructs the correct key. Added alongside the import
  allowlist entry so the union (_ID_FILE_SUPPORTED_TYPES) accepts dashboards
  on both paths by design rather than incidentally via the import set.
- users: state files are keyed by source user ID on both origins
  (users.<id>.json). Scope state only; keep selection filters and lazy role
  dependency loading unchanged. This does not enable ID-targeted import.
- synthetics_tests: state key is <public_id>#<monitor_id>; supply the full
  composite key, not the public_id used by selection filters. Storage layout:
  resources/source/synthetics_tests.<public_id>#<monitor_id>.json. Cross-test
  lookups list keys and lazily load referenced tests, not the full population.
  This enables state-load scoping only, not ID-targeted import.

Do NOT widen by config — code-level allowlist forces explicit review.
"""


# Union: any type acceptable in --id-file (used by _parse_id_file to reject
# unknown types up-front). Runtime paths further narrow to the command-specific
# subset.
_ID_FILE_SUPPORTED_TYPES = _ID_FILE_IMPORT_SUPPORTED_TYPES | _ID_FILE_STATE_LOAD_SUPPORTED_TYPES


def _parse_id_file(id_file_arg: Optional[str], logger) -> Optional[Dict[str, List[str]]]:
    """Parse --id-file. Accepts a path or `-` for stdin.

    Returns a dict {resource_type: [id1, id2, ...]} or None if --id-file unset.
    Errors at config-build on malformed input or unsupported types.
    """
    if not id_file_arg:
        return None
    import json

    if id_file_arg == "-":
        raw = sys.stdin.read()
    else:
        with open(id_file_arg, "r") as f:
            raw = f.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise click.UsageError(f"--id-file: malformed JSON: {e}")
    if not isinstance(data, dict):
        raise click.UsageError("--id-file: expected JSON object {type: [ids]}")
    for k, v in data.items():
        if not isinstance(k, str):
            raise click.UsageError(f"--id-file: key must be string, got {type(k).__name__}")
        if k not in _ID_FILE_SUPPORTED_TYPES:
            raise click.UsageError(
                f"--id-file: type {k!r} is not supported by this build. "
                f"Supported types: {sorted(_ID_FILE_SUPPORTED_TYPES)}"
            )
        if not isinstance(v, list) or not v:
            raise click.UsageError(f"--id-file: value for {k!r} must be non-empty list")
        if not all(isinstance(x, str) for x in v):
            raise click.UsageError(f"--id-file: all IDs for {k!r} must be strings")
        if k == "synthetics_tests" and any("#" not in x for x in v):
            raise click.UsageError("--id-file: synthetics_tests IDs must use the '<public_id>#<monitor_id>' form")
    return data


def extract_exact_id_filters(
    filters: Dict[str, list],
    filter_operator: str,
    resource_types: list,
) -> Optional[Dict[str, list]]:
    """Return {type: [id1, id2, ...]} when all conditions allow ID-targeted loading.

    Conditions (all must be true):
    - filter_operator is OR (case-insensitive)
    - Every resource type in resource_types has at least one filter
    - All filters for each type use Name=id + ExactMatch operator

    Returns None if any condition fails → caller falls back to type-scoped loading.
    """
    if filter_operator.lower() != "or":
        return None
    result = {}
    for rt in resource_types:
        rt_filters = filters.get(rt, [])
        if not rt_filters:
            return None  # No filters for this type — can't use ID-targeted
        # All filters must be id-field ExactMatch
        if not all(f.attr_name == ["id"] and f.operator == EXACT_MATCH_OPERATOR for f in rt_filters):
            return None
        # Extract raw IDs from ^...$-wrapped regex patterns.
        # Defensive: ExactMatch guarantees ^...$, so ValueError should not fire.
        # Kept as a safety net in case filter construction changes upstream.
        try:
            ids = [_unwrap_exact_match_pattern(f.attr_re.pattern) for f in rt_filters]
        except ValueError:
            return None  # Pattern wasn't ^...$-wrapped — fall back gracefully
        result[rt] = ids
    return result


def _merge_resource_args(resources: Optional[str], repeated: Tuple[str, ...]) -> Optional[str]:
    """Merge the legacy comma-separated --resources value with repeated
    --resource occurrences into a single comma-separated string.

    Order is preserved and duplicates (across either source) are dropped,
    keeping the first occurrence. Returns None when neither source supplies
    any value, matching --resources' existing "unset" behavior.
    """
    values = [part.strip() for part in (resources or "").split(",") if part.strip()]
    values.extend(value.strip() for value in (repeated or ()) if value.strip())
    deduplicated = list(dict.fromkeys(values))
    return ",".join(deduplicated) if deduplicated else None


def _parse_max_workers_per_type(raw: Optional[str], repeated: Sequence[str], known_types: List[str]) -> Dict[str, int]:
    """Parse --max-workers-per-type. Comma-separated 'type=int' pairs, merged
    with any repeated --worker-limit 'type=int' occurrences.

    Returns {} when neither source supplies any pair (pure global
    --max-workers behavior). Raises click.UsageError with a specific message
    on any of:
    - malformed pair (missing '=', more than one '=')
    - unknown resource type (must match a real sync-cli resource type from
      the model registry)
    - non-integer value
    - value <= 0 (zero workers = permanent stall; negative is nonsense)
    - duplicate type (same key twice with different values is ambiguous),
      checked across the combined raw + repeated sequence

    known_types is the list of registered resource_type strings from
    init_resources / models.__dict__, passed in so the validator does not
    need to import models at parse time (avoiding import cycles at unit-test
    setup time).
    """
    pairs: List[str] = []
    if raw:
        pairs.extend(raw.split(","))
    pairs.extend(repeated or ())
    if not pairs:
        return {}
    result: Dict[str, int] = {}
    known = frozenset(known_types)
    for pair in pairs:
        pair = pair.strip()
        if not pair:
            continue
        if pair.count("=") != 1:
            raise click.UsageError(f"--max-workers-per-type: malformed pair {pair!r}, expected 'type=int'")
        rt, val = pair.split("=", 1)
        rt = rt.strip()
        val = val.strip()
        if not rt:
            raise click.UsageError(f"--max-workers-per-type: empty resource type in pair {pair!r}")
        if rt not in known:
            raise click.UsageError(
                f"--max-workers-per-type: unknown resource type {rt!r}. " f"Known types: {', '.join(sorted(known))}"
            )
        if rt in result:
            raise click.UsageError(f"--max-workers-per-type: duplicate resource type {rt!r}")
        try:
            n = int(val)
        except ValueError:
            raise click.UsageError(f"--max-workers-per-type: non-integer value {val!r} for type {rt!r}")
        if n <= 0:
            raise click.UsageError(f"--max-workers-per-type: value must be positive, got {n} for type {rt!r}")
        result[rt] = n
    return result


_NEGATIVE_BOOLEAN_ALIASES = {
    "validate": "no_validate",
    "show_progress_bar": "no_show_progress_bar",
    "verify_ssl_certificates": "no_verify_ssl_certificates",
    "verify_ddr_status": "no_verify_ddr_status",
    "send_metrics": "no_send_metrics",
    "create_global_downtime": "no_create_global_downtime",
}


def normalize_kwargs(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Apply additive-parameter-grammar normalization to raw CLI kwargs.

    Idempotent so Click invocations and direct build_config callers can share
    the same normalization without changing behavior.
    """
    kwargs = dict(kwargs)

    filter_file = kwargs.get("filter_file")
    id_file = kwargs.get("id_file")
    if filter_file is not None and id_file == "-" and getattr(filter_file, "name", None) == "<stdin>":
        raise click.UsageError("--filter-file - and --id-file - cannot both read stdin")

    if "resource" in kwargs or "resources" in kwargs:
        kwargs["resources"] = _merge_resource_args(kwargs.get("resources"), kwargs.pop("resource", ()))

    if filter_file is not None and "filter_file_entries" not in kwargs:
        kwargs["filter_file_entries"] = load_filter_file(filter_file)
    kwargs.pop("filter_file", None)

    for target, negative in _NEGATIVE_BOOLEAN_ALIASES.items():
        if kwargs.pop(negative, False):
            kwargs[target] = False

    return kwargs


def build_config(cmd: Command, **kwargs: Optional[Any]) -> Configuration:
    kwargs = normalize_kwargs(kwargs)

    # configure logger — in JSON mode, Log writes NDJSON to stdout and silences stderr
    emit_json = kwargs.get("emit_json", False)
    logger = Log(kwargs.get("verbose"), emit_json=emit_json)

    # Parse --id-file as early as possible, before any other logging or client
    # construction, so malformed input fails fast with no other structured
    # output ahead of the resulting error event.
    id_payload = _parse_id_file(kwargs.get("id_file"), logger)

    # configure Filter. Combine the legacy repeatable --filter strings with
    # any objects parsed from --filter-file (process_filters accepts both).
    filter_entries = list(kwargs.get("filter") or ())
    filter_entries.extend(kwargs.get("filter_file_entries") or ())
    filters = process_filters(filter_entries)
    filter_operator = kwargs.get("filter_operator")

    source_api_url = kwargs.get("source_api_url")
    destination_api_url = kwargs.get("destination_api_url")
    destination_logs_intake_url = kwargs.get("destination_logs_intake_url")

    # Initialize the datadog API Clients based on cmd
    retry_timeout = kwargs.get("http_client_retry_timeout")
    timeout = kwargs.get("http_client_timeout")
    send_metrics = kwargs.get("send_metrics")
    verify_ssl = kwargs.get("verify_ssl_certificates", True)
    trust_env = kwargs.get("http_client_trust_env", False)

    # JWT takes precedence over API keys, so warn if user provided both
    if (kwargs.get("source_jwt") and kwargs.get("source_api_key")) or (
        kwargs.get("destination_jwt") and kwargs.get("destination_api_key")
    ):
        logger.warning("Both a JWT and an API key were found, the JWT will take precedence.")

    source_auth = {}
    # JWT takes precedence over API keys
    if jwt := kwargs.get("source_jwt"):
        source_auth["jwtAuth"] = jwt
        logger.info(f"Source authentication: Using JWT (length: {len(jwt)})")
    elif k := kwargs.get("source_api_key"):
        source_auth["apiKeyAuth"] = k
        if k := kwargs.get("source_app_key"):
            source_auth["appKeyAuth"] = k
        logger.info("Source authentication: Using API Key + App Key")
    else:
        log_once(logger, "warning", "Source authentication: No credentials provided")

    source_client = CustomClient(
        source_api_url,
        source_auth,
        retry_timeout,
        timeout,
        send_metrics,
        verify_ssl=verify_ssl,
        trust_env=trust_env,
    )

    destination_auth = {}
    # JWT takes precedence over API keys
    if jwt := kwargs.get("destination_jwt"):
        destination_auth["jwtAuth"] = jwt
        logger.info(f"Destination authentication: Using JWT (length: {len(jwt)})")
    elif k := kwargs.get("destination_api_key"):
        destination_auth["apiKeyAuth"] = k
        if k := kwargs.get("destination_app_key"):
            destination_auth["appKeyAuth"] = k
        logger.info("Destination authentication: Using API Key + App Key")
    else:
        log_once(logger, "warning", "Destination authentication: No credentials provided")

    destination_client = CustomClient(
        destination_api_url,
        destination_auth,
        retry_timeout,
        timeout,
        send_metrics,
        verify_ssl=verify_ssl,
        trust_env=trust_env,
    )

    # Additional settings
    force_missing_dependencies = kwargs.get("force_missing_dependencies") or False
    skip_failed_resource_connections = kwargs.get("skip_failed_resource_connections")
    drop_unresolvable_principals = kwargs.get("drop_unresolvable_principals") or False
    sync_dashboards_with_missing_dependencies = kwargs.get("sync_dashboards_with_missing_dependencies") or False
    refresh_destination_state_before_apply = kwargs.get("refresh_destination_state_before_apply") or False
    skip_monitors_with_restricted_roles = kwargs.get("skip_monitors_with_restricted_roles") or False
    repair_metric_tag_configuration_metadata_type_conflicts = (
        kwargs.get("repair_metric_tag_configuration_metadata_type_conflicts") or False
    )
    max_workers = kwargs.get("max_workers")
    max_workers_per_type_raw = kwargs.get("max_workers_per_type")
    worker_limit_repeated = kwargs.get("worker_limit") or ()
    # Parse --max-workers-per-type early so malformed input fails BEFORE any
    # storage read or client init. Uses the same model-registry predicate as
    # init_resources (below) so unknown-type errors don't drift.
    known_resource_types = [
        cls.resource_type for cls in models.__dict__.values() if isinstance(cls, type) and issubclass(cls, BaseResource)
    ]
    max_workers_per_type = _parse_max_workers_per_type(
        max_workers_per_type_raw, worker_limit_repeated, known_resource_types
    )
    create_global_downtime = kwargs.get("create_global_downtime")
    validate = kwargs.get("validate")
    verify_ddr_status = kwargs.get("verify_ddr_status")
    backup_before_reset = not kwargs.get("do_not_backup")
    show_progress_bar = kwargs.get("show_progress_bar")
    if emit_json:
        show_progress_bar = False
    allow_self_lockout = kwargs.get("allow_self_lockout", False)
    datadog_host_override = kwargs.get("datadog_host_override")
    alter_flex_logs_retention_days = kwargs.get("alter_flex_logs_retention_days")
    alter_logs_indexes_retention_days = kwargs.get("alter_logs_indexes_retention_days")

    # Parse allow_partial_permissions_roles
    allow_partial_permissions_roles = []
    if allow_partial_str := kwargs.get("allow_partial_permissions_roles"):
        allow_partial_permissions_roles = [p.strip() for p in allow_partial_str.split(",")]

    cleanup = kwargs.get("cleanup")
    if cleanup:
        cleanup = {
            "true": TRUE,
            "false": FALSE,
            "force": FORCE,
        }[cleanup.lower()]

    # determine where the states are stored
    storage_type = kwargs.get("storage_type", "local").lower()
    config = {}

    if storage_type == S3_STORAGE_TYPE:
        logger.info("Using AWS S3 to store state files")
        storage_type = StorageType.AWS_S3_BUCKET

        local_source_resources_path = kwargs.get(SOURCE_PATH_PARAM, SOURCE_PATH_DEFAULT)
        source_resources_path = kwargs.get("aws_bucket_key_prefix_source", local_source_resources_path)

        local_destination_resources_path = kwargs.get(DESTINATION_PATH_PARAM, DESTINATION_PATH_DEFAULT)
        destination_resources_path = kwargs.get("aws_bucket_key_prefix_destination", local_destination_resources_path)

        for aws_config_property in AWS_CONFIG_PROPERTIES:
            property_value = kwargs.get(aws_config_property, None)
            if not property_value:
                log_once(logger, "info", f"Missing AWS configuration parameter: {aws_config_property}")
            config[aws_config_property] = property_value
    elif storage_type == GCS_STORAGE_TYPE:
        logger.info("Using GCS to store state files")
        storage_type = StorageType.GCS_BUCKET

        local_source_resources_path = kwargs.get(SOURCE_PATH_PARAM, SOURCE_PATH_DEFAULT)
        source_resources_path = kwargs.get("gcs_bucket_key_prefix_source", local_source_resources_path)

        local_destination_resources_path = kwargs.get(DESTINATION_PATH_PARAM, DESTINATION_PATH_DEFAULT)
        destination_resources_path = kwargs.get("gcs_bucket_key_prefix_destination", local_destination_resources_path)

        for gcs_config_property in GCS_CONFIG_PROPERTIES:
            property_value = kwargs.get(gcs_config_property, None)
            if not property_value:
                log_once(logger, "info", f"Missing GCS configuration parameter: {gcs_config_property}")
            config[gcs_config_property] = property_value
    elif storage_type == AZURE_STORAGE_TYPE:
        logger.info("Using Azure Blob Storage to store state files")
        storage_type = StorageType.AZURE_BLOB_CONTAINER

        local_source_resources_path = kwargs.get(SOURCE_PATH_PARAM, SOURCE_PATH_DEFAULT)
        source_resources_path = kwargs.get("azure_container_key_prefix_source", local_source_resources_path)

        local_destination_resources_path = kwargs.get(DESTINATION_PATH_PARAM, DESTINATION_PATH_DEFAULT)
        destination_resources_path = kwargs.get(
            "azure_container_key_prefix_destination", local_destination_resources_path
        )

        for azure_config_property in AZURE_CONFIG_PROPERTIES:
            property_value = kwargs.get(azure_config_property, None)
            if not property_value:
                log_once(logger, "info", f"Missing Azure configuration parameter: {azure_config_property}")
            config[azure_config_property] = property_value
    elif storage_type == LOCAL_STORAGE_TYPE:
        logger.info("Using local filesystem to store state files")
        storage_type = StorageType.LOCAL_FILE
        source_resources_path = kwargs.get(SOURCE_PATH_PARAM, SOURCE_PATH_DEFAULT)
        destination_resources_path = kwargs.get(DESTINATION_PATH_PARAM, DESTINATION_PATH_DEFAULT)
    else:
        raise ValueError("Unsupported storage type")

    # Confusing, but the source for the import needs to be the destination of the reset
    # If a destination is going to be reset then a backup needs to be preformed. A back up
    # is just an import, the source of that import is the destination of the reset.
    if cmd == Command.RESET:
        cleanup = FORCE if kwargs.get("yes") else TRUE
        source_client = CustomClient(
            destination_api_url,
            destination_auth,
            retry_timeout,
            timeout,
            send_metrics,
            verify_ssl=verify_ssl,
            trust_env=trust_env,
        )
        source_resources_path = f"{destination_resources_path}/.backup/{str(time.time())}"

    # --json mode is designed for CI/automation where an interactive
    # confirm() prompt would hang.  This must be checked *after* the
    # Command.RESET branch above which unconditionally sets cleanup = TRUE.
    if emit_json and cleanup == TRUE:
        raise click.UsageError(
            "--json with --cleanup=True is not supported: interactive confirmation "
            "is incompatible with JSON mode. Use --cleanup=Force to skip the prompt."
        )

    resource_per_file = kwargs.get(RESOURCE_PER_FILE, False)
    minimize_reads = kwargs.get("minimize_reads", False)
    skip_state_load = kwargs.get("skip_state_load", False)

    # Validate --minimize-reads constraints
    if minimize_reads:
        if not resource_per_file:
            raise click.UsageError("--minimize-reads requires --resource-per-file")
        if not kwargs.get("resources", None):
            raise click.UsageError("--minimize-reads requires --resources")
        # The --cleanup compatibility check moved after the ID-targeting decision
        # block below. Rationale: --minimize-reads has two sub-modes with
        # different safety properties under --cleanup — see the sub-mode-aware
        # guard after the state-strategy decision.

    # Validate --skip-state-load constraints.
    # The Click decorator lives on `_import.py` only, so the flag is never
    # parsed for other commands; this defensive check guards against future
    # refactors that might re-add it elsewhere.
    if skip_state_load:
        if cmd != Command.IMPORT:
            raise click.UsageError("--skip-state-load is only valid on the import command")
        if not resource_per_file:
            raise click.UsageError("--skip-state-load requires --resource-per-file")
        if not kwargs.get("resources", None):
            raise click.UsageError("--skip-state-load requires --resources")
        if minimize_reads:
            # Both flags target the same cost (preload from storage). --skip-state-load
            # is strictly cheaper for import (no load at all) so combining them is
            # almost certainly a misconfiguration; reject rather than silently let
            # one shadow the other.
            raise click.UsageError(
                "--skip-state-load and --minimize-reads cannot be combined; "
                "--skip-state-load skips the load entirely (recommended for import)"
            )

    # Determine loading strategy for minimize-reads
    _state_resource_types = None  # type-scoped; None = full load (existing behavior)
    _state_exact_ids = None  # ID-targeted; None = not using ID-targeted
    if minimize_reads and (rs := kwargs.get("resources", None)):
        raw_types = [r.strip().lower() for r in rs.split(",") if r.strip()]
        # Try ID-targeted strategy first (fast path: exact IDs from filters)
        early_filters = process_filters(filter_entries)
        filter_operator = kwargs.get("filter_operator", "or")
        _state_exact_ids = extract_exact_id_filters(early_filters, filter_operator, raw_types)
        if _state_exact_ids is None and id_payload:
            # --id-file fallback: for types where --filter cannot produce exact
            # IDs (e.g. host_tags, metrics_metadata — state key not surfaced in
            # stored body, so Name=id filters silently match zero rows), let
            # --id-file supply the exact IDs directly. Scope to the intersection
            # of --resources and the id-payload keys so a payload carrying
            # unrelated types doesn't widen the load.
            scoped = {k: v for k, v in id_payload.items() if k in raw_types}
            if scoped:
                _state_exact_ids = scoped
                logger.debug(
                    "minimize-reads: ID-targeted sourced from --id-file for %s " "(--filter produced no exact IDs)",
                    list(scoped.keys()),
                )
        if _state_exact_ids is None:
            # Fall back to type-scoped loading
            logger.debug(
                "minimize-reads: ID-targeted not eligible — filters are not all "
                "id+ExactMatch+OR and --id-file did not supply IDs"
            )
            _state_resource_types = raw_types

    # Sub-mode-aware --cleanup compatibility check.
    #
    # --minimize-reads has two sub-modes selected above:
    #   * ID-targeted: state.destination[type] loads only the IDs listed by
    #     --filter exact-IDs or --id-file. A cleanup diff
    #     (destination[type] - source[type]) over a scoped-load is unsafe —
    #     legitimate destination records outside the scope are absent from
    #     the diff, and an ID that dropped from source between prior dispatch
    #     and now (e.g. a rename, temporary API 404, race) surfaces as an
    #     orphan and gets DELETE'd from the destination org.
    #   * Type-scoped: state.destination[type] loads all IDs of the requested
    #     types via the storage backend's prefix listing — see
    #     ``BaseStorage.get(origin, resource_types=[...])``. The diff is
    #     well-defined per type, functionally identical to full-load-then-
    #     cleanup for the types in scope.
    #
    # Sub-mode selection completed above. ID-targeted is signalled by
    # ``_state_exact_ids is not None``. Note: ``id_payload`` alone is NOT the
    # trigger — an --id-file whose types are disjoint from --resources leaves
    # ``_state_exact_ids`` at None (intersection empty at line 636-643), the
    # path falls through to type-scoped, and cleanup is safe. Gating on
    # ``_state_exact_ids`` alone tracks the actual scoping decision.
    if (
        minimize_reads
        and _state_exact_ids is not None
        and kwargs.get("cleanup")
        and kwargs["cleanup"].lower() in ("true", "force")
    ):
        raise click.UsageError(
            "--minimize-reads with --id-file or exact-id --filter cannot be "
            "combined with --cleanup: state.destination is scoped to the "
            "listed IDs, so the cleanup diff would delete legitimate "
            "destination records outside the scope. Use type-scoped "
            "--minimize-reads (--resources with no exact-id --filter, and "
            "no --id-file whose types overlap --resources) with --cleanup."
        )

    # Initialize state. --skip-state-load constructs an ImportState (write-only,
    # no source/destination accessors, no boot-time load); otherwise the regular
    # State class loads from storage on construction.
    if skip_state_load:
        state = ImportState(
            type_=storage_type,
            source_resources_path=source_resources_path,
            destination_resources_path=destination_resources_path,
            config=config,
            resource_per_file=resource_per_file,
        )
        logger.info("skip-state-load: ImportState constructed (no preload)")
    else:
        state = State(
            type_=storage_type,
            source_resources_path=source_resources_path,
            destination_resources_path=destination_resources_path,
            config=config,
            resource_per_file=resource_per_file,
            resource_types=_state_resource_types,  # None = full load or ID-targeted
            exact_ids=_state_exact_ids,  # None = not using ID-targeted
        )

    if _state_exact_ids is not None:
        total = sum(len(v) for v in _state_exact_ids.values())
        logger.info(f"minimize-reads: ID-targeted loading for {total} resources across {list(_state_exact_ids.keys())}")
    elif _state_resource_types is not None:
        logger.info(f"minimize-reads: type-scoped loading for {_state_resource_types}")

    # id_payload was parsed above so it could feed --minimize-reads state-load
    # ID-targeting. It also drives the import-command per-ID GET path below.
    # Validate concurrency knobs.
    # NOTE: use explicit None check (not `or 30`) — `0 or 30` evaluates to 30,
    # which would silently swallow the very value we want to reject.
    raw_mcr = kwargs.get("max_concurrent_reads")
    if raw_mcr is None:
        max_concurrent_reads = 30
    else:
        try:
            max_concurrent_reads = int(raw_mcr)
        except (TypeError, ValueError):
            raise click.UsageError(f"--max-concurrent-reads must be an integer, got {raw_mcr!r}")
    if max_concurrent_reads <= 0:
        # asyncio.Semaphore(0) blocks all acquires forever; negative raises ValueError.
        # Either way, validate at config-build with a clear message rather than a hang.
        raise click.UsageError(f"--max-concurrent-reads must be a positive integer, got {max_concurrent_reads}")
    # Upper sanity bound: aiohttp's TCPConnector defaults `limit=100`, so values
    # well above that don't actually buy more concurrency — they just inflate the
    # number of pending coroutines waiting for connector slots, which obscures
    # the contract. Hard cap at 200; warn at >100.
    if max_concurrent_reads > 200:
        raise click.UsageError(
            f"--max-concurrent-reads={max_concurrent_reads} exceeds the safety cap of 200. "
            f"aiohttp's connector limit (default 100) is the real ceiling."
        )
    if max_concurrent_reads > 100:
        logger.warning(
            f"--max-concurrent-reads={max_concurrent_reads} is above aiohttp's default "
            f"TCPConnector limit (100). Effective concurrency may be lower than requested."
        )
    raw_threshold = kwargs.get("transient_failure_threshold_pct")
    if raw_threshold is None:
        transient_failure_threshold_pct = 5
    else:
        try:
            transient_failure_threshold_pct = int(raw_threshold)
        except (TypeError, ValueError):
            raise click.UsageError(f"--transient-failure-threshold-pct must be an integer, got {raw_threshold!r}")
    if not (0 <= transient_failure_threshold_pct <= 100):
        raise click.UsageError(
            f"--transient-failure-threshold-pct must be in range [0, 100], got {transient_failure_threshold_pct}"
        )

    # Initialize Configuration
    config = Configuration(
        logger=logger,
        source_client=source_client,
        destination_client=destination_client,
        filters=filters,
        filter_operator=filter_operator,
        force_missing_dependencies=force_missing_dependencies,
        skip_failed_resource_connections=skip_failed_resource_connections,
        drop_unresolvable_principals=drop_unresolvable_principals,
        sync_dashboards_with_missing_dependencies=sync_dashboards_with_missing_dependencies,
        refresh_destination_state_before_apply=refresh_destination_state_before_apply,
        max_workers=max_workers,
        max_workers_per_type=max_workers_per_type,
        cleanup=cleanup,
        create_global_downtime=create_global_downtime,
        validate=validate,
        send_metrics=send_metrics,
        state=state,
        verify_ddr_status=verify_ddr_status,
        backup_before_reset=backup_before_reset,
        show_progress_bar=show_progress_bar,
        allow_self_lockout=allow_self_lockout,
        user_role_removal_mode=kwargs.get("user_role_removal_mode", "off"),
        user_role_removal_max_percent=kwargs.get("user_role_removal_max_percent", 5),
        datadog_host_override=datadog_host_override,
        alter_flex_logs_retention_days=alter_flex_logs_retention_days,
        alter_logs_indexes_retention_days=alter_logs_indexes_retention_days,
        emit_json=emit_json,
        command=cmd.value,
        allow_partial_permissions_roles=allow_partial_permissions_roles,
        id_payload=id_payload,
        max_concurrent_reads=max_concurrent_reads,
        transient_failure_threshold_pct=transient_failure_threshold_pct,
        destination_logs_intake_url=destination_logs_intake_url,
        skip_monitors_with_restricted_roles=skip_monitors_with_restricted_roles,
        repair_metric_tag_configuration_metadata_type_conflicts=repair_metric_tag_configuration_metadata_type_conflicts,
    )

    # Initialize resource classes
    resources = init_resources(config)

    # Apply --max-workers-per-type overrides to the resource_config semaphores.
    # CLI wins unconditionally over any hard-coded max_concurrent in the
    # model file. The actual asyncio.Semaphore is constructed by
    # ResourceConfig.init_async() from the max_concurrent value, so setting
    # the field here is enough — no worker-pool re-plumbing needed. The
    # parser has already verified every key is a known resource type.
    #
    # `resource_config` is a class-level attribute on each BaseResource
    # subclass (see datadog_sync/model/monitors.py). Mutating it directly
    # would leak the override into every subsequent build_config() call in
    # the same process (test isolation, long-lived wrapper libraries). Use
    # dataclasses.replace() to give this Configuration's resource instance
    # its own copy — the class-level default stays intact.
    for rt, n in max_workers_per_type.items():
        prior = resources[rt].resource_config.max_concurrent
        resources[rt].resource_config = replace(resources[rt].resource_config, max_concurrent=n)
        if prior is not None and prior != n:
            # A model file hard-coded max_concurrent for this type (e.g. as
            # an HTTP-storm mitigation) and the operator is overriding it.
            # WARN so the deviation shows up above INFO log filters.
            logger.warning(
                "max_workers_per_type: overriding %s max_concurrent %d -> %d (CLI override)",
                rt,
                prior,
                n,
            )
        else:
            logger.info(
                "max_workers_per_type: applying %s max_concurrent=%d (CLI override)",
                rt,
                n,
            )
    resources_arg_str = kwargs.get("resources", None)
    if resources_arg_str:
        resources_arg = resources_arg_str.lower().split(",")
        unknown_resources = sorted(set(resources_arg) - set(resources.keys()))

        if unknown_resources:
            if cmd == Command.PRUNE:
                raise click.UsageError(f"prune received invalid resources: {', '.join(unknown_resources)}")
            logger.warning("invalid resources. Discarding: %s", unknown_resources)
        if LogsCustomPipelines.resource_type in resources_arg:
            logger.warning(
                "`logs_custom_pipelines` resource has been deprecated in favor of `logs_pipelines`. "
                + "Consider upgrading by renaming existing state files"
                + "`logs_custom_pipelines.json` -> `logs_pipelines.json` and using resource type"
                + "`logs_pipelines`"
            )

        if LogsCustomPipelines.resource_type in resources_arg and LogsPipelines.resource_type in resources_arg:
            raise click.UsageError(
                "`logs_custom_pipelines` and `logs_pipelines` resource should not"
                + " be used together as it will cause duplication"
            )

        resources_arg = list(set(resources_arg) & set(resources.keys()))
    else:
        resources_arg = list(resources.keys())

    # --id-file × --resources interaction validation.
    # If --id-file is set, --resources MUST be explicitly set AND must include every
    # type listed in the id-payload. Without this guard, a caller running
    # `import --id-file=- < {"monitors": [...]}` with no --resources would import
    # every type EXCEPT monitors via the legacy full-list path — defeating the
    # wall-clock bound this feature provides.
    if id_payload is not None:
        if not resources_arg_str:
            raise click.UsageError(
                "--id-file requires --resources to be set explicitly. "
                f"Pass --resources={','.join(sorted(id_payload.keys()))} "
                "(plus any dependency types like users,roles if applicable)."
            )
        # Under --minimize-reads, a disjoint id-file type is not a footgun: the
        # sub-mode selection above (line 752-765) already scopes id-payload
        # entries to the intersection with --resources, so a type absent from
        # --resources is simply never id-targeted and falls through to
        # type-scoped loading instead of being silently dropped. Only guard
        # against this for the legacy full-list path (e.g. plain `import`),
        # where a disjoint type really would be silently skipped.
        if not minimize_reads:
            missing_from_resources = set(id_payload.keys()) - set(resources_arg)
            if missing_from_resources:
                raise click.UsageError(
                    f"--id-file types {sorted(missing_from_resources)!r} are not "
                    f"present in --resources={resources_arg_str!r}. Either add them to "
                    f"--resources or remove from the id-payload."
                )

    config.resources = resources
    config.resources_arg = resources_arg
    config.stage_synthetics_binaries = kwargs.get("stage_synthetics_binaries", False)
    config.synthetics_binaries_max_bytes = kwargs.get("synthetics_binaries_max_bytes", 10 * 1024**3)
    config.resource_per_file = resource_per_file
    if cmd == Command.PRUNE:
        config.prune_force = kwargs.get("force", False)
        config.prune_dry_run = kwargs.get("dry_run", False)

    if cmd != Command.PRUNE:
        _handle_deprecated(config, resources_arg_str is not None)

    return config


def init_resources(cfg: Configuration) -> Dict[str, BaseResource]:
    """Returns dict of initialized resources"""

    resources = dict(
        (cls.resource_type, cls(cfg))
        for cls in models.__dict__.values()
        if isinstance(cls, type) and issubclass(cls, BaseResource)
    )

    return resources


async def _verify_ddr_status(client: CustomClient) -> None:
    ddr_state = await client.get_ddr_status()
    if not ddr_state:
        raise ConnectionError("This indicates that no DDR status could be retrieved.")

    if ddr_state not in VALID_DDR_STATES:
        raise ValueError(f"This indicates disaster recovery is in progress. DDR status retrieved: {ddr_state.name}")


async def _validate_client(client: CustomClient) -> None:
    logger = logging.getLogger(LOGGER_NAME)
    try:
        await client.get(VALIDATE_ENDPOINT)
    except CustomClientHTTPError as e:
        logger.error(f"invalid api key: {e}")
        raise e
    except Exception as e:
        logger.error(f"error while validating api key: {e}")
        raise e


def _handle_deprecated(config: Configuration, resources_arg_passed: bool):
    if resources_arg_passed:
        if LogsCustomPipelines.resource_type in config.resources_arg:
            config.logger.warning(
                "`logs_custom_pipelines` resource has been deprecated in favor of `logs_pipelines`"
                + "Consider upgrading by renaming existing state files."
                + "`logs_custom_pipelines.json` -> `logs_pipelines.json` and using resource type"
                + "`logs_pipelines`."
            )
        if (
            LogsCustomPipelines.resource_type in config.resources_arg
            and LogsPipelines.resource_type in config.resources_arg
        ):
            raise click.UsageError(
                "`logs_custom_pipelines` and `logs_pipelines` resource should not"
                + " be used together as it will cause duplication."
            )

        if Downtimes.resource_type in config.resources_arg:
            config.logger.warning("`downtimes` resource has been deprecated in favor of `downtime_schedules`.")
        if Downtimes.resource_type in config.resources_arg and DowntimeSchedules.resource_type in config.resources_arg:
            raise click.UsageError(
                "`downtimes` and `downtime_schedules` resource should not"
                + " be used together as it will cause duplication."
            )

    else:
        # The else-branch below reads config.state.source / destination to fall
        # back on legacy resource state files when --resources is not set.
        # ImportState has no .source / .destination accessors and would
        # AttributeError here. In practice this branch is unreachable when
        # --skip-state-load is set because --skip-state-load requires
        # --resources (validated in build_config), which forces
        # resources_arg_passed=True and selects the if-branch above. The
        # explicit isinstance guard makes that invariant a local property of
        # this function instead of an implicit cross-function contract, so
        # future relaxation of the --resources requirement cannot silently
        # introduce a crash here. The conflict checks in the if-branch (above)
        # do NOT read state, so they continue to apply to ImportState callers.
        if isinstance(config.state, ImportState):
            return

        # Use logs_custom_pipeline resource if its state files exist.
        # Otherwise fall back on logs_pipelines
        if (
            config.state.source[LogsCustomPipelines.resource_type]
            or config.state.destination[LogsCustomPipelines.resource_type]
        ):
            config.logger.warning(
                "`logs_custom_pipelines` resource has been deprecated in favor of `logs_pipelines`. "
                + "Consider upgrading by renaming existing state files"
                + "`logs_custom_pipelines.json` -> `logs_pipelines.json`"
            )
            config.resources_arg.remove(LogsPipelines.resource_type)
        else:
            config.resources_arg.remove(LogsCustomPipelines.resource_type)

        # Use downtimes resource if its state files exist.
        # Otherwise fall back on downtime_schedules
        if config.state.source[Downtimes.resource_type] or config.state.destination[Downtimes.resource_type]:
            config.logger.warning(
                "`downtimes` resource has been deprecated in favor of `downtime_schedules`. "
                + "Consider upgrading by removing the existing state files"
                + "`downtimes.json` from source and destination directory."
            )
            config.resources_arg.remove(DowntimeSchedules.resource_type)
        else:
            config.resources_arg.remove(Downtimes.resource_type)
