"""An import that cannot read a resource keeps its previous source entry, so cleanup does not delete it."""
import asyncio
from collections import defaultdict
from unittest.mock import AsyncMock, MagicMock

from datadog_sync.utils.resource_utils import CustomClientHTTPError

from .test_import_http_error_classification import _http_error, _make_handler_with_failing_import


def _handler(exc):
    handler, config, r_class, counter = _make_handler_with_failing_import(exc)
    config.state.source = defaultdict(dict, {"dashboards": {"abc-123": {"id": "abc-123", "title": "kept"}}})
    config.state.clear_source_type = lambda resource_type: config.state.source[resource_type].clear()
    r_class._get_resources = AsyncMock(return_value=[{"id": "abc-123"}])
    return handler, config


def test_failed_get_keeps_previous_source_entry():
    handler, config = _handler(_http_error(500))

    async def run():
        await handler._import_get_resources_cb("dashboards", defaultdict(list))
        await handler._import_resource(("dashboards", {"id": "abc-123"}))

    asyncio.run(run())
    assert "abc-123" in config.state.source["dashboards"]


def test_failed_list_keeps_previous_source_entries():
    handler, config = _handler(_http_error(500))
    config.resources["dashboards"]._get_resources = AsyncMock(side_effect=_http_error(403))
    config.id_payload = None

    asyncio.run(handler._import_get_resources_cb("dashboards", defaultdict(list)))
    assert "abc-123" in config.state.source["dashboards"]


def test_not_found_drops_previous_source_entry():
    handler, config = _handler(_http_error(404))

    async def run():
        await handler._import_get_resources_cb("dashboards", defaultdict(list))
        await handler._import_resource(("dashboards", {"id": "abc-123"}))

    asyncio.run(run())
    assert "abc-123" not in config.state.source["dashboards"]
