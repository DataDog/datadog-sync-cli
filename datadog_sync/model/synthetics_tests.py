# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

from __future__ import annotations

import aiohttp
import certifi
import json
import ssl
from collections import defaultdict
from copy import deepcopy
from typing import TYPE_CHECKING, Optional, List, Dict, Tuple, cast
from yarl import URL

from datadog_sync.constants import Command, Origin
from datadog_sync.utils.base_resource import BaseResource, ResourceConfig, ResourceConnectionResult, TaggingConfig
from datadog_sync.utils.resource_utils import find_attr, SkipResource
from datadog_sync.utils.synthetics_binaries import (
    TEST_FILE_MAX_BYTES,
    get_stager,
    test_file_key,
    sanitize_binary_errors,
)
from datadog_sync.model.synthetics_mobile_applications_versions import SyntheticsMobileApplicationsVersions

if TYPE_CHECKING:
    from datadog_sync.utils.custom_client import CustomClient

_FILE_DOWNLOAD_PATH = "/api/v2/synthetics/tests/{}/files/download"


class SyntheticsTests(BaseResource):
    resource_type = "synthetics_tests"
    resource_config = ResourceConfig(
        resource_connections={
            "synthetics_tests": ["steps.params.subtestPublicId"],
            "synthetics_private_locations": ["locations"],
            "synthetics_global_variables": [
                "config.configVariables.id",
                "config.variables.id",
            ],
            "roles": [
                "options.restricted_roles",
                "options.bindings.principals",
            ],
            "rum_applications": ["options.rumSettings.applicationId"],
            "synthetics_mobile_applications": [
                "options.mobileApplication.applicationId",
                "options.mobileApplication.referenceId",
            ],
            "synthetics_mobile_applications_versions": [
                "mobileApplicationsVersions",
                "options.mobileApplication.referenceId",
            ],
            "users": ["options.bindings.principals"],
            "teams": ["options.bindings.principals"],
        },
        base_path="/api/v1/synthetics/tests",
        excluded_attributes=[
            "options.bits_ai_auto_investigate",
            "created_at",
            "creator",
            "created_by",
            "deleted_at",
            "mobileApplicationsVersions",
            "modified_at",
            "modified_by",
            "monitor_id",
            "org_id",
            "public_id",
            "overall_state",
            "overall_state_modified",
            "status",  # Exclude status to prevent overwriting manual changes during sync
            "stepCount",
            "steps.public_id",
        ],
        deep_diff_config={
            "ignore_order": True,
            "exclude_regex_paths": [r".*\['bucketKey'\]"],
        },
        non_nullable_attr=[
            "options.monitor_options.on_missing_data",
            "options.monitor_options.notify_audit",
            "options.monitor_options.new_host_delay",
            "options.monitor_options.include_tags",
            "steps",
        ],
        null_values={
            "on_missing_data": ["show_no_data"],
            "notify_audit": [False],
            "new_host_delay": [300],
            "include_tags": [True],
            "steps": [[]],
        },
        tagging_config=TaggingConfig(path="tags"),
        resource_mapping_key="metadata.disaster_recovery.source_public_id",
    )
    # Additional SyntheticsTests specific attributes
    browser_test_path: str = "/api/v1/synthetics/tests/browser/{}"
    api_test_path: str = "/api/v1/synthetics/tests/api/{}"
    mobile_test_path: str = "/api/v1/synthetics/tests/mobile/{}"
    network_test_path: str = "/api/v2/synthetics/tests/network/{}"
    network_base_path: str = "/api/v2/synthetics/tests/network"
    network_delete_path: str = "/api/v2/synthetics/tests/bulk-delete"
    current_user_path: str = "/api/v2/current_user"
    org_principal: Optional[str] = None
    get_params = {"include_metadata": "true"}

    def __init__(self, config):
        super().__init__(config)
        self.versions: Optional[List[Dict]] = None

    @staticmethod
    def _unwrap_network_response(resp: Dict) -> Dict:
        """Unwrap a v2 network test response into a flat resource dict."""
        resource = resp["data"]["attributes"]
        resource["public_id"] = resp["data"]["id"]
        resource["type"] = "network"
        return resource

    @staticmethod
    def _wrap_network_request(resource: Dict) -> Dict:
        """Wrap a flat resource dict into a v2 network test request body."""
        resource.pop("public_id", None)
        return {"data": {"attributes": resource, "type": "network"}}

    async def _get_test(self, client: CustomClient, test_type: str, public_id: str) -> Dict:
        """Fetch a single test, handling v2 envelope for network tests."""
        if test_type == "network":
            resp = await client.get(self.network_test_path.format(public_id), params=self.get_params)
            return self._unwrap_network_response(resp)
        path = self.resource_config.base_path + f"/{test_type}/{public_id}"
        return await client.get(path, params=self.get_params)

    async def _create_test(self, client: CustomClient, test_type: str, resource: Dict) -> Dict:
        """Create a test, handling v2 envelope for network tests."""
        if test_type == "network":
            body = self._wrap_network_request(resource)
            resp = await client.post(self.network_base_path, body)
            return self._unwrap_network_response(resp)
        return await client.post(self.resource_config.base_path + f"/{test_type}", resource)

    async def _update_test(self, client: CustomClient, public_id: str, resource: Dict) -> Dict:
        """Update a test, handling v2 envelope for network tests."""
        if resource.get("type") == "network":
            body = self._wrap_network_request(resource)
            resp = await client.put(self.network_base_path + f"/{public_id}", body)
            return self._unwrap_network_response(resp)
        return await client.put(self.resource_config.base_path + f"/{public_id}", resource)

    async def _delete_test(self, client: CustomClient, test_type: str, public_id: str) -> None:
        """Delete a test, handling v2 envelope for network tests."""
        if test_type == "network":
            body = {
                "data": {
                    "type": "delete_tests_request",
                    "attributes": {"public_ids": [public_id]},
                }
            }
            await client.post(self.network_delete_path, body)
        else:
            body = {"public_ids": [public_id]}
            await client.post(self.resource_config.base_path + "/delete", body)

    async def _ensure_mobile_versions_loaded(self, client: CustomClient) -> List[Dict]:
        if self.versions is None:
            versions_resource = SyntheticsMobileApplicationsVersions(self.config)
            self.versions = await versions_resource.get_resources(client)
        return self.versions

    async def get_resources(self, client: CustomClient) -> List[Dict]:
        resp = await client.get(
            self.resource_config.base_path,
            params=self.get_params,
        )
        await self._ensure_mobile_versions_loaded(client)
        return resp["tests"]

    async def map_existing_resources(self) -> None:
        resp = await self.config.destination_client.get(
            self.resource_config.base_path,
            params=self.get_params,
        )
        self._existing_resources_map = {}
        for resource in resp["tests"]:
            key = self.get_resource_mapping_key(resource)
            if key is not None:
                self._existing_resources_map[key] = resource

    async def import_resource(self, _id: Optional[str] = None, resource: Optional[Dict] = None) -> Tuple[str, Dict]:
        source_client = self.config.source_client
        if _id:
            try:
                resource = await source_client.get(
                    self.browser_test_path.format(_id),
                    params=self.get_params,
                )
            except Exception:
                try:
                    resource = await source_client.get(
                        self.api_test_path.format(_id),
                        params=self.get_params,
                    )
                except Exception:
                    try:
                        resource = await source_client.get(
                            self.mobile_test_path.format(_id),
                            params=self.get_params,
                        )
                    except Exception:
                        resp = await source_client.get(
                            self.network_test_path.format(_id),
                            params=self.get_params,
                        )
                        resource = self._unwrap_network_response(resp)

        resource = cast(dict, resource)
        _id = resource["public_id"]
        if resource.get("type") == "browser":
            resource = await source_client.get(
                self.browser_test_path.format(_id),
                params=self.get_params,
            )
        elif resource.get("type") == "api":
            resource = await source_client.get(
                self.api_test_path.format(_id),
                params=self.get_params,
            )
        elif resource.get("type") == "mobile":
            resource = await source_client.get(
                self.mobile_test_path.format(_id),
                params=self.get_params,
            )
            mobile_versions = await self._ensure_mobile_versions_loaded(source_client)
            versions = [
                i["id"]
                for i in mobile_versions
                if i["application_id"] == resource["options"]["mobileApplication"]["applicationId"]
            ]
            resource["mobileApplicationsVersions"] = list(set(versions))
            if (
                getattr(self.config, "stage_synthetics_binaries", False) is True
                and self.config.command == Command.IMPORT.value
            ):
                mobile = resource["options"]["mobileApplication"]
                if mobile.get("referenceType") == "latest":
                    referenced = [
                        v["id"]
                        for v in mobile_versions
                        if v["application_id"] == mobile["applicationId"] and v.get("is_latest")
                    ]
                    if len(referenced) != 1:
                        get_stager(self.config).unresolved_references = True
                        self.config.logger.warning(
                            f"Cannot stage mobile binary for test {_id}: could not resolve current latest version"
                        )
                        referenced = []
                else:
                    referenced = [mobile["referenceId"]]
                resource["mobileApplicationsVersions"] = referenced
                versions_model = SyntheticsMobileApplicationsVersions(self.config)
                for version_id in referenced:
                    await versions_model.stage_version(version_id)
        elif resource.get("type") == "network":
            resp = await source_client.get(
                self.network_test_path.format(_id),
                params=self.get_params,
            )
            resource = self._unwrap_network_response(resp)

        resource = cast(dict, resource)
        if (
            getattr(self.config, "stage_synthetics_binaries", False) is True
            and self.config.command == Command.IMPORT.value
        ):
            await self._stage_files(resource)
        return f"{resource['public_id']}#{resource['monitor_id']}", resource

    async def pre_resource_action_hook(self, _id, resource: Dict) -> None:
        if _id in self.config.state.destination[self.resource_type]:
            destination = self.config.state.destination[self.resource_type][_id]
            self._replace_variable_public_id(resource, _id.split("#")[0], destination["public_id"])

        # Inject metadata.disaster_recovery so diff/sync compares source status with
        # destination's metadata.disaster_recovery.source_status and triggers update when they differ.
        source = self.config.state.source[self.resource_type].get(_id, resource)
        source_public_id = source.get("public_id", "")
        source_status = source.get("status") or "live"
        resource.setdefault("metadata", {})["disaster_recovery"] = {
            "source_public_id": source_public_id,
            "source_status": source_status,
        }

        # org: principals in options.bindings must be remapped from the
        # source org UUID to the destination org UUID; otherwise the destination API
        # rejects the update with "cross-org principals are not supported".
        # Mirrors the pattern in monitors.py, but synthetics tests carry this data
        # under options.bindings rather than a top-level restriction_policy key.
        if self.org_principal and resource.get("options"):
            for binding in resource["options"].get("bindings") or []:
                for i, principal in enumerate(binding.get("principals") or []):
                    if principal.startswith("org:"):
                        binding["principals"][i] = self.org_principal
                        break

    async def pre_apply_hook(self) -> None:
        # Only fetch destination org UUID when at least one source test carries
        # options.bindings. Policy-free syncs skip the API call and don't
        # inherit a failure dependency on /api/v2/current_user.
        self.org_principal = await self._fetch_destination_org_principal(
            has_policy=lambda r: bool(r.get("options", {}).get("bindings")),
            current_user_path=self.current_user_path,
        )

    @staticmethod
    def _replace_variable_public_id(resource: Dict, source_public_id: str, dest_public_id: str) -> bool:
        """Rewrite variable pattern/example to use the destination test's public_id.

        Variables can embed the test's public_id in their pattern and example fields
        (e.g. email variables use <public_id>.<random>@synthetics.dtdg.co for routing,
        and other variables may reference {{ public-id }}). When a test is synced, these
        fields still contain the source public_id and must be updated to match the
        destination test.

        Returns True if any replacements were made.
        """
        replaced = False
        for var in resource.get("config", {}).get("variables", []):
            if "pattern" in var and source_public_id in var["pattern"]:
                var["pattern"] = var["pattern"].replace(source_public_id, dest_public_id)
                replaced = True
            if "example" in var and source_public_id in var["example"]:
                var["example"] = var["example"].replace(source_public_id, dest_public_id)
                replaced = True
        return replaced

    @staticmethod
    def _get_file_lists_with_bucket_keys(resource: Dict) -> List[Tuple[List, str]]:
        """Return (files_list, bucket_key_prefix) for all file lists that contain files with a bucketKey.

        Covers:
        - API test request files: config.request.files[] (prefix: api-upload-file)
        - Multistep API test step files: config.steps[].request.files[] (prefix: api-upload-file)
        - Browser test step files: steps[].params.files[] (prefix: browser-upload-file-step)
        """
        result = []
        request_files = resource.get("config", {}).get("request", {}).get("files", [])
        if any("bucketKey" in f for f in request_files):
            result.append((request_files, "api-upload-file"))
        for step in resource.get("config", {}).get("steps", []):
            step_files = step.get("request", {}).get("files", [])
            if any("bucketKey" in f for f in step_files):
                result.append((step_files, "api-upload-file"))
        for step in resource.get("steps", []):
            step_files = step.get("params", {}).get("files", [])
            if any("bucketKey" in f for f in step_files):
                result.append((step_files, "browser-upload-file-step"))
        return result

    async def _stage_files(self, resource: Dict) -> None:
        stager = get_stager(self.config)
        public_id = resource["public_id"]
        for files, _prefix in self._get_file_lists_with_bucket_keys(resource):
            for file in files:
                bucket_key = file.get("bucketKey")
                if not bucket_key:
                    continue
                key = test_file_key(public_id, bucket_key)
                stager.queue(key, _FILE_DOWNLOAD_PATH.format(public_id), {"bucketKey": bucket_key})

    async def _download_file(self, source_public_id: str, bucket_key: str) -> bytes:
        if getattr(self.config, "stage_synthetics_binaries", False) is True:
            storage = self.config.state.blob_storage
            key = test_file_key(source_public_id, bucket_key)
            size = storage.blob_size(key)
            if size is None:
                raise SkipResource(source_public_id, self.resource_type, "file not staged")
            if size > TEST_FILE_MAX_BYTES:
                reason = f"test file exceeds {TEST_FILE_MAX_BYTES} byte limit"
                self.config.logger.error(reason)
                raise SkipResource(source_public_id, self.resource_type, reason)
            return storage.read_blob_range(key, 0, TEST_FILE_MAX_BYTES - 1)
        return await self._download_file_legacy(source_public_id, bucket_key)

    @sanitize_binary_errors
    async def _download_file_legacy(self, source_public_id: str, bucket_key: str) -> bytes:
        """Download a file from the source org via the presigned URL endpoint."""
        source_client = self.config.source_client
        resp = await source_client.post(
            _FILE_DOWNLOAD_PATH.format(source_public_id),
            {"bucketKey": bucket_key},
            redact_errors=True,
        )
        if isinstance(resp, dict):
            presigned_url = resp["url"]
        else:
            presigned_url = resp.strip('"')

        ssl_context = ssl.create_default_context(cafile=certifi.where())
        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(ssl=ssl_context), trust_env=source_client.trust_env
        ) as session:
            async with session.get(URL(presigned_url, encoded=True)) as response:
                return await response.read()

    async def _replicate_files(self, source_public_id: str, resource: Dict) -> None:
        """Download files from source and inject content inline.

        The create/update API stores the file in R2 and generates a new
        bucketKey for the destination. Staged-file failures skip the test;
        legacy download failures remove the file from the payload.
        """
        for files_list, _prefix in self._get_file_lists_with_bucket_keys(resource):
            to_remove = []
            for file_dict in files_list:
                bucket_key = file_dict.get("bucketKey", "")
                if not bucket_key:
                    continue
                try:
                    raw = await self._download_file(source_public_id, bucket_key)
                    content = json.loads(raw)
                    file_dict.pop("bucketKey")
                    file_dict["content"] = content
                    file_dict["size"] = len(content)
                except SkipResource:
                    raise
                except Exception as e:
                    if getattr(self.config, "stage_synthetics_binaries", False) is True:
                        raise SkipResource(
                            source_public_id, self.resource_type, f"staged file unavailable: {type(e).__name__}"
                        ) from None
                    self.config.logger.error(
                        f"Failed to download file {bucket_key} from source test {source_public_id}; "
                        f"removing file from payload. Error: {type(e).__name__}"
                    )
                    to_remove.append(file_dict)
            for f in to_remove:
                files_list.remove(f)

    async def create_resource(self, _id: str, resource: Dict) -> Tuple[str, Dict]:
        destination_client = self.config.destination_client
        test_type = resource["type"]
        resource.pop("mobileApplicationsVersions", None)

        # If a destination test already carries this source_public_id, adopt it into
        # state and update, this prevents duplicate orphans when a prior sync's POST succeeded
        # server-side but the client saw a 5xx and never persisted the destination id.
        existing_key = self.get_resource_mapping_key(resource)
        if existing_key and existing_key in self._existing_resources_map:
            self.config.state.destination[self.resource_type][_id] = self._existing_resources_map[existing_key]
            return await self.update_resource(_id, resource)

        # Force status to "paused" for new tests to prevent immediate execution
        # on destination during failover scenarios. Status can be manually changed after creation.
        resource["status"] = "paused"

        source_public_id = _id.split("#")[0]

        await self._replicate_files(source_public_id, resource)

        resp = await self._create_test(destination_client, test_type, resource)

        # Fix variables that embed the source public_id.
        dest_public_id = resp["public_id"]
        needs_update = False
        if source_public_id != dest_public_id:
            needs_update = self._replace_variable_public_id(resource, source_public_id, dest_public_id)

        if needs_update:
            resp = await self._update_test(destination_client, dest_public_id, resource)

        # Persist metadata in state so destination JSON has it and diffs compare correctly.
        if resource.get("metadata"):
            resp.setdefault("metadata", {}).update(deepcopy(resource["metadata"]))
        return _id, resp

    async def update_resource(self, _id: str, resource: Dict) -> Tuple[str, Dict]:
        destination_client = self.config.destination_client
        resource.pop("mobileApplicationsVersions", None)

        source_public_id = _id.split("#")[0]
        dest_public_id = self.config.state.destination[self.resource_type][_id]["public_id"]
        self._replace_variable_public_id(resource, source_public_id, dest_public_id)

        await self._replicate_files(source_public_id, resource)

        resp = await self._update_test(destination_client, dest_public_id, resource)
        # Persist metadata in state so destination JSON has it and diffs compare correctly.
        if resource.get("metadata"):
            resp.setdefault("metadata", {}).update(deepcopy(resource["metadata"]))
        return _id, resp

    async def delete_resource(self, _id: str) -> None:
        destination_client = self.config.destination_client
        dest_resource = self.config.state.destination[self.resource_type][_id]
        await self._delete_test(destination_client, dest_resource.get("type"), dest_resource["public_id"])

    def connect_resources(self, _id: str, resource: Dict) -> ResourceConnectionResult:
        """Drop-aware override.

        All non-access-control connections (private locations, subtests, global variables,
        rum/mobile apps) keep the generic find_attr/connect_id path. The flat
        `options.restricted_roles` list and the `options.bindings.principals`
        composites go through the shared drop-aware filters so permanently-stale references
        can be dropped (under --drop-unresolvable-principals) while an emptied binding/list
        still hard-fails as an access-elevation guard.
        """
        if not self.resource_config.resource_connections:
            return ResourceConnectionResult()

        failed_connections_dict = defaultdict(list)
        for resource_to_connect, attrs in self.resource_config.resource_connections.items():
            for attr_connection in attrs:
                if attr_connection in ("options.restricted_roles", "options.bindings.principals"):
                    continue  # handled by the drop-aware filters below
                c = find_attr(attr_connection, resource_to_connect, resource, self.connect_id)
                if c:
                    failed_connections_dict[resource_to_connect].extend(c)

        empty_risk = False
        options = resource.get("options")
        if options:
            principal_failed, binding_risk = self._filter_stale_binding_principals(_id, options.get("bindings"))
            for rt, ids in principal_failed.items():
                failed_connections_dict[rt].extend(ids)
            empty_risk = empty_risk or binding_risk

        role_failed, roles_risk = self._filter_stale_flat_roles(_id, options, "restricted_roles")
        if role_failed:
            failed_connections_dict["roles"].extend(role_failed)
        empty_risk = empty_risk or roles_risk

        return ResourceConnectionResult(
            empty_binding_escalation=self._raise_connection_error_if_any(_id, failed_connections_dict, empty_risk)
        )

    def connect_id(self, key: str, r_obj: Dict, resource_to_connect: str) -> Optional[List[str]]:
        failed_connections: List[str] = []
        if resource_to_connect == "synthetics_private_locations":
            pl = self.config.resources["synthetics_private_locations"]
            resources = self.config.state.destination[resource_to_connect]
            failed_connections = []

            for i, _id in enumerate(r_obj[key]):
                if pl.pl_id_regex.match(_id):
                    if _id in resources:
                        r_obj[key][i] = resources[_id]["id"]
                    else:
                        failed_connections.append(_id)
            return failed_connections
        elif resource_to_connect == "synthetics_tests":
            found = False
            for k in self.config.state.synthetics_test_keys(Origin.DESTINATION):
                if k.startswith(r_obj[key]):
                    self.config.state.ensure_resource_loaded("synthetics_tests", k)
                    v = self.config.state.destination[resource_to_connect].get(k)
                    if v is None:
                        continue
                    r_obj[key] = v["public_id"]
                    found = True
                    break
            if not found:
                failed_connections.append(r_obj[key])
            return failed_connections
        elif resource_to_connect == "rum_applications":
            resources = self.config.state.destination[resource_to_connect]
            _id = str(r_obj[key])
            if _id in resources:
                dest_rum_app = resources[_id]
                type_attr = type(r_obj[key])
                r_obj[key] = type_attr(dest_rum_app["id"])
                if "clientTokenId" in r_obj:
                    api_key_id = dest_rum_app.get("attributes", {}).get("api_key_id")
                    if api_key_id is not None:
                        r_obj["clientTokenId"] = api_key_id
            else:
                failed_connections.append(_id)
            return failed_connections
        elif resource_to_connect == "synthetics_mobile_applications" and key == "referenceId":
            # referenceId is an application ID only when referenceType is "latest".
            if r_obj.get("referenceType") == "latest":
                return super(SyntheticsTests, self).connect_id(key, r_obj, resource_to_connect)
            return []
        elif resource_to_connect == "synthetics_mobile_applications_versions" and key == "referenceId":
            # referenceId is a version ID only when referenceType is not "latest".
            if r_obj.get("referenceType") == "latest":
                return []
            return super(SyntheticsTests, self).connect_id(key, r_obj, resource_to_connect)
        elif key == "principals":
            # Remap user:/role:/team: principals in options.bindings.
            # org: principals are handled in pre_resource_action_hook before this runs.
            # Each resource_to_connect pass handles only its type; other types pass through silently.
            # Mirrors the pattern in monitors.py.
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
            return super(SyntheticsTests, self).connect_id(key, r_obj, resource_to_connect)

    def extract_source_ids(self, key: str, r_obj: Dict, resource_to_connect: str) -> Optional[List[str]]:
        # Mirror of connect_id -- keep in sync when connect_id changes.
        # Intentionally UNAFFECTED by --drop-unresolvable-principals: must keep returning
        # every referenced id (including ones connect_resources will later drop) so
        # --minimize-reads lazy-loading can look them up in source to make the drop decision.
        # Only synthetics_private_locations and mobile application versions need special handling.
        # rum_applications, synthetics_tests (subtests), synthetics_global_variables, roles, and
        # synthetics_mobile_applications (applicationId key) all use plain IDs at the leaf —
        # base extract_source_ids handles them. For synthetics_tests subtests, _dep_in_source_state
        # handles composite key prefix matching ('{public_id}#{monitor_id}' keys).
        if resource_to_connect == "synthetics_private_locations":
            pl = self.config.resources["synthetics_private_locations"]
            return [str(_id) for _id in r_obj[key] if pl.pl_id_regex.match(str(_id))]
        elif resource_to_connect == "synthetics_mobile_applications" and key == "referenceId":
            # referenceId is an application ID only when referenceType is "latest".
            if r_obj.get("referenceType") == "latest":
                return super(SyntheticsTests, self).extract_source_ids(key, r_obj, resource_to_connect)
            return []
        elif resource_to_connect == "synthetics_mobile_applications_versions" and key == "referenceId":
            # referenceId is a version ID only when referenceType is not "latest".
            if r_obj.get("referenceType") == "latest":
                return []
            return super(SyntheticsTests, self).extract_source_ids(key, r_obj, resource_to_connect)
        elif key == "principals":
            # Mirror of connect_id principals branch — extract only source IDs whose
            # prefix maps to the requested resource_to_connect type.
            type_map = {"user": "users", "role": "roles", "team": "teams"}
            return [
                _id
                for p in r_obj[key]
                for _type, _id in [p.split(":", 1)]
                if type_map.get(_type) == resource_to_connect
            ]
        return super(SyntheticsTests, self).extract_source_ids(key, r_obj, resource_to_connect)
