# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

"""Guarded role removal through the real apply lifecycle, with an in-memory API.

Source role IDs deliberately differ from destination IDs. No test calls a live
service or replaces the planner, connection mapping, update, or removal methods.
Fresh membership planning and rechecks use the existing per-user detail GET contract.
"""

import asyncio
import importlib
import json
import re
from collections import Counter
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from click.testing import CliRunner

from datadog_sync.cli import cli
from datadog_sync.constants import Command, Origin
from datadog_sync.utils.configuration import build_config
from datadog_sync.utils.filter import process_filters
from datadog_sync.utils.resource_utils import CustomClientHTTPError
from datadog_sync.utils.resources_handler import ResourcesHandler


def role(role_id):
    return {"id": role_id, "type": "roles", "attributes": {"name": role_id}}


def user(user_id, roles, name="Original", handle="user@example.invalid"):
    return {
        "id": user_id,
        "type": "users",
        "attributes": {"name": name, "handle": handle, "email": handle, "disabled": False},
        "relationships": {"roles": {"data": [role(r) for r in roles]}},
    }


def role_ids(resource):
    return {r["id"] for r in resource["relationships"]["roles"]["data"]}


def config_kwargs(tmp_path):
    return dict(
        resources="users",
        resource_per_file=True,
        source_api_key="fake",
        source_app_key="fake",
        destination_api_key="fake",
        destination_app_key="fake",
        source_api_url="https://example.invalid",
        destination_api_url="https://example.invalid",
        storage_type="local",
        source_resources_path=str(tmp_path / "source"),
        destination_resources_path=str(tmp_path / "destination"),
        max_workers=1,
        send_metrics=False,
        verify_ddr_status=False,
        validate=False,
        show_progress_bar=False,
        allow_self_lockout=False,
        force_missing_dependencies=False,
        skip_failed_resource_connections=False,
        cleanup="false",
        create_global_downtime=False,
        filter_operator="or",
    )


