"""Opt-in binaries: atomic storage, bounded streaming, references and source-free apply."""

import asyncio
import base64
from collections import defaultdict
from copy import deepcopy
import hashlib
from pathlib import PureWindowsPath
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from datadog_sync.constants import Command
from datadog_sync.model.synthetics_mobile_applications_versions import SyntheticsMobileApplicationsVersions
from datadog_sync.model.synthetics_tests import SyntheticsTests
from datadog_sync.utils.resource_utils import SkipResource
from datadog_sync.utils.storage.local_file import LocalFile
from datadog_sync.utils.storage.gcs_bucket import GCSBucket
from datadog_sync.utils.storage.aws_s3_bucket import AWSS3Bucket
from datadog_sync.utils.storage.azure_blob_container import AzureBlobContainer


def config(storage):
    return SimpleNamespace(
        command=Command.IMPORT.value,
        resources_arg=["synthetics_tests", "synthetics_mobile_applications_versions"],
        stage_synthetics_binaries=True,
        synthetics_binaries_max_bytes=10 * 1024**3,
        state=SimpleNamespace(blob_storage=storage),
        logger=MagicMock(),
        source_client=AsyncMock(),
        destination_client=AsyncMock(),
    )


def staging_module():
    from datadog_sync.utils import synthetics_binaries

    return synthetics_binaries


@pytest.mark.parametrize("backend", [LocalFile, GCSBucket, AWSS3Bucket, AzureBlobContainer])
def test_blob_api_is_implemented_for_every_backend(backend):
    for name in ["put_blob", "blob_size", "read_blob_range", "read_blob", "delete_blob", "list_blobs"]:
        assert callable(getattr(backend, name, None)), (backend, name)
        assert name in backend.__dict__, (backend, name)


def test_local_blob_listing_returns_posix_keys():
    key = staging_module().test_file_key("test", "bucket-key")
    windows_path = PureWindowsPath(key)
    path = MagicMock()
    path.__str__.return_value = str(windows_path)
    path.relative_to.return_value.as_posix.return_value = windows_path.as_posix()
    path.is_file.return_value = True
    path.stat.return_value.st_size = 6
    with patch("datadog_sync.utils.storage.local_file.Path") as root:
        root.return_value.__truediv__.return_value.rglob.return_value = [path]
        assert LocalFile().list_blobs("resources/blobs/") == {key: 6}


def test_local_blob_roundtrip_and_atomic_failure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage = LocalFile()
    key = "resources/blobs/synthetics_tests/test.bin"
    assert storage.blob_size(key) is None
    assert storage.put_blob(key, iter([b"abc", b"def"])) == 6
    assert storage.blob_size(key) == 6
    assert storage.read_blob_range(key, 1, 3) == b"bcd"
    assert storage.read_blob(key) == b"abcdef"
    assert storage.list_blobs("resources/blobs/") == {key: 6}

    def broken():
        yield b"bad"
        assert storage.read_blob(key) == b"abcdef"
        raise ValueError("incomplete")

    with pytest.raises(ValueError):
        storage.put_blob(key, broken())
    assert storage.read_blob(key) == b"abcdef"
    storage.delete_blob(key)
    storage.delete_blob(key)
    assert storage.list_blobs("resources/blobs/") == {}


class Response:
    def __init__(self, chunks, length=None, failed=False):
        self.chunks = chunks
        self.headers = {} if length is None else {"Content-Length": str(length)}
        self.failed = failed
        self.status = 403 if failed else 200
        self.content = self

    def raise_for_status(self):
        if self.failed:
            raise ValueError("403")

    async def iter_chunked(self, size):
        assert size <= 8 * 1024**2
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


def session_for(response):
    session = MagicMock()
    session.get.return_value = response
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    return session


@pytest.mark.parametrize(
    "chunks,length,failed",
    [([b"abc"], 4, False), ([b"error"], 5, True), ([b"abc", ValueError("network")], None, False)],
)
def test_failed_download_never_publishes_blob(tmp_path, monkeypatch, chunks, length, failed):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    cfg = config(LocalFile())
    stager = module.SyntheticsBinaries(cfg)
    key = "resources/blobs/synthetics_tests/file.bin"
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(Response(chunks, length, failed))):
        asyncio.run(stager.stage(key, "https://download"))
    assert cfg.state.blob_storage.blob_size(key) is None
    cfg.logger.error.assert_called()


def test_stage_deduplicates_and_cap_preserves_existing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    storage = LocalFile()
    cfg = config(storage)
    cfg.synthetics_binaries_max_bytes = 4
    storage.put_blob("resources/blobs/existing.bin", [b"old"])
    stager = module.SyntheticsBinaries(cfg)
    response = Response([b"new"], 3)
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(response)) as session:
        asyncio.run(stager.stage("resources/blobs/existing.bin", "https://download"))
        session.assert_not_called()
        asyncio.run(stager.stage("resources/blobs/new.bin", "https://download"))
    assert storage.read_blob("resources/blobs/existing.bin") == b"old"
    assert storage.blob_size("resources/blobs/new.bin") is None
    assert "cap_exceeded" in str(cfg.logger.error.call_args_list)


def test_prune_only_after_complete_listing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    storage = LocalFile()
    cfg = config(storage)
    old = "resources/blobs/synthetics_mobile_applications_versions/old.bin"
    new = "resources/blobs/synthetics_mobile_applications_versions/new.bin"
    storage.put_blob(old, [b"old"])
    storage.put_blob(new, [b"new"])
    stager = module.SyntheticsBinaries(cfg)
    stager.referenced.add(new)
    stager.prune(authoritative=False)
    assert storage.blob_size(old) == 3
    stager.prune(authoritative=True)
    assert storage.blob_size(old) is None
    assert storage.blob_size(new) == 3


