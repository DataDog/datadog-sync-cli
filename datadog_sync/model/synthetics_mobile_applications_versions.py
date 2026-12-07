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

from datadog_sync.utils.base_resource import BaseResource, ResourceConfig
from datadog_sync.model.synthetics_mobile_applications import _read_shared_mobile_resource
from datadog_sync.utils.custom_client import CustomClient
from datadog_sync.utils.resource_utils import SkipResource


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
            if end > len(blob):
                end = len(blob)
            chunk = blob[start:end]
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
            connector=aiohttp.TCPConnector(ssl=ssl_context), trust_env=source_client.trust_env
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
                chunk = blob[start:end]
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