class RoleRemovalRun:
    """Real config/state/handler; only the HTTP boundary is replaced."""

    def __init__(
        self, tmp_path, count=20, affected=1, mode="apply", percent=5, extras=("dst-extra",), command=Command.SYNC
    ):
        self.kwargs = config_kwargs(tmp_path)
        self.config = build_config(command, **self.kwargs)
        # Attach future fields after construction so RED reaches role assertions.
        self.config.user_role_removal_mode = mode
        self.config.user_role_removal_max_percent = percent
        self.config.logger = MagicMock(exception_logged=False)
        self.events = []
        self.reads = Counter()
        self.live = {}
        self.read_override = None
        self.delete_failures = {}
        self.add_failures = set()
        self.patch_roles = "fresh"
        for source_id, destination_id in (
            ("src-keep", "dst-keep"),
            ("src-extra", "dst-extra"),
            ("src-second", "dst-second"),
        ):
            source_role = role(source_id)
            destination_role = role(destination_id)
            source_role["relationships"] = {}
            destination_role["relationships"] = {}
            destination_role["attributes"] = deepcopy(source_role["attributes"])
            self.config.state.source["roles"][source_id] = source_role
            self.config.state.destination["roles"][source_id] = destination_role
        for index in range(count):
            source_id, destination_id = f"src-user-{index}", f"dst-user-{index}"
            handle = f"user-{index}@example.invalid"
            self.config.state.source["users"][source_id] = user(source_id, ["src-keep"], "Changed", handle)
            destination = user(destination_id, ["dst-keep", *(extras if index < affected else ())], handle=handle)
            self.config.state.destination["users"][source_id] = deepcopy(destination)
            self.live[destination_id] = deepcopy(destination)
        self.client = MagicMock()
        self.client.get = AsyncMock(side_effect=self.get)
        self.client.post = AsyncMock(side_effect=self.post)
        self.client.patch = AsyncMock(side_effect=self.patch)
        self.client.delete = AsyncMock(side_effect=self.delete)

        async def collect(request, path, **kwargs):
            return (await request(path, **kwargs))["data"]

        self.client.paginated_request = lambda request: lambda path, **kwargs: collect(request, path, **kwargs)
        self.client._init_session = AsyncMock()
        self.client._end_session = AsyncMock()
        self.config.destination_client = self.client
        self.config.source_client = MagicMock(_init_session=AsyncMock(), _end_session=AsyncMock())
        self.handler = ResourcesHandler(self.config)

    async def get(self, path, domain=None, subdomain=None, **kwargs):
        assert domain is None and subdomain is None
        self.events.append(("GET", path))
        if path == "/api/v2/users":
            return {"data": deepcopy(list(self.live.values()))}
        if path == "/api/v2/permissions":
            return {"data": []}
        if path == "/api/v2/current_user":
            return {"data": {"relationships": {"org": {"data": {"id": "destination-org"}}}}}
        if path.startswith("/api/v2/users/"):
            assert len(path.split("/")) == 5, f"Unexpected user detail GET {path}"
            destination_id = path.split("/")[4]
            self.reads[destination_id] += 1
            if self.read_override is not None:
                response = self.read_override(destination_id, self.reads[destination_id], path)
                if response is not None:
                    return deepcopy(response)
            resource = deepcopy(self.live[destination_id])
            return {"data": resource}
        raise AssertionError(f"Unexpected GET {path}")

    async def post(self, path, body, domain=None, subdomain=None, **kwargs):
        assert domain is None and subdomain is None
        self.events.append(("POST", path, deepcopy(body)))
        if path.startswith("/api/v2/roles/"):
            destination_id, role_id = body["data"]["id"], path.split("/")[4]
            if role_id in self.add_failures:
                raise CustomClientHTTPError(MagicMock(status=403, message="Forbidden"))
            self.live[destination_id]["relationships"]["roles"]["data"].append(role(role_id))
            return {}
        assert path == "/api/v2/users"
        resource = deepcopy(body["data"])
        resource["id"] = f"created-{len(self.live)}"
        self.live[resource["id"]] = resource
        return {"data": deepcopy(resource)}

    async def patch(self, path, body, domain=None, subdomain=None, **kwargs):
        assert domain is None and subdomain is None
        self.events.append(("PATCH", path, deepcopy(body)))
        assert path.startswith("/api/v2/users/")
        destination_id = path.split("/")[4]
        self.live[destination_id]["attributes"].update(body["data"]["attributes"])
        resource = deepcopy(self.live[destination_id])
        if self.patch_roles == "omitted":
            resource.pop("relationships", None)
        elif self.patch_roles == "stale":
            resource["relationships"] = {"roles": {"data": [role("dst-keep"), role("dst-extra")]}}
        return {"data": resource}

    async def delete(self, path, domain=None, subdomain=None, body=None, **kwargs):
        assert domain is None and subdomain is None
        assert path.startswith("/api/v2/roles/") and path.endswith("/users")
        assert isinstance(body, dict) and isinstance(body.get("data"), dict)
        destination_id, role_id = body["data"]["id"], path.split("/")[4]
        assert destination_id in self.live
        assert body == {"data": {"id": destination_id, "type": "users"}}
        self.events.append(("DELETE", path, deepcopy(body)))
        if role_id in self.delete_failures:
            raise CustomClientHTTPError(MagicMock(status=self.delete_failures[role_id], message="Removal failed"))
        memberships = self.live[destination_id]["relationships"]["roles"]["data"]
        memberships[:] = [r for r in memberships if r["id"] != role_id]
        return {}

    @property
    def deletions(self):
        return [(event[2]["data"]["id"], event[1].split("/")[4]) for event in self.events if event[0] == "DELETE"]

    def run(self):
        async def apply():
            await self.config.init_async(Command.SYNC)
            await self.handler.init_async()
            await self.handler.apply_resources()
            await self.config.exit_async()

        asyncio.run(apply())

    def stored_roles(self, source_id="src-user-0"):
        return role_ids(self.config.state.destination["users"][source_id])

    def log_text(self):
        return " ".join(str(call) for call in self.config.logger.method_calls).lower()


@pytest.fixture
def population(tmp_path):
    return lambda **kwargs: RoleRemovalRun(tmp_path, **kwargs)


def test_off_has_no_extra_membership_reads_or_deletes(population):
    run = population(mode="off")
    run.run()
    assert run.reads == {}
    assert run.deletions == []
    assert run.client.get.await_count == 0
    assert run.client.patch.await_count == 20
    assert run.stored_roles() == {"dst-keep", "dst-extra"}
    assert not run.config.fatal_error


