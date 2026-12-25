"""Data coordinator for the Golmar Local integration.

Polls the add-on control API (port 8099) for call state and health, and fetches
the doorbell snapshot (with a short retry, because the call event arrives a
fraction of a second before the monitor finishes uploading the image).
"""
from __future__ import annotations

import asyncio
import logging
from urllib.parse import quote
from datetime import datetime, timedelta
from typing import Any

from aiohttp import ClientTimeout

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    SNAPSHOT_INITIAL_DELAY,
    SNAPSHOT_MIN_BYTES,
    SNAPSHOT_RETRIES,
    SNAPSHOT_RETRY_DELAY,
)

_LOGGER = logging.getLogger(__name__)


class GolmarLocalCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll the local-cloud add-on and track doorbell calls."""

    def __init__(
        self, hass: HomeAssistant, host: str, port: int, scan_interval: int, token: str = ""
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )
        self._host = host
        self._port = port
        self._token = token or ""
        # Sent with every request when the add-on has a control_token.
        self._headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        self._session = async_get_clientsession(hass)
        self._ring_on = False
        self.ring_event_ts: datetime | None = None
        self.snapshot: bytes | None = None
        self.snapshot_ts: datetime | None = None

    def _url(self, path: str) -> str:
        return f"http://{self._host}:{self._port}{path}"

    @property
    def host(self) -> str:
        return self._host

    @property
    def port(self) -> int:
        return self._port

    @property
    def stream_url(self) -> str:
        """HTTP MPEG-TS live stream served by the add-on (on demand)."""
        # A media player cannot send headers, so the token travels in the query.
        if self._token:
            return self._url(f"/stream.ts?token={quote(self._token, safe='')}")
        return self._url("/stream.ts")

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            async with self._session.get(
                self._url("/status"), headers=self._headers, timeout=ClientTimeout(total=5)
            ) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)
        except Exception as err:  # noqa: BLE001 - surface any transport error uniformly
            raise UpdateFailed(f"Error talking to the add-on: {err}") from err

        ring = bool(data.get("ring"))
        if ring and not self._ring_on:
            # Rising edge: a new doorbell call.
            self.ring_event_ts = dt_util.utcnow()
            self.hass.async_create_task(self._fetch_snapshot())
        self._ring_on = ring
        return data

    async def _fetch_snapshot(self) -> None:
        """Fetch the caller snapshot, waiting for the upload to finish."""
        await asyncio.sleep(SNAPSHOT_INITIAL_DELAY)
        for _ in range(SNAPSHOT_RETRIES):
            try:
                async with self._session.get(
                    self._url("/last.jpg"), headers=self._headers, timeout=ClientTimeout(total=5)
                ) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if len(data) >= SNAPSHOT_MIN_BYTES and data[:2] == b"\xff\xd8":
                            self.snapshot = data
                            self.snapshot_ts = dt_util.utcnow()
                            self.async_update_listeners()
                            return
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("snapshot fetch retry: %s", err)
            await asyncio.sleep(SNAPSHOT_RETRY_DELAY)
        _LOGGER.warning("No fresh snapshot available after a call")

    async def async_wake(self) -> None:
        """Ask the monitor to open its video channel."""
        try:
            async with self._session.get(
                self._url("/wake"), headers=self._headers, timeout=ClientTimeout(total=5)
            ) as resp:
                resp.raise_for_status()
        except Exception as err:  # noqa: BLE001
            _LOGGER.error("wake request failed: %s", err)
            raise

    async def async_open(self) -> str:
        """Open the door (local /tdkcgi unlock, performed by the add-on)."""
        try:
            async with self._session.get(
                self._url("/open"), headers=self._headers, timeout=ClientTimeout(total=25)
            ) as resp:
                text = (await resp.text()).strip()
                if resp.status != 200:
                    raise HomeAssistantError(f"Door open failed: {text or resp.status}")
                return text
        except HomeAssistantError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.error("open request failed: %s", err)
            raise HomeAssistantError(f"Door open request failed: {err}") from err
