# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

from __future__ import annotations
from typing import TYPE_CHECKING, Optional, List, Dict, Tuple, cast

from datadog_sync.utils.base_resource import BaseResource, ResourceConfig, TaggingConfig
from datadog_sync.utils.resource_utils import SkipResource

if TYPE_CHECKING:
    from datadog_sync.utils.custom_client import CustomClient


# Shopist samples are shared across organizations with stable IDs. Reuse the
# destination's copies so dependent tests keep valid application/version pairs.
SHARED_MOBILE_APPLICATION_IDS = frozenset(
    {"00000000-0000-0000-0000-000000000000", "00000000-0000-0000-0000-000000000010"}
)


async def _read_shared_mobile_resource(
    client: CustomClient, base_path: str, resource_id: str, application_id: Optional[str] = None
) -> Tuple[str, Dict]:
    resource = await client.get(f"{base_path}/{resource_id}")
    if not isinstance(resource, dict) or resource.get("id") != resource_id:
        raise ValueError(f"Unexpected shared mobile resource response for {resource_id}")
    if application_id is not None and resource.get("application_id") != application_id:
        raise ValueError(f"Unexpected application for shared mobile version {resource_id}")
    return resource_id, resource


class SyntheticsMobileApplications(BaseResource):
    resource_type = "synthetics_mobile_applications"
    resource_config = ResourceConfig(
        base_path="/api/unstable/synthetics/mobile/applications",
        excluded_attributes=[
            "id",
            "created_at",
            "versions",
        ],
        non_nullable_attr=[
            "framework",
        ],
        null_values={
            "framework": [""],
        },
        tagging_config=TaggingConfig(path="tags"),
        skip_resource_mapping=True,
    )
    # Additional Synthetics Mobile Applications specific attributes

    async def get_resources(self, client: CustomClient) -> List[Dict]:
        resp = await client.get(self.resource_config.base_path)
        return resp["applications"]

    async def import_resource(self, _id: Optional[str] = None, resource: Optional[Dict] = None) -> Tuple[str, Dict]:
        if _id:
            source_client = self.config.source_client
            resource = await source_client.get(self.resource_config.base_path + f"/{_id}")

        resource = cast(dict, resource)
        return resource["id"], resource

    async def pre_resource_action_hook(self, _id, resource: Dict) -> None:
        if _id in SHARED_MOBILE_APPLICATION_IDS:
            # Adopt before diffing: old clones can have identical metadata while
            # still mapping to the wrong ID for dependent mobile tests.
            _, destination = await _read_shared_mobile_resource(
                self.config.destination_client, self.resource_config.base_path, _id
            )
            self.config.state.destination[self.resource_type][_id] = destination
            raise SkipResource(_id, self.resource_type, "Shared default application already exists on destination")

    async def pre_apply_hook(self) -> None:
        pass

    async def create_resource(self, _id: str, resource: Dict) -> Tuple[str, Dict]:
        if _id in SHARED_MOBILE_APPLICATION_IDS:
            return await _read_shared_mobile_resource(
                self.config.destination_client, self.resource_config.base_path, _id
            )

        destination_client = self.config.destination_client
        resource.pop("versions", None)
        resp = await destination_client.post(self.resource_config.base_path, resource)
        return _id, resp

    async def update_resource(self, _id: str, resource: Dict) -> Tuple[str, Dict]:
        if _id in SHARED_MOBILE_APPLICATION_IDS:
            return await _read_shared_mobile_resource(
                self.config.destination_client, self.resource_config.base_path, _id
            )

        destination_client = self.config.destination_client
        destination_id = self.config.state.destination[self.resource_type][_id]["id"]

        # can't update these fields
        resource.pop("framework", None)
        resource.pop("id", None)
        resource.pop("platform", None)

        resp = await destination_client.put(self.resource_config.base_path + "/" + destination_id, resource)

        return _id, resp

    async def delete_resource(self, _id: str) -> None:
        if _id in SHARED_MOBILE_APPLICATION_IDS:
            raise SkipResource(_id, self.resource_type, "Shared default application is managed by Datadog")

        destination_client = self.config.destination_client
        await destination_client.delete(
            self.resource_config.base_path + f"/{self.config.state.destination[self.resource_type][_id]['id']}"
        )