@pytest.mark.parametrize("percent,blocked", [(5, False), (0, True)])
def test_dry_run_reports_ids_and_cap_without_pretending_success(population, percent, blocked):
    run = population(mode="dry-run", percent=percent)
    run.run()
    assert run.reads["dst-user-0"] >= 1
    assert run.deletions == []
    assert run.stored_roles() == {"dst-keep", "dst-extra"}
    assert run.client.patch.await_count == 20  # Preview is not an ordinary-write dry-run.
    messages = []
    for call in run.config.logger.method_calls:
        if call.args:
            message, *args = call.args
            messages.append((message % tuple(args) if args else str(message)).lower())
    assert any("would" in message and "dst-user-0" in message and "dst-extra" in message for message in messages)
    decisions = ("blocked", "denied", "exceeded", "over cap") if blocked else ("allowed", "approved", "within cap")
    assert any(
        "cap" in message
        and all(re.search(rf"(?<![\w.]){number}(?![\w.])", message) for number in (1, 20, percent))
        and any(decision in message for decision in decisions)
        for message in messages
    )
    assert run.config.fatal_error is blocked


@pytest.mark.parametrize("minimize_reads", [False, True])
@pytest.mark.parametrize("cached_destination_only", [False, True])
def test_apply_removes_managed_extras_not_destination_only_roles(population, minimize_reads, cached_destination_only):
    run = population()
    run.config.state._minimize_reads = minimize_reads
    targets = [run.live["dst-user-0"]]
    if cached_destination_only:
        targets.append(run.config.state.destination["users"]["src-user-0"])
    for target in targets:
        target["relationships"]["roles"]["data"].extend([role("destination-only"), role("src-extra")])
    run.run()
    assert run.deletions == [("dst-user-0", "dst-extra")]
    assert run.stored_roles() == {"dst-keep", "destination-only", "src-extra"}
    assert role_ids(run.live["dst-user-0"]) == {"dst-keep", "destination-only", "src-extra"}
    assert not run.config.fatal_error


@pytest.mark.parametrize(
    "count,affected,percent,allowed",
    [
        (19, 1, 5, False),
        (20, 1, 5, True),
        (216, 10, 5, True),
        (216, 11, 5, False),
        (20, 2, 5, False),
        (100, 29, 29, True),
        (100, 30, 29, False),
        (100, 57, 57, True),
        (1, 1, 0, False),
        (1, 1, 100, True),
    ],
)
def test_cap_floors_counts_distinct_users_and_blocks_every_delete(population, count, affected, percent, allowed):
    run = population(count=count, affected=affected, percent=percent, extras=("dst-extra", "dst-second"))
    run.run()
    assert len(run.deletions) == (affected * 2 if allowed else 0)
    assert run.config.fatal_error is (not allowed)
    assert run.client.patch.await_count == count
    if allowed:
        assert {u for u, _ in run.deletions} == {f"dst-user-{i}" for i in range(affected)}
    else:
        assert "cap" in run.log_text()
        assert run.stored_roles() == {"dst-keep", "dst-extra", "dst-second"}


def test_plan_reads_all_selected_existing_users_before_first_delete(population):
    run = population()
    run.run()
    assert run.deletions
    first_delete = next(i for i, event in enumerate(run.events) if event[0] == "DELETE")
    planned_users = {
        event[1].split("/")[4]
        for event in run.events[:first_delete]
        if event[0] == "GET" and event[1].startswith("/api/v2/users/")
    }
    assert planned_users == {f"dst-user-{i}" for i in range(20)}
    assert run.reads["dst-user-0"] >= 2  # A separate fresh pre-delete recheck.


