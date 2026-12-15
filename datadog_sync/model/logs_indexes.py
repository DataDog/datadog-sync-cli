# Unless explicitly stated otherwise all files in this repository are licensed
# under the 3-clause BSD style license (see LICENSE).
# This product includes software developed at Datadog (https://www.datadoghq.com/).
# Copyright 2019 Datadog, Inc.

from __future__ import annotations
from typing import TYPE_CHECKING, Optional, List, Dict, Tuple, cast

from datadog_sync.utils.base_resource import BaseResource, ResourceConfig

if TYPE_CHECKING:
    from datadog_sync.utils.custom_client import CustomClient


class LogsIndexes(BaseResource):
    resource_type = "logs_indexes"
    resource_config = ResourceConfig(
        base_path="/api/v1/logs/config/indexes",
        concurrent=False,
        excluded_attributes=[
            "is_rate_limited",
        ],
        non_nullable_attr=["daily_limit", "num_flex_logs_retention_days"],
        null_values={"num_flex_logs_retention_days": [0]},
        resource_mapping_key="name",
    )
    # Additional LogsIndexes specific attributes
    logs_indexes_order_url: str = "/api/v1/logs/config/index-order"

    # Pairs of (Configuration attribute, logs-index resource field) that
    # pre_resource_action_hook overrides when the flag is set and the field is
    # already present on the resource (insert-if-present semantics; never adds
    # the field to a resource that lacks it).
    _RETENTION_OVERRIDES = (
        ("alter_flex_logs_retention_days", "num_flex_logs_retention_days"),
        ("alter_logs_indexes_retention_days", "num_retention_days"),
    )

    async def get_resources(self, client: CustomClient) -> List[Dict]:
        resp = await client.get(self.resource_config.base_path)

        return resp["indexes"]

    async def import_resource(self, _id: Optional[str] = None, resource: Optional[Dict] = None) -> Tuple[str, Dict]:
        if _id:
            source_client = self.config.source_client
            resource = await source_client.get(self.resource_config.base_path + f"/{_id}")

        resource = cast(dict, resource)
        if not resource.get("daily_limit"):
            resource["disable_daily_limit"] = True
        # TODO(takuya.kajiwara): Remove this block once the Logs Indexes API is fixed to return null for indexes
        # with no flex logs
        if resource.get("num_flex_logs_retention_days") == 0:
            resource.pop("num_flex_logs_retention_days")

        return resource["name"], resource

    async def pre_resource_action_hook(self, _id, resource: Dict) -> None:
        for config_attr, field in self._RETENTION_OVERRIDES:
            retention_days = getattr(self.config, config_attr)
            if retention_days is not None and field in resource:
                resource[field] = retention_days

    async def pre_apply_hook(self) -> None:
        pass

    async def create_resource(self, _id: str, resource: Dict) -> Tuple[str, Dict]:
        if _id in self._existing_resources_map:
            self.config.state.destination[self.resource_type][_id] = self._existing_resources_map[_id]
            return await self.update_resource(_id, resource)

        destination_client = self.config.destination_client
        resp = await destination_client.post(self.resource_config.base_path, resource)
        if not resp.get("daily_limit"):
            resp["disable_daily_limit"] = True

        return _id, resp

    async def update_resource(self, _id: str, resource: Dict) -> Tuple[str, Dict]:
        destination_client = self.config.destination_client
        # Can't update name so remove it
        resource.pop("name")
        resp = await destination_client.put(
            self.resource_config.base_path + f"/{self.config.state.destination[self.resource_type][_id]['name']}",
            resource,
        )

        self.config.state.destination[self.resource_type][_id].update(resp)
        if not self.config.state.destination[self.resource_type][_id].get("daily_limit"):
            self.config.state.destination[self.resource_type][_id]["disable_daily_limit"] = True
        else:
            self.config.state.destination[self.resource_type][_id].pop("disable_daily_limit", None)

        return _id, self.config.state.destination[self.resource_type][_id]

    async def delete_resource(self, _id: str) -> None:
        index_name = self.config.state.destination[self.resource_type][_id]["name"]
        index_order = await self.config.destination_client.get(self.logs_indexes_order_url)
        if index_name in index_order["index_names"]:
            self.config.logger.warning(
                f"logs index deletion is not supported. Moving index '{_id}' to end of index order list."
            )
            index_order["index_names"].remove(index_name)
            index_order["index_names"].append(index_name)
            await self.config.destination_client.put(self.logs_indexes_order_url, index_order)