def test_mobile_sync_uses_ranges_and_md5_without_source(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    storage = LocalFile()
    cfg = config(storage)
    data = b"a" * (26 * 1024**2)
    key = "resources/blobs/synthetics_mobile_applications_versions/version.bin"
    storage.put_blob(key, [data])
    cfg.destination_client.post.side_effect = [
        {
            "file_name": "app",
            "multipart_presigned_urls_params": {
                "upload_id": "upload",
                "key": "key",
                "urls": {"1": "url1", "2": "url2", "3": "url3"},
            },
        },
        {},
    ]
    session = MagicMock()
    response = Response([])
    response.headers = {"Etag": '"etag"'}
    response.status = 200
    response.read = AsyncMock(return_value=b"")
    session.put.return_value = response
    session.close = AsyncMock()
    model = SyntheticsMobileApplicationsVersions(cfg)
    with patch(
        "datadog_sync.model.synthetics_mobile_applications_versions.aiohttp.ClientSession", return_value=session
    ):
        with patch.object(storage, "read_blob", side_effect=AssertionError("whole-file read")):
            asyncio.run(model._create_mobile_version("version", {"application_id": "app"}))
    parts = cfg.destination_client.post.call_args_list[0].args[1]
    assert parts["appSize"] == len(data)
    assert len(parts["parts"]) == 3
    for i, call in enumerate(session.put.call_args_list):
        chunk = data[i * 10 * 1024**2 : (i + 1) * 10 * 1024**2]
        assert call.kwargs["data"] == chunk
        assert call.kwargs["headers"]["content-md5"] == base64.b64encode(hashlib.md5(chunk).digest()).decode()
    cfg.source_client.post.assert_not_called()
    cfg.source_client.get.assert_not_called()


@pytest.mark.parametrize("model", [SyntheticsMobileApplicationsVersions, SyntheticsTests])
def test_missing_blob_fails_visibly_without_source(tmp_path, monkeypatch, model):
    monkeypatch.chdir(tmp_path)
    cfg = config(LocalFile())
    resource = model(cfg)
    with pytest.raises(SkipResource, match="file not staged"):
        if model is SyntheticsTests:
            asyncio.run(resource._replicate_files("test", {"config": {"request": {"files": [{"bucketKey": "key"}]}}}))
        else:
            asyncio.run(resource._create_mobile_version("version", {"application_id": "app"}))
    cfg.source_client.post.assert_not_called()
    cfg.source_client.get.assert_not_called()


def test_test_files_sync_reads_storage_without_source(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    cfg = config(LocalFile())
    cfg.state.blob_storage.put_blob(module.test_file_key("test", "key"), [b'"content"'])
    payload = {"config": {"request": {"files": [{"bucketKey": "key"}]}}}
    asyncio.run(SyntheticsTests(cfg)._replicate_files("test", payload))
    assert payload["config"]["request"]["files"] == [{"content": "content", "size": 7}]
    cfg.source_client.post.assert_not_called()
    cfg.source_client.get.assert_not_called()


@pytest.mark.parametrize("reference_type,reference_id,expected", [("latest", "app", "v2"), ("version", "v1", "v1")])
def test_only_referenced_version_is_staged(reference_type, reference_id, expected):
    cfg = config(MagicMock())
    model = SyntheticsTests(cfg)
    model.versions = [
        {"id": "v1", "application_id": "app", "is_latest": False},
        {"id": "v2", "application_id": "app", "is_latest": True},
        {"id": "other", "application_id": "other", "is_latest": True},
    ]
    payload = {
        "public_id": "test",
        "monitor_id": 1,
        "type": "mobile",
        "options": {
            "mobileApplication": {"applicationId": "app", "referenceId": reference_id, "referenceType": reference_type}
        },
    }
    cfg.source_client.get.return_value = payload
    with patch.object(SyntheticsMobileApplicationsVersions, "stage_version", new_callable=AsyncMock) as stage:
        asyncio.run(model.import_resource(resource=payload))
    assert [call.args[0] for call in stage.call_args_list] == [expected]
    assert payload["mobileApplicationsVersions"] == [expected]


@pytest.mark.parametrize("reference_type,reference_id,selected", [("latest", "app", "v2"), ("version", "v1", "v1")])
def test_mobile_import_versions_and_test_apply_only_require_referenced_version(
    tmp_path, reference_type, reference_id, selected
):
    from datadog_sync.utils.resources_handler import ResourcesHandler

    module = staging_module()
    cfg = config(LocalFile(source_resources_path=str(tmp_path)))
    cfg.skip_failed_resource_connections = False
    cfg.state.source = defaultdict(dict)
    cfg.state.destination = defaultdict(dict)
    tests = SyntheticsTests(cfg)
    versions = SyntheticsMobileApplicationsVersions(cfg)
    tests.versions = [
        {"id": "v1", "application_id": "app", "is_latest": False},
        {"id": "v2", "application_id": "app", "is_latest": True},
    ]
    payload = {
        "public_id": "test",
        "monitor_id": 1,
        "type": "mobile",
        "options": {
            "mobileApplication": {"applicationId": "app", "referenceId": reference_id, "referenceType": reference_type}
        },
    }
    cfg.source_client.get.return_value = payload
    cfg.source_client.post.return_value = "https://download"
    stager = module.get_stager(cfg)
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(Response([b"app"], 3))):
        imported_id, imported = asyncio.run(tests.import_resource(resource=payload))
        for version in tests.versions:
            version_id, resource = asyncio.run(versions.import_resource(resource=deepcopy(version)))
            cfg.state.source[module.MOBILE_TYPE][version_id] = resource
        asyncio.run(stager.flush_import({module.TESTS_TYPE, module.MOBILE_TYPE}))
    cfg.source_client.post.assert_awaited_once_with(
        f"/api/unstable/synthetics/mobile/applications/versions/{selected}/download", {}, redact_errors=True
    )
    unreferenced = "v1" if selected == "v2" else "v2"
    assert cfg.state.blob_storage.blob_size(module.mobile_version_key(unreferenced)) is None
    assert not cfg.state.destination

    cfg.command = Command.SYNC.value
    cfg.source_client.reset_mock()
    cfg.state.source[module.TESTS_TYPE][imported_id] = imported
    cfg.state.destination["synthetics_mobile_applications"]["app"] = {"id": "dest-app"}
    cfg.resources = {module.TESTS_TYPE: tests, module.MOBILE_TYPE: versions}
    handler = object.__new__(ResourcesHandler)
    handler.config = cfg
    handler.worker = MagicMock()
    handler.sorter = MagicMock()
    handler._emit = MagicMock()
    tests._send_action_metrics = AsyncMock()
    versions._send_action_metrics = AsyncMock()
    response = Response([])
    response.headers = {"Etag": '"etag"'}
    response.read = AsyncMock(return_value=b"")
    session = MagicMock()
    session.put.return_value = response
    session.close = AsyncMock()
    cfg.destination_client.post.side_effect = [
        {
            "file_name": "app",
            "multipart_presigned_urls_params": {"upload_id": "upload", "key": "key", "urls": {"1": "url"}},
        },
        {},
        {"id": "dest-version", "application_id": "dest-app"},
        {"public_id": "dest-test", "type": "mobile"},
    ]

    async def apply():
        for version_id in cfg.state.source[module.MOBILE_TYPE]:
            await handler._apply_resource_cb((module.MOBILE_TYPE, version_id))
        await handler._apply_resource_cb((module.TESTS_TYPE, imported_id))

    with patch.object(module.aiohttp, "ClientSession", return_value=session):
        asyncio.run(apply())
    assert set(cfg.state.destination[module.MOBILE_TYPE]) == {selected}
    assert cfg.state.destination[module.TESTS_TYPE][imported_id]["public_id"] == "dest-test"
    assert session.put.call_count == 1
    assert cfg.destination_client.post.call_count == 4
    test_body = cfg.destination_client.post.call_args.args[1]
    assert "mobileApplicationsVersions" not in test_body
    assert test_body["options"]["mobileApplication"]["applicationId"] == "dest-app"
    cfg.source_client.get.assert_not_called()
    cfg.source_client.post.assert_not_called()


def test_flag_off_mobile_import_keeps_all_version_dependencies():
    cfg = config(MagicMock())
    cfg.stage_synthetics_binaries = False
    tests = SyntheticsTests(cfg)
    tests.versions = [
        {"id": "v1", "application_id": "app"},
        {"id": "v2", "application_id": "app", "is_latest": True},
    ]
    payload = {
        "public_id": "test",
        "monitor_id": 1,
        "type": "mobile",
        "options": {"mobileApplication": {"applicationId": "app", "referenceType": "latest"}},
    }
    cfg.source_client.get.return_value = payload
    _, imported = asyncio.run(tests.import_resource(resource=payload))
    assert set(imported["mobileApplicationsVersions"]) == {"v1", "v2"}
    assert cfg.state.blob_storage.mock_calls == []


def test_gcs_blob_api_and_abort():
    storage = object.__new__(GCSBucket)
    storage.source_resources_path = "state"
    storage.bucket = MagicMock()
    blob = storage.bucket.blob.return_value
    writer = blob.open.return_value
    assert storage.put_blob("key", [b"abc", b"def"]) == 6
    assert [call.args[0] for call in writer.write.call_args_list] == [b"abc", b"def"]
    writer.close.assert_called_once()
    writer.terminate.assert_not_called()
    storage.bucket.get_blob.return_value = SimpleNamespace(size=6)
    assert storage.blob_size("key") == 6
    storage.bucket.get_blob.return_value = None
    assert storage.blob_size("missing") is None
    blob.download_as_bytes.return_value = b"bcd"
    assert storage.read_blob_range("key", 1, 3) == b"bcd"
    blob.download_as_bytes.assert_called_with(start=1, end=3)
    assert storage.read_blob("key") == b"bcd"
    blob.download_as_bytes.assert_called_with()
    storage.bucket.list_blobs.return_value = [SimpleNamespace(name="state/key", size=6)]
    assert storage.list_blobs("prefix") == {"key": 6}
    storage.delete_blob("key")
    blob.delete.assert_called_once()
    writer.reset_mock()
    writer.write.side_effect = ValueError("write failed")
    with pytest.raises(ValueError):
        storage.put_blob("key", [b"bad"])
    writer.close.assert_not_called()
    writer.terminate.assert_called_once()


def test_s3_blob_api_pagination_and_abort():
    from botocore.exceptions import ClientError

    storage = object.__new__(AWSS3Bucket)
    storage.source_resources_path = "state"
    storage.client = MagicMock()
    storage.bucket_name = "bucket"
    client = storage.client
    client.create_multipart_upload.return_value = {"UploadId": "upload"}
    client.upload_part.return_value = {"ETag": "etag"}
    assert storage.put_blob("key", [b"a" * (8 * 1024**2), b"b"]) == 8 * 1024**2 + 1
    assert [call.kwargs["PartNumber"] for call in client.upload_part.call_args_list] == [1, 2]
    client.complete_multipart_upload.assert_called_once()
    client.head_object.return_value = {"ContentLength": 10}
    assert storage.blob_size("key") == 10
    client.head_object.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadObject")
    assert storage.blob_size("missing") is None
    client.get_object.return_value["Body"].read.return_value = b"bcd"
    assert storage.read_blob_range("key", 1, 3) == b"bcd"
    client.get_object.assert_called_with(Bucket="bucket", Key="state/key", Range="bytes=1-3")
    assert storage.read_blob("key") == b"bcd"
    client.get_object.assert_called_with(Bucket="bucket", Key="state/key")
    client.list_objects_v2.side_effect = [
        {"Contents": [{"Key": "state/one", "Size": 1}], "IsTruncated": True, "NextContinuationToken": "next"},
        {"Contents": [{"Key": "state/two", "Size": 2}]},
    ]
    assert storage.list_blobs("prefix") == {"one": 1, "two": 2}
    client.list_objects_v2.assert_called_with(Bucket="bucket", Prefix="state/prefix", ContinuationToken="next")
    storage.delete_blob("key")
    client.delete_object.assert_called_with(Bucket="bucket", Key="state/key")
    client.complete_multipart_upload.reset_mock()
    client.upload_part.side_effect = ValueError("upload failed")
    with pytest.raises(ValueError):
        storage.put_blob("key", [b"bad"])
    client.complete_multipart_upload.assert_not_called()
    client.abort_multipart_upload.assert_called_once()


def test_azure_blob_api_and_no_commit_on_failure():
    from azure.core.exceptions import ResourceNotFoundError

    storage = object.__new__(AzureBlobContainer)
    storage.source_resources_path = "state"
    storage.container_client = MagicMock()
    client = storage.container_client
    blob = client.get_blob_client.return_value
    assert storage.put_blob("key", [b"abc", b"def"]) == 6
    assert [call.kwargs["data"] for call in blob.stage_block.call_args_list] == [b"abc", b"def"]
    blob.commit_block_list.assert_called_once()
    blob.get_blob_properties.return_value.size = 6
    assert storage.blob_size("key") == 6
    blob.get_blob_properties.side_effect = ResourceNotFoundError()
    assert storage.blob_size("missing") is None
    client.download_blob.return_value.readall.return_value = b"bcd"
    assert storage.read_blob_range("key", 1, 3) == b"bcd"
    client.download_blob.assert_called_with("state/key", offset=1, length=3)
    assert storage.read_blob("key") == b"bcd"
    client.download_blob.assert_called_with("state/key")
    client.list_blobs.return_value = [SimpleNamespace(name="state/key", size=6)]
    assert storage.list_blobs("prefix") == {"key": 6}
    storage.delete_blob("key")
    client.delete_blob.assert_called_with("state/key")
    blob.commit_block_list.reset_mock()
    blob.stage_block.side_effect = ValueError("upload failed")
    with pytest.raises(ValueError):
        storage.put_blob("key", [b"bad"])
    blob.commit_block_list.assert_not_called()


def test_streaming_bridge_success_and_deduplication(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    cfg = config(LocalFile())
    key = module.mobile_version_key("version")
    stager = module.SyntheticsBinaries(cfg)
    with patch.object(
        module.aiohttp, "ClientSession", return_value=session_for(Response([b"abc", b"def"], 6))
    ) as client:

        async def run():
            await asyncio.gather(stager.stage(key, "https://download"), stager.stage(key, "https://download"))

        asyncio.run(asyncio.wait_for(run(), timeout=5))
    assert cfg.state.blob_storage.read_blob(key) == b"abcdef"
    assert client.call_count == 1
    cfg.logger.error.assert_not_called()


def test_writer_failure_unblocks_full_queue():
    module = staging_module()
    storage = MagicMock()
    storage.put_blob.side_effect = ValueError("backend unavailable")
    stager = module.SyntheticsBinaries(config(storage))

    async def run():
        with pytest.raises(ValueError, match="backend unavailable"):
            await asyncio.wait_for(stager._stream("key", Response([b"a"] * 20), None, 100), timeout=5)

    asyncio.run(run())


def test_unknown_length_cap_never_publishes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    cfg = config(LocalFile())
    cfg.synthetics_binaries_max_bytes = 3
    key = module.mobile_version_key("version")
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(Response([b"abc", b"d"]))):
        asyncio.run(module.SyntheticsBinaries(cfg).stage(key, "https://download"))
    assert cfg.state.blob_storage.blob_size(key) is None
    assert "cap_exceeded" in str(cfg.logger.error.call_args_list)


def test_prune_listing_failure_deletes_nothing():
    module = staging_module()
    storage = MagicMock()
    storage.list_blobs.side_effect = ValueError("last page failed")
    with pytest.raises(ValueError, match="last page"):
        module.SyntheticsBinaries(config(storage)).prune(authoritative=True)
    storage.delete_blob.assert_not_called()


def test_mobile_version_unchanged_never_requests_presigned_download():
    cfg = config(MagicMock())
    cfg.state.blob_storage.blob_size.return_value = 42
    asyncio.run(SyntheticsMobileApplicationsVersions(cfg).stage_version("version"))
    asyncio.run(staging_module().get_stager(cfg).flush_import({staging_module().MOBILE_TYPE}))
    cfg.source_client.post.assert_not_called()


def test_flag_off_import_does_not_touch_blobs():
    cfg = config(MagicMock())
    cfg.stage_synthetics_binaries = False
    payload = {
        "type": "api",
        "public_id": "test",
        "monitor_id": 1,
        "config": {"request": {"files": [{"bucketKey": "key"}]}},
    }
    cfg.source_client.get.return_value = payload
    asyncio.run(SyntheticsTests(cfg).import_resource(resource=payload))
    asyncio.run(SyntheticsMobileApplicationsVersions(cfg).import_resource(resource={"id": "version"}))
    assert cfg.state.blob_storage.mock_calls == []


def test_staging_flags_defaults_and_validation():
    from tests.unit.test_cli_parameters import invoke_import, invoke_sync

    for invoke in [invoke_import, invoke_sync]:
        result, command = invoke([])
        assert result.exit_code == 0
        assert command.call_args.kwargs["stage_synthetics_binaries"] is False
        assert command.call_args.kwargs["synthetics_binaries_max_bytes"] == 10 * 1024**3
        result, command = invoke(["--stage-synthetics-binaries", "--synthetics-binaries-max-bytes", "123"])
        assert result.exit_code == 0
        assert command.call_args.kwargs["stage_synthetics_binaries"] is True
        assert command.call_args.kwargs["synthetics_binaries_max_bytes"] == 123
        result, command = invoke(["--synthetics-binaries-max-bytes", "-1"])
        assert result.exit_code == 2
        command.assert_not_called()


@pytest.mark.parametrize("authoritative", [set(), {"synthetics_tests"}, {"synthetics_mobile_applications_versions"}])
def test_chunked_import_does_not_prune(authoritative):
    module = staging_module()
    storage = MagicMock()
    cfg = config(storage)
    module.SyntheticsBinaries(cfg).prune_import(authoritative)
    storage.list_blobs.assert_not_called()
    storage.delete_blob.assert_not_called()
    cfg.logger.info.assert_called()


def test_complete_combined_import_prunes():
    module = staging_module()
    storage = MagicMock()
    key = module.mobile_version_key("orphan")
    storage.list_blobs.return_value = {key: 3}
    module.SyntheticsBinaries(config(storage)).prune_import({module.TESTS_TYPE, module.MOBILE_TYPE})
    storage.delete_blob.assert_called_once_with(key)


@pytest.mark.parametrize("latest", [True, False])
def test_versions_only_import_resolves_references_from_stored_tests(latest):
    from datadog_sync.constants import Origin
    from datadog_sync.utils.storage._base_storage import StorageData

    storage = MagicMock()
    data = StorageData()
    data.source["synthetics_tests"]["test"] = {
        "options": {
            "mobileApplication": {
                "applicationId": "app",
                "referenceId": "app" if latest else "wanted",
                "referenceType": "latest" if latest else "version",
            }
        }
    }
    storage.get.return_value = data
    cfg = config(storage)
    cfg.resources_arg = ["synthetics_mobile_applications_versions"]
    model = SyntheticsMobileApplicationsVersions(cfg)
    with patch.object(model, "stage_version", new_callable=AsyncMock) as stage:
        asyncio.run(model.import_resource(resource={"id": "wanted", "application_id": "app", "is_latest": True}))
        asyncio.run(model.import_resource(resource={"id": "other", "application_id": "app", "is_latest": False}))
    stage.assert_awaited_once_with("wanted")
    storage.get.assert_called_once_with(Origin.SOURCE, resource_types=["synthetics_tests"])


@pytest.mark.parametrize("error", [None, ValueError("state unavailable")])
def test_versions_only_import_without_stored_tests_warns_and_skips(error):
    from datadog_sync.utils.storage._base_storage import StorageData

    storage = MagicMock()
    storage.get.return_value = StorageData()
    storage.get.side_effect = error
    cfg = config(storage)
    cfg.resources_arg = ["synthetics_mobile_applications_versions"]
    model = SyntheticsMobileApplicationsVersions(cfg)
    with patch.object(model, "stage_version", new_callable=AsyncMock) as stage:
        asyncio.run(model.import_resource(resource={"id": "version", "application_id": "app", "is_latest": True}))
    stage.assert_not_called()
    cfg.logger.warning.assert_called()


def test_latest_moves_stages_new_and_prunes_old(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    cfg = config(LocalFile())
    cfg.synthetics_binaries_max_bytes = 3
    old = module.mobile_version_key("old")
    new = module.mobile_version_key("new")
    cfg.state.blob_storage.put_blob(old, [b"old"])
    stager = module.get_stager(cfg)
    model = SyntheticsTests(cfg)
    model.versions = [
        {"id": "old", "application_id": "app", "is_latest": False},
        {"id": "new", "application_id": "app", "is_latest": True},
    ]
    payload = {
        "type": "mobile",
        "public_id": "test",
        "monitor_id": 1,
        "options": {"mobileApplication": {"applicationId": "app", "referenceId": "app", "referenceType": "latest"}},
    }
    cfg.source_client.get.return_value = payload
    cfg.source_client.post.return_value = "https://download"
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(Response([b"new"], 3))):
        asyncio.run(model.import_resource(resource=payload))
        asyncio.run(stager.flush_import({module.TESTS_TYPE, module.MOBILE_TYPE}))
    stager.prune_import({module.TESTS_TYPE, module.MOBILE_TYPE})
    assert cfg.state.blob_storage.blob_size(old) is None
    assert cfg.state.blob_storage.read_blob(new) == b"new"


@pytest.mark.parametrize("action", ["create_resource", "update_resource"])
def test_test_apply_missing_file_never_calls_source(action, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = config(LocalFile())
    cfg.state.destination = {"synthetics_tests": {"test#1": {"public_id": "dest"}}}
    model = SyntheticsTests(cfg)
    payload = {"type": "api", "config": {"request": {"files": [{"bucketKey": "key"}]}}}
    with pytest.raises(SkipResource, match="file not staged"):
        asyncio.run(getattr(model, action)("test#1", payload))
    cfg.source_client.post.assert_not_called()
    cfg.source_client.get.assert_not_called()
    cfg.destination_client.post.assert_not_called()
    cfg.destination_client.put.assert_not_called()


@pytest.mark.parametrize("action", ["create_resource", "update_resource"])
@pytest.mark.parametrize("failure", ["size", "read", "missing_after_size", "decode"])
def test_test_apply_staged_file_failure_skips_without_destination_write(action, failure, caplog):
    secret = "https://storage.invalid/file?signature=private-signature"
    storage = MagicMock()
    storage.blob_size.return_value = 4
    storage.read_blob_range.return_value = secret.encode()
    if failure == "size":
        storage.blob_size.side_effect = RuntimeError(secret)
    elif failure == "read":
        storage.read_blob_range.side_effect = OSError(secret)
    elif failure == "missing_after_size":
        storage.read_blob_range.side_effect = FileNotFoundError(secret)
    cfg = config(storage)
    cfg.state.destination = {"synthetics_tests": {"test#1": {"public_id": "dest"}}}
    model = SyntheticsTests(cfg)
    attachment = {"bucketKey": "key"}
    payload = {"type": "api", "config": {"request": {"files": [attachment]}}}
    error_type = {
        "size": "RuntimeError",
        "read": "OSError",
        "missing_after_size": "FileNotFoundError",
        "decode": "JSONDecodeError",
    }[failure]
    with pytest.raises(SkipResource, match=f"staged file unavailable: {error_type}") as caught:
        asyncio.run(getattr(model, action)("test#1", payload))
    assert caught.value.__suppress_context__
    assert payload["config"]["request"]["files"] == [{"bucketKey": "key"}]
    cfg.source_client.post.assert_not_called()
    cfg.source_client.get.assert_not_called()
    cfg.destination_client.post.assert_not_called()
    cfg.destination_client.put.assert_not_called()
    assert "https://" not in str(caught.value)
    assert "private-signature" not in str(caught.value)
    assert "https://" not in caplog.text + str(cfg.logger.mock_calls)
    assert "private-signature" not in caplog.text + str(cfg.logger.mock_calls)


def test_test_files_legacy_failure_still_removes_attachment():
    cfg = config(MagicMock())
    cfg.stage_synthetics_binaries = False
    model = SyntheticsTests(cfg)
    payload = {"config": {"request": {"files": [{"bucketKey": "key"}]}}}
    with patch.object(model, "_download_file_legacy", side_effect=OSError("unavailable")):
        asyncio.run(model._replicate_files("test", payload))
    assert payload["config"]["request"]["files"] == []
    cfg.logger.error.assert_called_once()


def test_blob_key_untrusted_ids_cannot_escape_prefix():
    module = staging_module()
    assert module.mobile_version_key("../../secret") == (
        "resources/blobs/synthetics_mobile_applications_versions/..%2F..%2Fsecret.bin"
    )
    assert "/../" not in module.test_file_key("../../secret", "bucket")


@pytest.mark.parametrize("status", [206, 304, 403, 500])
def test_download_requires_exactly_200_status(tmp_path, monkeypatch, status):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    cfg = config(LocalFile())
    response = Response([b"error"], 5)
    response.status = status
    key = module.mobile_version_key("version")
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(response)):
        asyncio.run(module.SyntheticsBinaries(cfg).stage(key, "https://download"))
    assert cfg.state.blob_storage.blob_size(key) is None
    cfg.logger.error.assert_called()


def test_flag_on_sync_branch_source_client_ast_gate():
    import ast
    import inspect
    import textwrap

    for model, method_name in [
        (SyntheticsMobileApplicationsVersions, "_create_mobile_version"),
        (SyntheticsTests, "_download_file"),
    ]:
        tree = ast.parse(textwrap.dedent(inspect.getsource(getattr(model, method_name))))
        flag_branch = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.If)
            and (ast.unparse(node.test) == "staged" or "stage_synthetics_binaries" in ast.unparse(node.test))
        )
        flag_on_code = "\n".join(ast.unparse(node) for node in flag_branch.body)
        assert "source_client" not in flag_on_code
        assert "legacy" not in flag_on_code


