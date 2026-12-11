"""Opt-in staged Synthetics files, separate from JSON state."""

import asyncio
import hashlib
import ssl
from typing import Iterable
from urllib.parse import quote

import aiohttp
import certifi
from yarl import URL


BLOBS_PREFIX = "resources/blobs/"
MOBILE_TYPE = "synthetics_mobile_applications_versions"
TESTS_TYPE = "synthetics_tests"
_DOWNLOADS = asyncio.Semaphore(2)
_CHUNK_SIZE = 8 * 1024**2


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
        # Serialize each org's cap check and publication, including unknown-length downloads.
        self._lock = asyncio.Lock()

    def existing(self, key: str) -> bool:
        self.referenced.add(key)
        if self.storage.blob_size(key) is not None:
            self.config.logger.info(f"synthetics-binaries counter=already_staged value=1 key={key}")
            return True
        return False

    async def stage(self, key: str, url: str) -> None:
        self.referenced.add(key)
        try:
            async with _DOWNLOADS, self._lock:
                if self.existing(key):
                    return
                # Cap and prune assume one IMPORT per org; managed-sync holds the per-org dispatch lock.
                total = sum(self.storage.list_blobs(BLOBS_PREFIX).values())
                remaining = self.config.synthetics_binaries_max_bytes - total
                context = ssl.create_default_context(cafile=certifi.where())
                async with aiohttp.ClientSession(
                    connector=aiohttp.TCPConnector(ssl=context),
                    trust_env=self.config.source_client.trust_env,
                    auto_decompress=False,
                ) as session:
                    async with session.get(URL(url, encoded=True)) as response:
                        response.raise_for_status()
                        if not 200 <= response.status < 300:
                            raise ValueError(f"download returned HTTP {response.status}")
                        header = response.headers.get("Content-Length")
                        expected = int(header) if header is not None else None
                        if expected is not None and expected < 0:
                            raise ValueError("invalid Content-Length")
                        if remaining < 0 or (expected is not None and expected > remaining):
                            self.config.logger.error(f"synthetics-binaries counter=cap_exceeded value=1 key={key}")
                            return
                        size = await self._stream(key, response, expected, remaining)
                self.config.logger.info(f"synthetics-binaries counter=staged value=1 key={key} bytes={size}")
        except Exception as error:
            self.config.logger.error(f"synthetics-binaries counter=failed value=1 key={key} error={error}")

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
                if size > remaining:
                    self.config.logger.error(f"synthetics-binaries counter=cap_exceeded value=1 key={key}")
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
        required = {MOBILE_TYPE, TESTS_TYPE}
        if not required.issubset(authoritative_types):
            self.config.logger.info(
                "Skipping Synthetics blob prune: tests and mobile versions were not both imported authoritatively"
            )
            return
        self.prune(authoritative=True)

    def prune(self, authoritative: bool) -> None:
        if not authoritative:
            return
        # Materialize the entire listing before any deletion; a failed page must not prune.
        blobs = self.storage.list_blobs(BLOBS_PREFIX)
        for key in blobs:
            if key.startswith((f"{BLOBS_PREFIX}{MOBILE_TYPE}/", f"{BLOBS_PREFIX}{TESTS_TYPE}/")):
                if key not in self.referenced:
                    self.storage.delete_blob(key)
                    self.config.logger.info(f"synthetics-binaries counter=pruned value=1 key={key}")
