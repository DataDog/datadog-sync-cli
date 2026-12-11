"""Opt-in staged Synthetics files, separate from JSON state."""

import asyncio
import hashlib
import ssl
from functools import wraps
from typing import Iterable
from urllib.parse import quote

import aiohttp
import certifi
from yarl import URL

from datadog_sync.constants import Command
from datadog_sync.utils.resource_utils import SkipResource


BLOBS_PREFIX = "resources/blobs/"
MOBILE_TYPE = "synthetics_mobile_applications_versions"
TESTS_TYPE = "synthetics_tests"
# Test files are inline JSON at apply time; use a conservative limit until an API limit is documented.
TEST_FILE_MAX_BYTES = 10 * 1024**2
_CHUNK_SIZE = 8 * 1024**2


class SyntheticsBinaryError(Exception):
    """Safe to log at command boundaries without exposing signed URLs."""

    def __init__(self, error):
        status = getattr(error, "status", None)
        super().__init__(f"HTTP {status}" if isinstance(status, int) else type(error).__name__)


def sanitize_binary_errors(func):
    @wraps(func)
    async def wrapped(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except (SkipResource, SyntheticsBinaryError):
            raise
        except Exception as error:
            raise SyntheticsBinaryError(error) from None

    return wrapped


def mobile_version_key(version_id: str) -> str:
    return f"{BLOBS_PREFIX}{MOBILE_TYPE}/{quote(version_id, safe='')}.bin"


def test_file_key(public_id: str, bucket_key: str) -> str:
    digest = hashlib.sha1(bucket_key.encode()).hexdigest()[:16]
    safe_id = quote(public_id.replace(":", ".").replace("#", "."), safe="")
    return f"{BLOBS_PREFIX}{TESTS_TYPE}/{safe_id}.{digest}.bin"


def get_stager(config):
    stager = getattr(config, "_synthetics_binaries", None)
    if not isinstance(stager, SyntheticsBinaries):
        stager = SyntheticsBinaries(config)
        config._synthetics_binaries = stager
    return stager


class SyntheticsBinaries:
    def __init__(self, config):
        self.config = config
        self.storage = config.state.blob_storage
        self.referenced = set()
        self.unresolved_references = False
        # Serialize each org's cap check and publication, including unknown-length downloads.
        self._lock = None
        self._blobs = None
        self._listing_failed = False
        self._total = 0
        self._pending = {}
        self._authoritative = False

    def queue(self, key: str, path: str, payload: dict) -> None:
        if self.config.command != Command.IMPORT.value:
            return
        self.referenced.add(key)
        self._pending[key] = (path, payload)

    def _list_blobs(self):
        if self._blobs is None:
            # Cap and prune assume one IMPORT per organization; callers must serialize imports.
            self._blobs = self.storage.list_blobs(BLOBS_PREFIX)
            self._total = sum(
                size for key, size in self._blobs.items() if not self._authoritative or key in self.referenced
            )
        return self._blobs

    async def flush_import(self, authoritative_types) -> None:
        if self.config.command != Command.IMPORT.value or self._listing_failed:
            return
        # Count stale bytes unless this import can safely prune them.
        self._authoritative = (
            {MOBILE_TYPE, TESTS_TYPE}.issubset(authoritative_types)
            and not self.unresolved_references
            and not self._listing_failed
        )
        try:
            self._list_blobs()
        except Exception as error:
            self._listing_failed = True
            self.config.logger.error(
                "Skipping Synthetics binary staging and pruning: blob listing failed " f"error={type(error).__name__}",
                fatal=False,
            )
            return
        for key in sorted(self._pending):
            try:
                if self.existing(key):
                    continue
                path, payload = self._pending[key]
                response = await self.config.source_client.post(path, payload, redact_errors=True)
                url = response["url"] if isinstance(response, dict) else response.strip("\"'")
                await self.stage(key, url)
            except Exception as error:
                self.config.logger.error(
                    f"synthetics-binaries counter=failed value=1 key={key} error={type(error).__name__}", fatal=False
                )
        self._pending.clear()

    def _cap_exceeded(self, key):
        counter = "cap_exceeded" if self._authoritative else "cap_exceeded_stale"
        self.config.logger.error(f"synthetics-binaries counter={counter} value=1 key={key}", fatal=False)

    def existing(self, key: str) -> bool:
        self.referenced.add(key)
        if self.storage.blob_size(key) is not None:
            self.config.logger.info(f"synthetics-binaries counter=already_staged value=1 key={key}")
            return True
        return False

    async def stage(self, key: str, url: str) -> None:
        if self.config.command != Command.IMPORT.value or self._listing_failed:
            return
        self.referenced.add(key)
        if self._lock is None:
            self._lock = asyncio.Lock()
        try:
            async with self._lock:
                if self.existing(key):
                    return
                self._list_blobs()
                remaining = self.config.synthetics_binaries_max_bytes - self._total
                context = ssl.create_default_context(cafile=certifi.where())
                async with aiohttp.ClientSession(
                    connector=aiohttp.TCPConnector(ssl=context),
                    trust_env=self.config.source_client.trust_env,
                    auto_decompress=False,
                ) as session:
                    async with session.get(URL(url, encoded=True), headers={"Accept-Encoding": "identity"}) as response:
                        if response.status != 200:
                            raise ValueError(f"download returned HTTP {response.status}")
                        if "Content-Encoding" in response.headers:
                            raise ValueError("download returned Content-Encoding")
                        header = response.headers.get("Content-Length")
                        expected = int(header) if header is not None else None
                        if expected is not None and expected < 0:
                            raise ValueError("invalid Content-Length")
                        if (
                            key.startswith(f"{BLOBS_PREFIX}{TESTS_TYPE}/")
                            and expected is not None
                            and expected > TEST_FILE_MAX_BYTES
                        ):
                            self.config.logger.error(
                                f"test file exceeds {TEST_FILE_MAX_BYTES} byte limit key={key}", fatal=False
                            )
                            return
                        if remaining < 0 or (expected is not None and expected > remaining):
                            self._cap_exceeded(key)
                            return
                        size = await self._stream(key, response, expected, remaining)
                        self._blobs[key] = size
                        self._total += size
                self.config.logger.info(f"synthetics-binaries counter=staged value=1 key={key} bytes={size}")
        except Exception as error:
            self.config.logger.error(
                f"synthetics-binaries counter=failed value=1 key={key} error={type(error).__name__}", fatal=False
            )

    async def _stream(self, key, response, expected, remaining):
        loop = asyncio.get_running_loop()
        queue = asyncio.Queue(maxsize=4)

        def chunks() -> Iterable[bytes]:
            while True:
                item = asyncio.run_coroutine_threadsafe(queue.get(), loop).result()
                if isinstance(item, BaseException):
                    raise item
                if item is None:
                    return
                yield item

        writer = loop.run_in_executor(None, self.storage.put_blob, key, chunks())

        async def send(item):
            queued = asyncio.create_task(queue.put(item))
            try:
                await asyncio.wait([queued, writer], return_when=asyncio.FIRST_COMPLETED)
                if writer.done():
                    writer.result()
                    if item is None:
                        return
                    raise RuntimeError("blob writer stopped before download finished")
                await queued
            finally:
                if not queued.done():
                    queued.cancel()
                    await asyncio.gather(queued, return_exceptions=True)

        size = 0
        try:
            async for chunk in response.content.iter_chunked(_CHUNK_SIZE):
                size += len(chunk)
                if key.startswith(f"{BLOBS_PREFIX}{TESTS_TYPE}/") and size > TEST_FILE_MAX_BYTES:
                    self.config.logger.error(
                        f"test file exceeds {TEST_FILE_MAX_BYTES} byte limit key={key}", fatal=False
                    )
                    raise ValueError("test file size limit exceeded")
                if size > remaining:
                    self._cap_exceeded(key)
                    raise ValueError("binary cap exceeded")
                if expected is not None and size > expected:
                    raise ValueError("Content-Length mismatch")
                await send(chunk)
            if expected is not None and size != expected:
                raise ValueError("Content-Length mismatch")
            await send(None)
            written = await writer
            if written != size:
                self.storage.delete_blob(key)
                raise ValueError("blob size mismatch")
            return written
        except BaseException as error:
            if not writer.done():
                try:
                    await send(error)
                except BaseException:
                    pass
            await asyncio.gather(writer, return_exceptions=True)
            raise

    def prune_import(self, authoritative_types) -> None:
        if self.config.command != Command.IMPORT.value or self._listing_failed:
            return
        if self.unresolved_references:
            self.config.logger.info("Skipping Synthetics blob prune: unresolved references")
            return
        required = {MOBILE_TYPE, TESTS_TYPE}
        if not required.issubset(authoritative_types):
            self.config.logger.info(
                "Skipping Synthetics blob prune: tests and mobile versions were not both imported authoritatively"
            )
            return
        self.prune(authoritative=True)

    def prune(self, authoritative: bool) -> None:
        if self.config.command != Command.IMPORT.value or self._listing_failed or not authoritative:
            return
        # Materialize the entire listing before any deletion; a failed page must not prune.
        blobs = self._list_blobs()
        for key in blobs:
            if key.startswith((f"{BLOBS_PREFIX}{MOBILE_TYPE}/", f"{BLOBS_PREFIX}{TESTS_TYPE}/")):
                if key not in self.referenced:
                    self.storage.delete_blob(key)
                    self.config.logger.info(f"synthetics-binaries counter=pruned value=1 key={key}")