def test_download_errors_never_log_presigned_secrets(tmp_path, monkeypatch):
    from aiohttp import ClientResponseError, RequestInfo
    from multidict import CIMultiDictProxy, CIMultiDict
    from yarl import URL

    monkeypatch.chdir(tmp_path)
    module = staging_module()
    url = URL("https://download/file?X-Amz-Signature=secret-signature")
    error = ClientResponseError(
        RequestInfo(url, "GET", CIMultiDictProxy(CIMultiDict()), url), (), status=403, message="denied"
    )
    assert "secret-signature" in str(error)
    cfg = config(LocalFile())
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(Response([error]))):
        asyncio.run(module.SyntheticsBinaries(cfg).stage(module.mobile_version_key("version"), str(url)))
    # Cover failures while requesting the presigned URL as well as downloading it.
    cfg.source_client.post.side_effect = error
    asyncio.run(SyntheticsMobileApplicationsVersions(cfg).stage_version("other"))
    asyncio.run(
        SyntheticsTests(cfg)._stage_files(
            {"public_id": "test", "config": {"request": {"files": [{"bucketKey": "key"}]}}}
        )
    )
    stager = module.get_stager(cfg)
    asyncio.run(stager.flush_import({module.TESTS_TYPE, module.MOBILE_TYPE}))
    cfg.logger.error.assert_called()
    for call in cfg.logger.mock_calls:
        assert str(url) not in str(call)
        assert "secret-signature" not in str(call)
        assert "X-Amz-Signature" not in str(call)


