"""Group-aware Cast speakers, using the Google Cast integration's connections."""

from __future__ import annotations

from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import (
    Event,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType

from .const import CAST_DOMAIN, CONF_HIDDEN, DOMAIN
from .session import CastSessions

PLATFORMS = [Platform.MEDIA_PLAYER]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type CastGroupSyncConfigEntry = ConfigEntry[CastSessions]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the action once, without retaining an entry across reloads."""

    async def get_membership(call: ServiceCall) -> ServiceResponse:
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if len(entries) != 1:
            raise HomeAssistantError("Cast Group Sync is not loaded")
        entry: CastGroupSyncConfigEntry = entries[0]
        return entry.runtime_data.membership()

    async_register_admin_service(
        hass,
        DOMAIN,
        "get_membership",
        get_membership,
        supports_response=SupportsResponse.ONLY,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: CastGroupSyncConfigEntry) -> bool:
    """Set up from a config entry."""
    entry.runtime_data = CastSessions(hass)

    async def _shutdown(_event: Event) -> None:
        await entry.runtime_data.async_shutdown()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _shutdown)
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CastGroupSyncConfigEntry) -> bool:
    """Unload a config entry; show the Google Cast entities again if disabled."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_shutdown()
    if unloaded and entry.disabled_by is not None:
        _unhide_cast_entities(hass, entry)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_HIDDEN: []}
        )
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: CastGroupSyncConfigEntry) -> None:
    """Show the Google Cast entities again."""
    _unhide_cast_entities(hass, entry)


@callback
def _unhide_cast_entities(hass: HomeAssistant, entry: ConfigEntry) -> None:
    registry = er.async_get(hass)
    for unique_id in entry.data.get(CONF_HIDDEN, []):
        entity_id = registry.async_get_entity_id(MEDIA_PLAYER_DOMAIN, CAST_DOMAIN, unique_id)
        entity = registry.async_get(entity_id) if entity_id else None
        if entity and entity.hidden_by is er.RegistryEntryHider.INTEGRATION:
            registry.async_update_entity(entity.entity_id, hidden_by=None)