@pytest.mark.parametrize("skip_failed", [False, True])
@pytest.mark.parametrize("guard", ["empty", "unmapped", "destination-id-as-source", "failed-add"])
def test_unsafe_desired_or_addition_failure_skips_removal(population, guard, skip_failed):
    run = population()
    run.config.skip_failed_resource_connections = skip_failed
    desired = run.config.state.source["users"]["src-user-0"]["relationships"]["roles"]
    if guard == "empty":
        desired["data"] = []
    elif guard == "unmapped":
        desired["data"].append(role("unmapped-source-role"))
    elif guard == "destination-id-as-source":
        # A mapping VALUE is not a valid original source mapping KEY.
        desired["data"].append(role("dst-keep"))
    else:
        desired["data"].append(role("src-second"))
        run.add_failures.add("dst-second")
    run.run()
    assert run.deletions == []
    assert "dst-extra" in run.stored_roles()
    if guard == "failed-add":
        assert run.handler.worker.counter.failure == 1
        assert run.config.state.destination["users"]["src-user-0"]["attributes"]["name"] == "Changed"


@pytest.mark.parametrize("mode", ["apply", "dry-run"])
@pytest.mark.parametrize("failure", ["http", "exception", "missing", "null", "malformed", "missing-id", "wrong-user"])
def test_incomplete_plan_is_fatal_and_blocks_all_removals_despite_callback_catching(population, failure, mode):
    run = population(count=20, affected=2, percent=100, mode=mode)

    def response(destination_id, read_number, path):
        if destination_id != "dst-user-19":
            return None
        if failure == "http":
            raise CustomClientHTTPError(MagicMock(status=503, message="Unavailable"))
        if failure == "exception":
            raise RuntimeError("Unexpected planning error")
        if failure == "missing":
            return {}
        if failure == "null":
            return {"data": None}
        roles = [role("dst-keep"), role("dst-extra")]
        if failure == "malformed":
            roles = "not-a-membership-list"
        elif failure == "missing-id":
            roles = [{"type": "roles"}]
        resource = user("wrong-user" if failure == "wrong-user" else destination_id, [])
        resource["relationships"]["roles"]["data"] = roles
        return {"data": resource}

    run.read_override = response
    run.run()
    assert run.deletions == []
    assert run.config.fatal_error is True
    assert run.client.patch.await_count == 20
    assert run.stored_roles() == {"dst-keep", "dst-extra"}
    assert any(word in run.log_text() for word in ("plan", "membership", "role removal", "role-removal"))


@pytest.mark.parametrize("fresh_roles", [("dst-extra",), (), ("dst-keep",)])
def test_fresh_recheck_protects_last_role_and_can_shrink_plan(population, fresh_roles):
    run = population(percent=100)

    def response(destination_id, read_number, path):
        if destination_id == "dst-user-0" and read_number >= 2:
            run.live[destination_id]["relationships"]["roles"]["data"] = [role(r) for r in fresh_roles]
        return None

    run.read_override = response
    run.run()
    assert run.reads["dst-user-0"] >= 2
    assert run.deletions == []
    assert role_ids(run.live["dst-user-0"]) == set(fresh_roles)


def test_recheck_does_not_expand_frozen_candidate_set(population):
    run = population(extras=("dst-extra", "dst-second"), percent=100)
    run.live["dst-user-0"]["relationships"]["roles"]["data"] = [role("dst-keep"), role("dst-extra")]

    def response(destination_id, read_number, path):
        if destination_id == "dst-user-0" and read_number == 2:
            run.live[destination_id]["relationships"]["roles"]["data"].append(role("dst-second"))
        return None

    run.read_override = response
    run.run()
    assert run.deletions == [("dst-user-0", "dst-extra")]
    assert role_ids(run.live["dst-user-0"]) == {"dst-keep", "dst-second"}
    assert run.stored_roles() == {"dst-keep", "dst-second"}


def test_newly_affected_user_is_not_admitted_after_planning(population):
    run = population()

    injected_target = None

    async def add_after_plan(path, body, domain=None, subdomain=None, **kwargs):
        nonlocal injected_target
        if injected_target is None:
            # Target another, initially unaffected user on the first PATCH, whatever its order.
            injected_target = "dst-user-2" if path.endswith("/dst-user-1") else "dst-user-1"
            source_id = injected_target.replace("dst-", "src-", 1)
            run.live[injected_target]["relationships"]["roles"]["data"].append(role("dst-extra"))
            run.config.state.destination["users"][source_id]["relationships"]["roles"]["data"].append(role("dst-extra"))
        return await run.patch(path, body, domain=domain, subdomain=subdomain, **kwargs)

    run.client.patch.side_effect = add_after_plan
    run.run()
    assert injected_target is not None
    assert run.deletions == [("dst-user-0", "dst-extra")]
    assert "dst-extra" in role_ids(run.live[injected_target])