@pytest.mark.parametrize("encoding", ["gzip", "identity", ""])
def test_download_rejects_content_encoding(tmp_path, monkeypatch, encoding):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    cfg = config(LocalFile())
    response = Response([b"abc"], 3)
    response.headers["Content-Encoding"] = encoding
    session = session_for(response)
    key = module.mobile_version_key("version")
    with patch.object(module.aiohttp, "ClientSession", return_value=session):
        asyncio.run(module.SyntheticsBinaries(cfg).stage(key, "https://download"))
    assert cfg.state.blob_storage.blob_size(key) is None
    assert session.get.call_args.kwargs["headers"] == {"Accept-Encoding": "identity"}


def test_stager_lists_once_and_counts_successful_writes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    storage = LocalFile()
    cfg = config(storage)
    cfg.synthetics_binaries_max_bytes = 6
    stager = module.SyntheticsBinaries(cfg)
    with patch.object(storage, "list_blobs", wraps=storage.list_blobs) as listing:
        with patch.object(module.aiohttp, "ClientSession", return_value=session_for(Response([b"abc"], 3))):
            for version in ["a", "b", "c"]:
                asyncio.run(stager.stage(module.mobile_version_key(version), "https://download"))
        listing.assert_called_once()
    assert storage.blob_size(module.mobile_version_key("a")) == 3
    assert storage.blob_size(module.mobile_version_key("b")) == 3
    assert storage.blob_size(module.mobile_version_key("c")) is None


