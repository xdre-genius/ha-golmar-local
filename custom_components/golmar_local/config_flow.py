"""Config flow for the Golmar Local integration."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from aiohttp import ClientResponseError, ClientTimeout

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .const import (
    CONF_HOST,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)


async def _probe(hass, host: str, port: int, token: str = "") -> dict[str, Any]:
    session = async_get_clientsession(hass)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with session.get(
        f"http://{host}:{port}/status", headers=headers, timeout=ClientTimeout(total=5)
    ) as resp:
        resp.raise_for_status()
        return await resp.json(content_type=None)


class GolmarConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Golmar Local."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovered: dict[str, Any] = {}

    async def async_step_hassio(
        self, discovery_info: HassioServiceInfo
    ) -> ConfigFlowResult:
        """Handle discovery pushed by the Golmar Local Cloud add-on."""
        cfg = discovery_info.config or {}
        host = cfg.get("host")
        port = cfg.get("port", DEFAULT_PORT)
        token = cfg.get("token", "")
        if not host:
            return self.async_abort(reason="cannot_connect")
        try:
            data = await _probe(self.hass, host, port, token)
        except Exception:  # noqa: BLE001
            return self.async_abort(reason="cannot_connect")
        await self.async_set_unique_id(str(data.get("devid") or f"{host}:{port}"))
        self._abort_if_unique_id_configured()
        self._discovered = {CONF_HOST: host, CONF_PORT: port, CONF_TOKEN: token}
        self.context["title_placeholders"] = {"name": "Golmar Local"}
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="Golmar Local", data=self._discovered)
        return self.async_show_form(step_id="hassio_confirm")

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST]
            port = user_input[CONF_PORT]
            token = user_input.get(CONF_TOKEN, "").strip()
            try:
                data = await _probe(self.hass, host, port, token)
            except ClientResponseError as err:
                errors["base"] = "invalid_auth" if err.status == 401 else "cannot_connect"
            except Exception:  # noqa: BLE001
                errors["base"] = "cannot_connect"
            else:
                unique = str(data.get("devid") or f"{host}:{port}")
                await self.async_set_unique_id(unique)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="Golmar Local",
                    data={CONF_HOST: host, CONF_PORT: port, CONF_TOKEN: token},
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=DEFAULT_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
                vol.Optional(CONF_TOKEN, default=""): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return GolmarOptionsFlow()


class GolmarOptionsFlow(OptionsFlow):
    """Handle options (polling interval)."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        schema = vol.Schema(
            {
                vol.Optional(CONF_SCAN_INTERVAL, default=current): vol.All(
                    int, vol.Range(min=1, max=60)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