@pytest.mark.parametrize("patch_roles", ["omitted", "stale"])
def test_successful_removal_persists_without_union_resurrection_and_repeat_converges(population, patch_roles):
    run = population()
    run.patch_roles = patch_roles
    run.run()
    assert run.deletions == [("dst-user-0", "dst-extra")]
    assert run.stored_roles() == {"dst-keep"}
    run.config.state.load_state(Origin.ALL)
    assert run.stored_roles() == {"dst-keep"}
    assert len(run.config.state.source["users"]) == 20  # Source must persist, or the repeat run is vacuous.
    assert "src-user-0" in run.config.state.source["users"]
    run.events.clear()
    run.patch_roles = "fresh"
    run.run()
    counter = run.handler.worker.counter  # init_async replaced the worker: this is the second run's counter.
    assert counter.successes + counter.skipped + counter.failure == 20
    assert counter.failure == 0
    assert not counter.skipped_missing_deps_by_type
    assert run.deletions == []
    assert run.stored_roles() == {"dst-keep"}
    assert not any(event[0] == "POST" for event in run.events)


@pytest.mark.parametrize("status", [403, 404, 500])
@pytest.mark.parametrize("patch_roles", ["omitted", "stale"])
def test_partial_delete_failure_retains_failed_membership_and_retries(population, status, patch_roles):
    run = population(extras=("dst-extra", "dst-second"))

    async def fail_second_delete(path, domain=None, subdomain=None, body=None, **kwargs):
        if run.deletions:
            run.delete_failures[path.split("/")[4]] = status
        return await run.delete(path, domain=domain, subdomain=subdomain, body=body, **kwargs)

    run.client.delete.side_effect = fail_second_delete
    run.patch_roles = patch_roles
    run.run()
    assert set(run.deletions) == {("dst-user-0", "dst-extra"), ("dst-user-0", "dst-second")}
    failed_role = run.deletions[1][1]
    assert run.handler.worker.counter.failure == 1
    assert run.handler.worker.counter.successes == 19
    assert "error removing user" in run.log_text()
    assert run.stored_roles() == {"dst-keep", failed_role}
    assert run.config.state.destination["users"]["src-user-0"]["attributes"]["name"] == "Changed"
    run.config.state.load_state(Origin.ALL)
    assert run.stored_roles() == {"dst-keep", failed_role}
    assert len(run.config.state.source["users"]) == 20  # Source must persist, or the retry is vacuous.
    assert "src-user-0" in run.config.state.source["users"]
    run.delete_failures.clear()
    run.client.delete.side_effect = run.delete
    run.patch_roles = "fresh"
    run.events.clear()
    run.run()
    assert run.deletions == [("dst-user-0", failed_role)]
    assert run.stored_roles() == {"dst-keep"}


def test_filter_selected_population_not_all_stored_users_sets_denominator(population):
    run = population()
    run.config.filters = process_filters([{"type": "users", "name": "id", "value": "src-user-19", "operator": "Not"}])
    run.run()
    assert run.deletions == []  # 19 selected existing users => floor(19 * .05) == 0.
    assert run.config.fatal_error is True
    assert run.client.patch.await_count == 19
    assert run.reads["dst-user-19"] == 0


def test_id_scoped_lazy_state_does_not_dilute_denominator(population, tmp_path):
    run = population()
    run.config.state.dump_state()
    id_file = tmp_path / "ids.json"
    id_file.write_text(json.dumps({"users": [f"src-user-{i}" for i in range(19)]}))
    scoped_kwargs = dict(run.kwargs, minimize_reads=True, id_file=str(id_file))
    scoped = build_config(Command.SYNC, **scoped_kwargs)
    assert len(scoped.state.source["users"]) == 19
    assert scoped.state._minimize_reads is True
    run.config.state = scoped.state
    run.config.id_payload = scoped.id_payload
    run.run()
    assert run.deletions == []
    assert run.config.fatal_error is True
    assert run.client.patch.await_count == 19
    assert run.reads["dst-user-19"] == 0
    assert "src-keep" in run.config.state.destination["roles"]  # Lazy role dependency loaded.