def test_unresolvable_latest_warns_without_failing_import(tmp_path):
    module = staging_module()
    storage = LocalFile(source_resources_path=str(tmp_path))
    key = module.mobile_version_key("previous-latest")
    storage.put_blob(key, [b"existing"])
    cfg = config(storage)
    cfg.synthetics_binaries_max_bytes = len(b"existing")
    model = SyntheticsTests(cfg)
    model.versions = []
    payload = {
        "public_id": "test",
        "monitor_id": 1,
        "type": "mobile",
        "options": {"mobileApplication": {"applicationId": "app", "referenceType": "latest"}},
    }
    cfg.source_client.get.return_value = payload
    with patch.object(SyntheticsMobileApplicationsVersions, "stage_version", new_callable=AsyncMock) as stage:
        result = asyncio.run(model.import_resource(resource=payload))
    assert result[0] == "test#1"
    stage.assert_not_called()
    cfg.logger.warning.assert_called_once()
    stager = module.get_stager(cfg)
    new = module.mobile_version_key("new")
    asyncio.run(SyntheticsMobileApplicationsVersions(cfg).stage_version("new"))
    cfg.source_client.post.return_value = "https://download"
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(Response([b"new"], 3))):
        asyncio.run(stager.flush_import({module.TESTS_TYPE, module.MOBILE_TYPE}))
    assert storage.blob_size(new) is None
    assert "cap_exceeded" in str(cfg.logger.error.call_args_list)
    with patch.object(storage, "delete_blob", wraps=storage.delete_blob) as delete:
        stager.prune_import({module.TESTS_TYPE, module.MOBILE_TYPE})
    delete.assert_not_called()
    assert storage.read_blob(key) == b"existing"
    assert "Skipping Synthetics blob prune: unresolved references" in str(cfg.logger.info.call_args_list)


def test_local_blob_custom_source_path_and_cleanup(tmp_path, monkeypatch):
    from datadog_sync.utils.storage import local_file

    storage = LocalFile(source_resources_path=str(tmp_path / "custom"))
    key = "resources/blobs/synthetics_tests/test.bin"
    assert storage.put_blob(key, [b"abc"]) == 3
    assert (tmp_path / "custom" / key).read_bytes() == b"abc"
    assert storage.read_blob_range(key, 0, 1) == b"ab"
    assert storage.read_blob(key) == b"abc"
    assert storage.blob_size(key) == 3
    assert storage.list_blobs("resources/blobs/") == {key: 3}
    real_unlink = local_file.os.unlink
    output = None
    real_temporary = local_file.tempfile.NamedTemporaryFile

    def temporary(**kwargs):
        nonlocal output
        assert kwargs["suffix"] == ".staging"
        output = real_temporary(**kwargs)
        return output

    def unlink(path):
        assert output.closed
        real_unlink(path)

    def broken():
        yield b"bad"
        raise ValueError("incomplete")

    with patch.object(local_file.tempfile, "NamedTemporaryFile", side_effect=temporary):
        with patch.object(local_file.os, "unlink", side_effect=unlink):
            with pytest.raises(ValueError, match="incomplete"):
                storage.put_blob(key, broken())
    assert not list(tmp_path.rglob("*.staging"))
    assert storage.read_blob(key) == b"abc"
    storage.delete_blob(key)
    assert storage.list_blobs("resources/blobs/") == {}


@pytest.mark.parametrize("model_class", [SyntheticsTests, SyntheticsMobileApplicationsVersions])
def test_force_missing_dependency_sync_never_downloads_files(model_class, tmp_path, monkeypatch):
    from datadog_sync.utils.resources_handler import ResourcesHandler

    monkeypatch.chdir(tmp_path)
    cfg = config(LocalFile())
    cfg.command = Command.SYNC.value
    cfg.force_missing_dependencies = True
    payload = {
        "id": "version",
        "application_id": "app",
        "public_id": "test",
        "monitor_id": 1,
        "type": "mobile",
        "options": {
            "mobileApplication": {"applicationId": "app", "referenceId": "version", "referenceType": "version"}
        },
        "config": {"request": {"files": [{"bucketKey": "key"}]}},
    }
    cfg.source_client.get.return_value = payload
    model = model_class(cfg)
    if model_class is SyntheticsTests:
        model.versions = [{"id": "version", "application_id": "app"}]
    handler = object.__new__(ResourcesHandler)
    handler.config = cfg
    handler._emit = MagicMock()
    handler._resource_connections = MagicMock(return_value=(set(), set()))
    handler._dependency_graph = {}
    cfg.resources = {model.resource_type: model}

    # Use the real dependency callback; stub only its generic state/filter wrapper.
    async def import_dependency(_id, skip_filter):
        assert skip_filter
        imported_id, _ = await model.import_resource(_id=_id)
        return imported_id

    model._import_resource = import_dependency
    with patch.object(staging_module().aiohttp, "ClientSession") as session:
        asyncio.run(handler._force_missing_dep_import_cb((model.resource_type, "test")))
    cfg.source_client.get.assert_called()
    cfg.source_client.post.assert_not_called()
    session.assert_not_called()


