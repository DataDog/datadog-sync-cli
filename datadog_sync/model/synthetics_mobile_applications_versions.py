# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

from __future__ import annotations

import aiohttp
import base64
import certifi
import hashlib
import ssl
from typing import Optional, List, Dict, Tuple, cast

from datadog_sync.constants import Origin
from datadog_sync.utils.base_resource import BaseResource, ResourceConfig
from datadog_sync.model.synthetics_mobile_applications import _read_shared_mobile_resource
from datadog_sync.utils.custom_client import CustomClient
from datadog_sync.utils.resource_utils import SkipResource
from datadog_sync.utils.synthetics_binaries import get_stager, mobile_version_key


SHARED_MOBILE_APPLICATION_VERSIONS = {
    "00000000-0000-0000-0000-000000000001": "00000000-0000-0000-0000-000000000000",
    "00000000-0000-0000-0000-000000000011": "00000000-0000-0000-0000-000000000010",
}


class SyntheticsMobileApplicationsVersions(BaseResource):
    resource_type = "synthetics_mobile_applications_versions"
    resource_config = ResourceConfig(
        base_path="/api/unstable/synthetics/mobile/applications/versions",
        resource_connections={
            "synthetics_mobile_applications": ["application_id"],
        },
        excluded_attributes=[
            "id",
            "created_at",
            "extracted_metadata",
            "file_name",
        ],
        skip_resource_mapping=True,
    )
    # Additional Synthetics Mobile Applications Versions specific attributes
    applications_path = "/api/unstable/synthetics/mobile/applications"

    async def get_resources(self, client: CustomClient) -> List[Dict]:
        """
        Mobile Application Versions don't have a list endpoint of their own
        """
        resp = await client.get(self.applications_path)

        resources = []
        for application in resp["applications"]:
            for version in application["versions"]:
                _id = version["id"]
                resource = await client.get(self.resource_config.base_path + f"/{_id}")
                resources.append(resource)
        return resources

    async def import_resource(self, _id: Optional[str] = None, resource: Optional[Dict] = None) -> Tuple[str, Dict]:
        if _id:
            source_client = self.config.source_client
            resource = await source_client.get(self.resource_config.base_path + f"/{_id}")

        resource = cast(dict, resource)
        if (
            getattr(self.config, "stage_synthetics_binaries", False) is True
            and "synthetics_tests" not in self.config.resources_arg
        ):
            await self._stage_from_stored_tests(resource)
        return resource["id"], resource

    async def pre_resource_action_hook(self, _id, resource: Dict) -> None:
        if _id in SHARED_MOBILE_APPLICATION_VERSIONS:
            # Adopt before diffing: old clones can have identical metadata while
            # still mapping to the wrong ID for dependent mobile tests.
            _, destination = await _read_shared_mobile_resource(
                self.config.destination_client,
                self.resource_config.base_path,
                _id,
                SHARED_MOBILE_APPLICATION_VERSIONS[_id],
            )
            self.config.state.destination[self.resource_type][_id] = destination
            raise SkipResource(
                _id, self.resource_type, "Shared default application version already exists on destination"
            )

    async def pre_apply_hook(self) -> None:
        pass

    async def _create_mobile_version(self, _id: str, resource: Dict) -> Tuple[str, str]:
        """
        Before creating the version we need to upload the mobile applicaiton
        """
        self.config.logger.debug(f"create mobile app for resource: {_id}")

        ssl_context = ssl.create_default_context(cafile=certifi.where())
        staged = getattr(self.config, "stage_synthetics_binaries", False) is True
        if staged:
            storage = self.config.state.blob_storage
            blob_key = mobile_version_key(_id)
            app_size = storage.blob_size(blob_key)
            if app_size is None:
                raise SkipResource(_id, self.resource_type, "file not staged")
        else:
            # Source downloads remain reachable only with staging disabled for legacy compatibility.
            blob = await self._download_mobile_version_legacy(_id)
            app_size = len(blob)
        self.config.logger.debug(f"app_size: {app_size}")

        # chunk size, 5 MB is the minimum or googleapis throws errors, 10 MB recommended by synthetics team
        chunk_size = 1024 * 1024 * 10

        # calculate parts
        parts = {
            "appSize": app_size,
            "parts": [],
        }
        num_of_parts = max((app_size + chunk_size - 1) // chunk_size, 1)
        self.config.logger.debug(f"num_of_parts: {num_of_parts}")
        for part_number in list(range(0, num_of_parts)):
            start = part_number * chunk_size
            end = (part_number + 1) * chunk_size
            end = min(end, app_size)
            chunk = storage.read_blob_range(blob_key, start, end - 1) if staged else blob[start:end]
            md5_digest = base64.b64encode((hashlib.md5(chunk).digest())).decode("utf-8")
            part = {
                "md5": md5_digest,
                "partNumber": part_number + 1,
            }
            parts["parts"].append(part)
        self.config.logger.debug(f"parts: {parts}")

        # get multipart presigned urls
        destination_application_id = resource["application_id"]
        resp = await self.config.destination_client.post(
            self.applications_path + f"/{destination_application_id}/multipart-presigned-urls", parts
        )
        self.config.logger.debug(f"resp: {resp}")

        file_name = resp["file_name"]
        upload_id = resp["multipart_presigned_urls_params"]["upload_id"]
        key = resp["multipart_presigned_urls_params"]["key"]
        urls = resp["multipart_presigned_urls_params"]["urls"]
        self.config.logger.debug(f"file_name: {file_name}")

        # post to multipart presigned urls
        session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(ssl=ssl_context),
            trust_env=(self.config.destination_client.trust_env if staged else self._legacy_trust_env()),
        )
        try:
            complete_parts = []
            for part in parts["parts"]:
                headers = {
                    "content-md5": part["md5"],
                }
                part_number = part["partNumber"]
                url = urls[str(part_number)]
                start = (part_number - 1) * chunk_size
                end = part_number * chunk_size
                chunk = storage.read_blob_range(blob_key, start, min(end, app_size) - 1) if staged else blob[start:end]
                async with session.put(
                    url=url, data=chunk, headers=headers, skip_auto_headers=["Content-Type"]
                ) as response:
                    resp_body = await response.read()
                    if response.status >= 400:
                        self.config.logger.error(
                            f"S3 upload failed for part {part_number}: "
                            + f"{response.status} - {resp_body.decode('utf-8', errors='replace')}"
                        )
                    if "Etag" in response.headers:
                        complete_parts.append(
                            {"PartNumber": int(part_number), "ETag": response.headers["Etag"].replace('"', "")}
                        )
                    else:
                        raise SkipResource(_id, self.resource_type, f"Could not upload mobile application: {response}")
        except Exception as err:
            self.config.logger.error(f"Error duing mobile app upload: {err}")
            raise err
        finally:
            await session.close()
        self.config.logger.debug("all parts uploaded")

        # complete multipart upload
        body = {
            "key": key,
            "uploadId": upload_id,
            "parts": complete_parts,
        }
        _ = await self.config.destination_client.post(
            self.applications_path + f"/{destination_application_id}/multipart-upload-complete", body
        )
        self.config.logger.debug("mobile app upload completed")
        return file_name, destination_application_id

    def _legacy_trust_env(self):
        return self.config.source_client.trust_env

    async def _download_mobile_version_legacy(self, _id):
        # get the presigned url from source
        source_client = self.config.source_client
        presigned_download_url = await source_client.post(self.resource_config.base_path + f"/{_id}/download", {})
        presigned_download_url = presigned_download_url.replace("'", "")
        self.config.logger.debug(f"downloading from: {presigned_download_url}")

        # download the blob the blob
        ssl_context = ssl.create_default_context(cafile=certifi.where())
        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(ssl=ssl_context), trust_env=source_client.trust_env
        ) as download_session:
            async with download_session.get(presigned_download_url) as response:
                blob = await response.read()
        return blob

    async def _stage_from_stored_tests(self, resource: Dict) -> None:
        tests = getattr(self.config, "_synthetics_binary_source_tests", None)
        if tests is None:
            try:
                data = self.config.state.blob_storage.get(Origin.SOURCE, resource_types=["synthetics_tests"])
                tests = data.source.get("synthetics_tests", {})
            except Exception as error:
                self.config.logger.warning(f"Cannot stage mobile binaries: source tests unavailable: {error}")
                return
            self.config._synthetics_binary_source_tests = tests
        if not tests:
            self.config.logger.warning("Cannot stage mobile binaries: source tests unavailable; skipping staging")
            return
        for test in tests.values():
            mobile = test.get("options", {}).get("mobileApplication", {})
            if mobile.get("referenceType") == "latest":
                referenced = resource.get("is_latest") and mobile.get("applicationId") == resource["application_id"]
            else:
                referenced = mobile.get("referenceId") == resource["id"]
            if referenced:
                await self.stage_version(resource["id"])
                return

    async def stage_version(self, version_id: str) -> None:
        if version_id in SHARED_MOBILE_APPLICATION_VERSIONS:
            return
        stager = get_stager(self.config)
        key = mobile_version_key(version_id)
        try:
            if stager.existing(key):
                return
            url = await self.config.source_client.post(self.resource_config.base_path + f"/{version_id}/download", {})
            await stager.stage(key, url.replace("'", ""))
        except Exception as error:
            self.config.logger.error(f"synthetics-binaries counter=failed value=1 key={key} error={error}")

    async def create_resource(self, _id: str, resource: Dict) -> Tuple[str, Dict]:
        if _id in SHARED_MOBILE_APPLICATION_VERSIONS:
            return await _read_shared_mobile_resource(
                self.config.destination_client,
                self.resource_config.base_path,
                _id,
                SHARED_MOBILE_APPLICATION_VERSIONS[_id],
            )

        file_name, application_id = await self._create_mobile_version(_id, resource)

        self.config.logger.debug(f"got file_name: {file_name} and application_id: {application_id}")
        resource["file_name"] = file_name
        resource["application_id"] = application_id
        destination_client = self.config.destination_client
        resp = await destination_client.post(self.resource_config.base_path, resource)
        return _id, resp

    async def update_resource(self, _id: str, resource: Dict) -> Tuple[str, Dict]:
        if _id in SHARED_MOBILE_APPLICATION_VERSIONS:
            return await _read_shared_mobile_resource(
                self.config.destination_client,
                self.resource_config.base_path,
                _id,
                SHARED_MOBILE_APPLICATION_VERSIONS[_id],
            )

        destination_client = self.config.destination_client
        destination_resource = self.config.state.destination[self.resource_type][_id]
        destination_id = destination_resource["id"]

        if (
            resource["version_name"] == destination_resource["version_name"]
            and resource["is_latest"] == destination_resource["is_latest"]
        ):
            raise SkipResource(_id, self.resource_type, "No change")

        resp = await destination_client.put(
            self.resource_config.base_path + "/" + destination_id,
            {"version_name": resource["version_name"], "is_latest": resource["is_latest"]},
        )
        return _id, resp

    async def delete_resource(self, _id: str) -> None:
        if _id in SHARED_MOBILE_APPLICATION_VERSIONS:
            raise SkipResource(_id, self.resource_type, "Shared default application version is managed by Datadog")

        destination_client = self.config.destination_client
        await destination_client.delete(
            self.resource_config.base_path + f"/{self.config.state.destination[self.resource_type][_id]['id']}"
        )