def test_new_creates_are_not_counted_as_selected_existing_users(population):
    run = population(count=19)
    run.config.state.source["users"]["new-source"] = user("new-source", ["src-keep"], "New", "new@example.invalid")
    run.run()
    assert run.deletions == []
    assert run.config.fatal_error is True
    assert any(event[0] == "POST" and event[1] == "/api/v2/users" for event in run.events)
    assert "new-source" in run.config.state.destination["users"]
    assert all(destination_id.startswith("dst-user-") for destination_id in run.reads)


@pytest.mark.parametrize("count,percent,allowed", [(20, 0, False), (19, 5, True)])
def test_handle_matched_user_without_state_is_in_frozen_existing_population(population, count, percent, allowed):
    run = population(count=count, affected=0, percent=percent)
    run.config.state.source["users"]["new-matched"] = user(
        "new-matched", ["src-keep"], "Matched changed", "matched@example.invalid"
    )
    run.live["dst-matched"] = user("dst-matched", ["dst-keep", "dst-extra"], handle="matched@example.invalid")
    assert "new-matched" not in run.config.state.destination["users"]
    run.run()
    assert run.reads["dst-matched"] >= 1
    assert run.deletions == ([("dst-matched", "dst-extra")] if allowed else [])
    expected_roles = {"dst-keep"} if allowed else {"dst-keep", "dst-extra"}
    assert role_ids(run.live["dst-matched"]) == expected_roles
    assert run.stored_roles("new-matched") == expected_roles
    assert run.config.state.destination["users"]["new-matched"]["id"] == "dst-matched"
    assert run.live["dst-matched"]["attributes"]["name"] == "Matched changed"
    assert run.client.patch.await_count == count + 1
    assert not any(event[0] == "POST" and event[1] == "/api/v2/users" for event in run.events)
    assert run.config.fatal_error is (not allowed)
    if allowed:
        first_delete = next(i for i, event in enumerate(run.events) if event[0] == "DELETE")
        planned_users = {event[1] for event in run.events[:first_delete] if event[0] == "GET"}
        assert {f"/api/v2/users/dst-user-{i}" for i in range(count)} <= planned_users
        assert "/api/v2/users/dst-matched" in planned_users
        assert run.reads["dst-matched"] >= 2


def test_dependency_only_users_do_not_activate_removal_without_minimize_reads(population):
    run = population(count=1, percent=100)
    run.config.resources_arg = ["restriction_policies"]
    assert run.config.state._minimize_reads is False
    # A missing user mapping makes the real principal connection add a dependency node.
    del run.config.state.destination["users"]["src-user-0"]
    run.config.state.destination["dashboards"]["src-dashboard"] = {"id": "dst-dashboard"}
    run.config.state.source["restriction_policies"]["dashboard:src-dashboard"] = {
        "id": "dashboard:src-dashboard",
        "type": "restriction_policy",
        "attributes": {"bindings": [{"relation": "editor", "principals": ["user:src-user-0"]}]},
    }
    run.config.state.destination["restriction_policies"]["dashboard:src-dashboard"] = {
        "id": "dashboard:dst-dashboard",
        "type": "restriction_policy",
        "attributes": {"bindings": [{"relation": "editor", "principals": ["user:dst-user-0"]}]},
    }
    graph, missing, _ = run.handler.get_dependency_graph()
    assert graph[("restriction_policies", "dashboard:src-dashboard")] == {("users", "src-user-0")}
    assert not missing
    run.run()
    assert run.reads == {}
    assert run.deletions == []
    assert run.client.patch.await_count == 1  # Dependency really ran, rather than being skipped.
    assert run.live["dst-user-0"]["attributes"]["name"] == "Changed"
    assert role_ids(run.live["dst-user-0"]) == {"dst-keep", "dst-extra"}
    assert run.stored_roles() == {"dst-keep", "dst-extra"}
    assert run.handler.worker.counter.failure == 0
    assert not run.config.fatal_error