@pytest.mark.parametrize("authoritative", [True, False])
def test_deferred_staging_sorted_deduplicated_and_cap_accounted(tmp_path, monkeypatch, authoritative):
    monkeypatch.chdir(tmp_path)
    module = staging_module()
    storage = LocalFile()
    cfg = config(storage)
    cfg.synthetics_binaries_max_bytes = 3
    stale = module.mobile_version_key("stale")
    storage.put_blob(stale, [b"old"])
    stager = module.get_stager(cfg)
    for version in ["b", "a", "a"]:
        asyncio.run(SyntheticsMobileApplicationsVersions(cfg).stage_version(version))
    cfg.source_client.post.assert_not_called()
    cfg.source_client.post.return_value = "https://download"
    types = {module.TESTS_TYPE, module.MOBILE_TYPE} if authoritative else {module.MOBILE_TYPE}
    with patch.object(storage, "list_blobs", wraps=storage.list_blobs) as listing:
        with patch.object(module.aiohttp, "ClientSession", return_value=session_for(Response([b"new"], 3))):
            asyncio.run(stager.flush_import(types))
        stager.prune_import(types)
        listing.assert_called_once()
    paths = [call.args[0] for call in cfg.source_client.post.call_args_list]
    assert paths == [f"/api/unstable/synthetics/mobile/applications/versions/{v}/download" for v in ["a", "b"]]
    assert storage.blob_size(module.mobile_version_key("a")) == (3 if authoritative else None)
    assert storage.blob_size(module.mobile_version_key("b")) is None
    assert storage.blob_size(stale) == (None if authoritative else 3)
    expected_counter = "counter=cap_exceeded " if authoritative else "counter=cap_exceeded_stale "
    assert expected_counter in str(cfg.logger.error.call_args_list)


def test_stager_async_lock_is_created_lazily():
    module = staging_module()
    stager = module.SyntheticsBinaries(config(MagicMock()))
    assert stager._lock is None
    assert not any(isinstance(value, (asyncio.Lock, asyncio.Semaphore)) for value in vars(module).values())


def test_import_flushes_after_forced_dependencies_before_prune(tmp_path, monkeypatch):
    from datadog_sync.utils.resources_handler import ResourcesHandler

    monkeypatch.chdir(tmp_path)
    module = staging_module()
    storage = LocalFile()
    cfg = config(storage)
    cfg.state.dump_state = MagicMock()
    cfg.force_missing_dependencies = True
    cfg.synthetics_binaries_max_bytes = 3
    storage.put_blob(module.mobile_version_key("old"), [b"old"])
    handler = object.__new__(ResourcesHandler)
    handler.config = cfg
    handler.worker = MagicMock()
    handler.worker.counter.failure = 0
    handler.worker.init_workers = AsyncMock()
    handler.worker.schedule_workers = AsyncMock()
    handler._discover_missing_dependencies = MagicMock(return_value=[(module.MOBILE_TYPE, "new")])

    async def imported():
        handler._authoritative_import_types = {module.MOBILE_TYPE, module.TESTS_TYPE}
        cfg.source_client.post.assert_not_called()

    async def dependencies():
        await SyntheticsMobileApplicationsVersions(cfg).stage_version("new")
        cfg.source_client.post.assert_not_called()

    handler.import_resources_without_saving = imported
    handler.worker.schedule_workers.side_effect = dependencies
    cfg.source_client.post.return_value = "https://download"
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(Response([b"new"], 3))):
        asyncio.run(handler.import_resources())
    assert storage.read_blob(module.mobile_version_key("new")) == b"new"
    assert storage.blob_size(module.mobile_version_key("old")) is None
    cfg.source_client.post.assert_awaited_once_with(
        "/api/unstable/synthetics/mobile/applications/versions/new/download", {}, redact_errors=True
    )


@pytest.mark.parametrize("command", [command.value for command in Command if command != Command.IMPORT])
@pytest.mark.parametrize("method", ["prune_import", "prune"])
def test_non_import_commands_never_prune_blobs(tmp_path, command, method):
    module = staging_module()
    storage = LocalFile(source_resources_path=str(tmp_path))
    key = module.mobile_version_key("existing")
    storage.put_blob(key, [b"existing"])
    cfg = config(storage)
    cfg.command = command
    stager = module.SyntheticsBinaries(cfg)
    with patch.object(storage, "delete_blob", wraps=storage.delete_blob) as delete:
        if method == "prune_import":
            stager.prune_import({module.TESTS_TYPE, module.MOBILE_TYPE})
        else:
            stager.prune(authoritative=True)
    delete.assert_not_called()
    assert storage.read_blob(key) == b"existing"


@pytest.mark.parametrize("command", [Command.MIGRATE.value, Command.RESET.value])
def test_migrate_and_reset_backup_leave_staged_files_untouched(tmp_path, command):
    from datadog_sync.utils.resources_handler import ResourcesHandler

    module = staging_module()
    storage = LocalFile(source_resources_path=str(tmp_path))
    keys = [module.mobile_version_key("existing"), module.test_file_key("test", "key")]
    for key in keys:
        storage.put_blob(key, [b"existing"])
    cfg = config(storage)
    cfg.command = command
    cfg.backup_before_reset = True
    cfg.force_missing_dependencies = False
    cfg.state.dump_state = MagicMock()
    cfg.state._data = SimpleNamespace(source={resource_type: {} for resource_type in cfg.resources_arg})
    handler = object.__new__(ResourcesHandler)
    handler.config = cfg
    handler.worker = MagicMock()
    handler.worker.counter.failure = 0

    async def imported():
        handler._authoritative_import_types = {module.TESTS_TYPE, module.MOBILE_TYPE}
        cfg._synthetics_binaries = None

    handler.import_resources_without_saving = imported
    with patch.object(storage, "delete_blob", wraps=storage.delete_blob) as delete:
        with patch.object(module.SyntheticsBinaries, "flush_import", new_callable=AsyncMock) as flush:
            with patch.object(module.SyntheticsBinaries, "prune_import", autospec=True) as prune:
                if command == Command.RESET.value:
                    asyncio.run(handler.reset())
                else:
                    asyncio.run(handler.import_resources())
            prune.assert_not_called()
        flush.assert_not_called()
    delete.assert_not_called()
    for key in keys:
        assert storage.read_blob(key) == b"existing"


def test_import_listing_failure_skips_staging_and_pruning(tmp_path):
    from datadog_sync.utils.resources_handler import ResourcesHandler

    module = staging_module()
    storage = LocalFile(source_resources_path=str(tmp_path))
    key = module.mobile_version_key("existing")
    storage.put_blob(key, [b"existing"])
    cfg = config(storage)
    cfg.force_missing_dependencies = False
    cfg.state.dump_state = MagicMock()
    handler = object.__new__(ResourcesHandler)
    handler.config = cfg
    handler.worker = MagicMock()
    handler.worker.counter.failure = 0

    async def imported():
        handler._authoritative_import_types = {module.TESTS_TYPE, module.MOBILE_TYPE}
        await SyntheticsMobileApplicationsVersions(cfg).stage_version("new")

    handler.import_resources_without_saving = imported
    secret_url = "https://storage/list?signature=secret"
    with patch.object(storage, "list_blobs", side_effect=ValueError(secret_url)) as listing:
        with patch.object(storage, "delete_blob", wraps=storage.delete_blob) as delete:
            with patch.object(module.aiohttp, "ClientSession") as session:
                asyncio.run(handler.import_resources())
                stager = module.get_stager(cfg)
                asyncio.run(stager.flush_import({module.TESTS_TYPE, module.MOBILE_TYPE}))
                asyncio.run(stager.stage(module.mobile_version_key("another"), "https://download"))
                stager.prune_import({module.TESTS_TYPE, module.MOBILE_TYPE})
                stager.prune(authoritative=True)
            session.assert_not_called()
        delete.assert_not_called()
        listing.assert_called_once()
    cfg.state.dump_state.assert_called_once()
    cfg.source_client.post.assert_not_called()
    cfg.logger.error.assert_called_once()
    assert "listing failed" in str(cfg.logger.error.call_args)
    assert "ValueError" in str(cfg.logger.error.call_args)
    assert "https://" not in str(cfg.logger.mock_calls)
    assert "secret" not in str(cfg.logger.mock_calls)
    assert storage.read_blob(key) == b"existing"