def test_resources_scope_excluding_users_performs_no_membership_work(population):
    run = population(percent=100)
    run.config.resources_arg = ["roles"]
    run.run()
    assert run.deletions == []
    assert run.reads == {}
    assert all(event[1] == "/api/v2/permissions" for event in run.events if event[0] == "GET")
    assert run.client.patch.await_count == 0
    assert run.handler.worker.counter.failure == 0
    assert not run.config.fatal_error


@pytest.mark.parametrize("reason", ["cap", "planning"])
def test_cli_returns_nonzero_for_removal_block_but_allows_attributes_and_adds(population, reason):
    run = population(count=19 if reason == "cap" else 20)
    run.config.state.source["users"]["src-user-1"]["relationships"]["roles"]["data"].append(role("src-second"))
    if reason == "planning":

        def fail(destination_id, read_number, path):
            if destination_id == "dst-user-19":
                raise RuntimeError("Cannot complete membership plan")
            return None

        run.read_override = fail
    # Leave the command runner, pre-apply callback, handler and state writes real.
    with patch("datadog_sync.commands.shared.utils.build_config", return_value=run.config):
        result = CliRunner(mix_stderr=False).invoke(cli, ["sync"])
    assert result.exit_code == 1, (result.output, result.exception)
    assert run.config.fatal_error is True
    assert run.deletions == []
    assert run.client.patch.await_count == len(run.config.state.source["users"])
    assert "dst-second" in run.stored_roles("src-user-1")
    assert run.config.state.destination["users"]["src-user-0"]["attributes"]["name"] == "Changed"


def test_build_config_role_removal_defaults_are_off_and_five(tmp_path):
    config = build_config(Command.SYNC, **config_kwargs(tmp_path))
    assert config.user_role_removal_mode == "off"
    assert config.user_role_removal_max_percent == 5


@pytest.mark.parametrize("mode", ["off", "dry-run", "apply"])
@pytest.mark.parametrize("percent", [0, 5, 100])
def test_build_config_preserves_explicit_role_removal_settings(tmp_path, mode, percent):
    config = build_config(
        Command.SYNC,
        **config_kwargs(tmp_path),
        user_role_removal_mode=mode,
        user_role_removal_max_percent=percent,
    )
    assert config.user_role_removal_mode == mode
    assert config.user_role_removal_max_percent == percent


@pytest.mark.parametrize("mode", ["off", "dry-run", "apply"])
@pytest.mark.parametrize("percent", [0, 5, 100])
@pytest.mark.parametrize("command", ["sync", "migrate"])
def test_cli_accepts_and_forwards_role_removal_options(mode, percent, command):
    command_module = importlib.import_module(f"datadog_sync.commands.{command}")
    with patch.object(command_module, "run_cmd") as run_cmd:
        result = CliRunner(mix_stderr=False).invoke(
            cli, [command, f"--user-role-removal-mode={mode}", f"--user-role-removal-max-percent={percent}"]
        )
    assert result.exit_code == 0, (result.stderr, result.exception)
    assert run_cmd.call_args.kwargs["user_role_removal_mode"] == mode
    assert run_cmd.call_args.kwargs["user_role_removal_max_percent"] == percent


def test_cli_role_removal_defaults_are_off_and_five():
    sync_module = importlib.import_module("datadog_sync.commands.sync")
    with patch.object(sync_module, "run_cmd") as run_cmd:
        result = CliRunner(mix_stderr=False).invoke(cli, ["sync"])
    assert result.exit_code == 0
    assert run_cmd.call_args.kwargs["user_role_removal_mode"] == "off"
    assert run_cmd.call_args.kwargs["user_role_removal_max_percent"] == 5


@pytest.mark.parametrize(
    "option,value,error",
    [
        ("mode", "invalid", "invalid value"),
        ("max-percent", "-1", "invalid value"),
        ("max-percent", "101", "invalid value"),
        ("max-percent", "1.5", "integer"),
        ("max-percent", "abc", "integer"),
    ],
)
def test_cli_rejects_invalid_role_removal_options_before_execution(option, value, error):
    sync_module = importlib.import_module("datadog_sync.commands.sync")
    with patch.object(sync_module, "run_cmd") as run_cmd:
        result = CliRunner(mix_stderr=False).invoke(cli, ["sync", f"--user-role-removal-{option}={value}"])
    assert result.exit_code == 2
    assert "no such option" not in result.stderr.lower()
    assert f"--user-role-removal-{option}" in result.stderr.lower()
    assert "invalid value" in result.stderr.lower()
    assert error in result.stderr.lower()
    run_cmd.assert_not_called()