@pytest.mark.parametrize("failure_point", ["presigned", "upload", "complete", "close"])
def test_mobile_signed_url_errors_are_safe_through_apply_handler(tmp_path, failure_point):
    import aiohttp
    from yarl import URL
    from datadog_sync.utils.resources_handler import ResourcesHandler

    secret = "https://storage.invalid/file?signature=private-signature"
    error = aiohttp.ClientResponseError(SimpleNamespace(real_url=URL(secret)), (), status=403, message=secret)
    cfg = config(LocalFile(source_resources_path=str(tmp_path)))
    cfg.command = Command.SYNC.value
    cfg.skip_failed_resource_connections = False
    cfg.state.source = defaultdict(dict)
    cfg.state.destination = defaultdict(dict)
    cfg.state.blob_storage.put_blob(staging_module().mobile_version_key("version"), [b"app"])
    model = SyntheticsMobileApplicationsVersions(cfg)
    cfg.state.source[model.resource_type]["version"] = {"application_id": "app"}
    cfg.state.destination["synthetics_mobile_applications"]["app"] = {"id": "destination-app"}
    cfg.resources = {model.resource_type: model}
    model._send_action_metrics = AsyncMock()
    cfg.destination_client.post.side_effect = [
        (
            error
            if failure_point == "presigned"
            else {
                "file_name": "app",
                "multipart_presigned_urls_params": {"upload_id": "id", "key": "key", "urls": {"1": secret}},
            }
        ),
        error if failure_point == "complete" else {},
    ]
    session = MagicMock()
    response = Response([])
    response.headers = {"Etag": "etag"}
    response.read = AsyncMock()
    session.put.side_effect = error if failure_point == "upload" else None
    session.put.return_value = response
    session.close = AsyncMock(side_effect=error if failure_point == "close" else None)
    handler = object.__new__(ResourcesHandler)
    handler.config = cfg
    handler.worker = MagicMock()
    handler.sorter = MagicMock()
    handler._emit = MagicMock()
    with patch.object(staging_module().aiohttp, "ClientSession", return_value=session):
        asyncio.run(handler._apply_resource_cb((model.resource_type, "version")))
    handler.worker.counter.increment_failure.assert_called_once()
    logs = str(cfg.logger.mock_calls)
    assert secret not in logs
    assert "private-signature" not in logs
    assert "HTTP 403" in logs
    assert "private-signature" not in str(handler._emit.mock_calls)


@pytest.mark.parametrize("backend", [LocalFile, GCSBucket, AWSS3Bucket, AzureBlobContainer])
def test_blob_namespaces_isolate_all_operations_and_prune(tmp_path, backend):
    import io
    from botocore.exceptions import ClientError

    objects = {}

    def make_storage(namespace):
        if backend is LocalFile:
            return LocalFile(source_resources_path=str(tmp_path / namespace))
        storage = object.__new__(backend)
        storage.source_resources_path = namespace + "/"
        if backend is AWSS3Bucket:
            client = storage.client = MagicMock()
            storage.bucket_name = "shared"
            client.create_multipart_upload.return_value = {"UploadId": "upload"}
            pending = {}

            def upload_part(**kw):
                pending[kw["Key"]] = pending.get(kw["Key"], b"") + kw["Body"]
                return {"ETag": "etag"}

            client.upload_part.side_effect = upload_part
            client.complete_multipart_upload.side_effect = lambda **kw: objects.update(
                {kw["Key"]: pending.pop(kw["Key"])}
            )

            def head(**kw):
                if kw["Key"] not in objects:
                    raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
                return {"ContentLength": len(objects[kw["Key"]])}

            client.head_object.side_effect = head

            def read(**kw):
                data = objects[kw["Key"]]
                if "Range" in kw:
                    start, end = map(int, kw["Range"].split("=")[1].split("-"))
                    data = data[start : end + 1]
                return {"Body": io.BytesIO(data)}

            client.get_object.side_effect = read
            client.delete_object.side_effect = lambda **kw: objects.pop(kw["Key"], None)
            client.list_objects_v2.side_effect = lambda **kw: {
                "Contents": [
                    {"Key": key, "Size": len(data)} for key, data in objects.items() if key.startswith(kw["Prefix"])
                ]
            }
        elif backend is GCSBucket:
            bucket = storage.bucket = MagicMock()

            def blob(key):
                result = MagicMock()

                def writer(*args, **kwargs):
                    stream = io.BytesIO()
                    stream.close = lambda: objects.update({key: stream.getvalue()})
                    return stream

                result.open.side_effect = writer
                result.download_as_bytes.side_effect = lambda **kw: (
                    objects[key][kw.get("start", 0) : kw["end"] + 1] if "end" in kw else objects[key]
                )
                result.delete.side_effect = lambda: objects.pop(key, None)
                return result

            bucket.blob.side_effect = blob
            bucket.get_blob.side_effect = lambda key: (
                SimpleNamespace(size=len(objects[key])) if key in objects else None
            )
            bucket.list_blobs.side_effect = lambda **kw: [
                SimpleNamespace(name=k, size=len(v)) for k, v in objects.items() if k.startswith(kw["prefix"])
            ]
        else:
            from azure.core.exceptions import ResourceNotFoundError

            client = storage.container_client = MagicMock()

            def blob(key):
                result = MagicMock()
                pending = []
                result.stage_block.side_effect = lambda **kw: pending.append(kw["data"])
                result.commit_block_list.side_effect = lambda blocks: objects.update({key: b"".join(pending)})

                def properties():
                    if key not in objects:
                        raise ResourceNotFoundError()
                    return SimpleNamespace(size=len(objects[key]))

                result.get_blob_properties.side_effect = properties
                return result

            client.get_blob_client.side_effect = blob

            def download(key, **kw):
                data = objects[key]
                if "offset" in kw:
                    data = data[kw["offset"] : kw["offset"] + kw["length"]]
                return SimpleNamespace(readall=lambda: data)

            client.download_blob.side_effect = download
            client.delete_blob.side_effect = lambda key: objects.pop(key, None)
            client.list_blobs.side_effect = lambda **kw: [
                SimpleNamespace(name=k, size=len(v)) for k, v in objects.items() if k.startswith(kw["name_starts_with"])
            ]
        return storage

    first, second = make_storage("first"), make_storage("second")
    module = staging_module()
    key = module.mobile_version_key("shared-version")
    first.put_blob(key, [b"first"])
    assert second.blob_size(key) is None
    second.put_blob(key, [b"second"])
    assert first.blob_size(key) == 5
    assert second.blob_size(key) == 6
    assert first.read_blob(key) == b"first"
    assert second.read_blob_range(key, 1, 3) == b"eco"
    assert first.list_blobs(module.BLOBS_PREFIX) == {key: 5}
    assert second.list_blobs(module.BLOBS_PREFIX) == {key: 6}
    module.SyntheticsBinaries(config(second)).prune(authoritative=True)
    assert second.blob_size(key) is None
    assert first.read_blob(key) == b"first"
    first.delete_blob(key)
    assert first.list_blobs(module.BLOBS_PREFIX) == {}


@pytest.mark.parametrize("failure", ["download", "listing", "cap", "presigned"])
@pytest.mark.parametrize("emit_json", [False, True])
def test_recoverable_staging_errors_keep_import_cli_exit_zero(tmp_path, failure, emit_json, caplog):
    import logging
    import click
    from click.testing import CliRunner
    from datadog_sync.commands.shared import utils
    from datadog_sync.utils.log import Log

    module = staging_module()
    storage = LocalFile(source_resources_path=str(tmp_path))
    cfg = config(storage)
    cfg.logger = Log(False, emit_json=emit_json)
    cfg.emit_json = emit_json
    cfg.fatal_error = False
    cfg.init_async = AsyncMock()
    cfg.exit_async = AsyncMock()
    if failure == "cap":
        cfg.synthetics_binaries_max_bytes = 0
    if failure == "presigned":
        cfg.source_client.post.side_effect = ValueError("private-signature")
    else:
        cfg.source_client.post.return_value = "https://download"
    if failure == "listing":
        storage.list_blobs = MagicMock(side_effect=ValueError("private-signature"))
    stager = module.SyntheticsBinaries(cfg)
    stager.queue(module.mobile_version_key("version"), "/download", {})
    handler = MagicMock()
    handler.init_async = AsyncMock()

    async def imported():
        await stager.flush_import({module.MOBILE_TYPE, module.TESTS_TYPE})

    handler.import_resources = AsyncMock(side_effect=imported)
    handler.outcome_counts = {}

    @click.command()
    def command():
        utils.run_cmd(Command.IMPORT)

    caplog.set_level(logging.ERROR)
    with patch.object(utils, "prepare_invocation", return_value={}), patch.object(utils, "root_options"), patch.object(
        utils, "build_config", return_value=cfg
    ), patch.object(utils, "ResourcesHandler", return_value=handler), patch.object(
        module.aiohttp, "ClientSession", return_value=session_for(Response([b"app"], 3, failed=failure == "download"))
    ):
        result = CliRunner().invoke(command)
    assert result.exit_code == 0, result.output
    assert not cfg.logger.exception_logged
    if emit_json:
        assert '"level":"error"' in result.output.replace(" ", "")
    else:
        assert any(record.levelno == logging.ERROR for record in caplog.records)
    cfg.logger.logger.handlers.clear()
    cfg.logger.logger.propagate = True


@pytest.mark.parametrize("known_length", [False, True])
def test_oversized_test_file_is_not_staged(tmp_path, monkeypatch, known_length):
    module = staging_module()
    monkeypatch.setattr(module, "TEST_FILE_MAX_BYTES", 4)
    storage = LocalFile(source_resources_path=str(tmp_path))
    cfg = config(storage)
    key = module.test_file_key("test", "file")
    response = Response([b"123", b"45"], 5 if known_length else None)
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(response)):
        asyncio.run(module.SyntheticsBinaries(cfg).stage(key, "https://download"))
    assert storage.blob_size(key) is None
    assert "test file exceeds" in str(cfg.logger.error.mock_calls)


def test_oversized_staged_test_file_skips_before_read(tmp_path):
    module = staging_module()
    storage = LocalFile(source_resources_path=str(tmp_path))
    cfg = config(storage)
    key = module.test_file_key("test", "file")
    storage.put_blob(key, [b"old"])
    with patch.object(storage, "blob_size", return_value=module.TEST_FILE_MAX_BYTES + 1), patch.object(
        storage, "read_blob"
    ) as read, patch.object(storage, "read_blob_range") as ranged:
        with pytest.raises(SkipResource, match="test file exceeds"):
            asyncio.run(SyntheticsTests(cfg)._download_file("test", "file"))
    read.assert_not_called()
    ranged.assert_not_called()
    cfg.logger.error.assert_called_once()


@pytest.mark.parametrize("status", [429, 500, 503])
def test_presigned_metadata_retries_never_log_signed_urls(status, caplog):
    import aiohttp
    from yarl import URL
    from datadog_sync.utils.custom_client import request_with_retry

    secret = "https://storage.invalid/file?signature=private-signature"
    response = MagicMock()
    response.text = AsyncMock(return_value=secret)
    response.raise_for_status.side_effect = aiohttp.ClientResponseError(
        SimpleNamespace(real_url=URL(secret)), (), status=status, message=secret, headers={}
    )
    if status == 429:
        response.raise_for_status.side_effect.headers = {"x-ratelimit-reset": "0"}
    response.__aenter__.return_value = response
    response.__aexit__.return_value = False
    seen_kwargs = []

    @request_with_retry
    async def request(client, **kwargs):
        seen_kwargs.append(kwargs)
        return response

    client = SimpleNamespace(retry_timeout=1, overload_status_counter=defaultdict(int))
    with patch("datadog_sync.utils.custom_client.asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(Exception):
            asyncio.run(request(client, redact_errors=True))
    assert seen_kwargs and all("redact_errors" not in kwargs for kwargs in seen_kwargs)
    assert caplog.records
    assert "private-signature" not in caplog.text
    assert "https://" not in caplog.text


def test_test_file_at_size_limit_uses_bounded_inline_read(tmp_path, monkeypatch):
    module = staging_module()
    monkeypatch.setattr(module, "TEST_FILE_MAX_BYTES", 4)
    monkeypatch.setattr("datadog_sync.model.synthetics_tests.TEST_FILE_MAX_BYTES", 4)
    storage = LocalFile(source_resources_path=str(tmp_path))
    cfg = config(storage)
    key = module.test_file_key("test", "file")
    with patch.object(module.aiohttp, "ClientSession", return_value=session_for(Response([b'"ok"'], 4))):
        asyncio.run(module.SyntheticsBinaries(cfg).stage(key, "https://download"))
    payload = {"config": {"request": {"files": [{"bucketKey": "file"}]}}}
    with patch.object(storage, "read_blob", side_effect=AssertionError("unbounded read")), patch.object(
        storage, "read_blob_range", wraps=storage.read_blob_range
    ) as read:
        asyncio.run(SyntheticsTests(cfg)._replicate_files("test", payload))
    read.assert_called_once_with(key, 0, 3)
    assert payload["config"]["request"]["files"] == [{"content": "ok", "size": 2}]
    cfg.logger.error.assert_not_called()


@pytest.mark.parametrize("emit_json", [False, True])
def test_nonfatal_error_does_not_clear_previous_fatal_error(emit_json):
    from datadog_sync.utils.log import Log

    logger = Log(False, emit_json=emit_json)
    logger.error("fatal error")
    logger.error("recoverable error", fatal=False)
    assert logger.exception_logged
    logger.logger.handlers.clear()
    logger.logger.propagate = True


@pytest.mark.parametrize("model_class", [SyntheticsTests, SyntheticsMobileApplicationsVersions])
@pytest.mark.parametrize("failure_point", ["presigned", "download"])
def test_legacy_download_exceptions_are_sanitized(model_class, failure_point):
    import aiohttp
    from yarl import URL

    module = staging_module()
    secret = "https://storage.invalid/file?signature=private-signature"
    error = aiohttp.ClientResponseError(SimpleNamespace(real_url=URL(secret)), (), status=403, message=secret)
    cfg = config(MagicMock())
    cfg.stage_synthetics_binaries = False
    cfg.source_client.post.side_effect = error if failure_point == "presigned" else None
    cfg.source_client.post.return_value = secret
    session = session_for(Response([]))
    session.get.side_effect = error
    model = model_class(cfg)
    with patch.object(module.aiohttp, "ClientSession", return_value=session):
        with pytest.raises(module.SyntheticsBinaryError, match="HTTP 403") as caught:
            if model_class is SyntheticsTests:
                asyncio.run(model._download_file_legacy("test", "file"))
            else:
                asyncio.run(model._download_mobile_version_legacy("version"))
    assert "private-signature" not in str(caught.value)
    assert caught.value.__suppress_context__