def test_unchanged_selected_users_still_count_toward_cap(population):
    run = population()
    for index in range(1, 20):
        source_user = run.config.state.source["users"][f"src-user-{index}"]
        source_user["attributes"]["name"] = "Original"
        # Fixture-only: embedded role name must match the mapped destination role, or DeepDiff reports churn.
        source_user["relationships"]["roles"]["data"][0]["attributes"]["name"] = "dst-keep"
    run.run()
    assert run.deletions == [("dst-user-0", "dst-extra")]
    assert not run.config.fatal_error
    assert run.client.patch.await_count == 1


def test_fresh_membership_plan_detects_extras_absent_from_cached_state(population):
    run = population()
    run.config.state.destination["users"]["src-user-0"]["relationships"]["roles"]["data"] = [role("dst-keep")]
    for resource in run.config.state.source["users"].values():
        resource["attributes"]["name"] = "Original"
    run.run()
    assert run.deletions == [("dst-user-0", "dst-extra")]
    assert run.stored_roles() == {"dst-keep"}
    assert role_ids(run.live["dst-user-0"]) == {"dst-keep"}


@pytest.mark.parametrize("failure", ["missing", "null", "http404", "http500", "exception", "malformed", "wrong-user"])
def test_invalid_fresh_recheck_never_uses_cached_memberships_to_delete(population, failure):
    run = population()

    def response(destination_id, read_number, path):
        if destination_id != "dst-user-0" or read_number < 2:
            return None
        if failure.startswith("http"):
            raise CustomClientHTTPError(MagicMock(status=int(failure[4:]), message="Recheck failed"))
        if failure == "exception":
            raise RuntimeError("Unexpected recheck error")
        if failure == "missing":
            return {}
        if failure == "null":
            return {"data": None}
        resource = deepcopy(run.live[destination_id])
        if failure == "malformed":
            resource["relationships"]["roles"]["data"] = "not-a-membership-list"
        else:
            resource["id"] = "wrong-user"
        return {"data": resource}

    run.read_override = response
    run.run()
    assert run.reads["dst-user-0"] >= 2
    assert not any(destination_id == "dst-user-0" for destination_id, _ in run.deletions)
    assert role_ids(run.live["dst-user-0"]) == {"dst-keep", "dst-extra"}
    assert run.stored_roles() == {"dst-keep", "dst-extra"}


@pytest.mark.parametrize("mode", ["dry-run", "apply"])
def test_diffs_shared_pre_apply_hooks_do_not_plan_or_delete_memberships(population, mode):
    run = population(mode=mode, percent=100, command=Command.DIFFS)
    # Diffs runs shared pre-apply hooks even though it must not plan removals.

    async def diffs():
        await run.config.init_async(Command.DIFFS)
        await run.handler.init_async()
        await run.handler.diffs()
        await run.config.exit_async()

    asyncio.run(diffs())
    assert run.reads == {}
    assert run.deletions == []
    assert run.client.get.await_count == 0
    assert run.client.post.await_count == 0
    assert run.client.patch.await_count == 0
    assert run.stored_roles() == {"dst-keep", "dst-extra"}
    assert role_ids(run.live["dst-user-0"]) == {"dst-keep", "dst-extra"}
    assert not run.config.fatal_error


def test_confirmed_addition_precedes_removal_and_survives_omitted_patch_roles(population):
    run = population()
    run.config.state.source["users"]["src-user-0"]["relationships"]["roles"]["data"].append(role("src-second"))
    run.patch_roles = "omitted"
    run.run()
    assert run.deletions == [("dst-user-0", "dst-extra")]
    assert run.stored_roles() == {"dst-keep", "dst-second"}
    assert role_ids(run.live["dst-user-0"]) == {"dst-keep", "dst-second"}
    addition = next(i for i, e in enumerate(run.events) if e[0] == "POST" and "/roles/dst-second/users" in e[1])
    removal = next(i for i, e in enumerate(run.events) if e[0] == "DELETE")
    assert addition < removal
