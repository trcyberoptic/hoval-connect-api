"""Home Assistant version compatibility without raising our minimum version."""

__all__ = ["DEVICE_INFO_HAS_VIA_DEVICE_ID", "HovalOptionsFlowBase", "OPTIONS_FLOW_RELOADS"]

import dataclasses

from homeassistant.helpers.device_registry import DeviceInfo

try:
    from homeassistant.config_entries import OptionsFlowWithReload as HovalOptionsFlowBase
except ImportError:  # Home Assistant versions before OptionsFlowWithReload existed
    from homeassistant.config_entries import OptionsFlow as HovalOptionsFlowBase

    OPTIONS_FLOW_RELOADS = False
else:
    OPTIONS_FLOW_RELOADS = True

# Home Assistant 2026.8 added via_device_id (the parent's registry id); 2026.9
# deprecates the via_device identifier tuple, which stops working in 2027.8.
# From 2026.12 DeviceInfo is a dataclass and reading TypedDict's
# __required_keys__ / __optional_keys__ logs a deprecation warning (removed in
# 2027.12). Older versions only know the TypedDict.
if dataclasses.is_dataclass(DeviceInfo):
    _DEVICE_INFO_FIELDS = frozenset(field.name for field in dataclasses.fields(DeviceInfo))
else:
    _DEVICE_INFO_FIELDS = getattr(DeviceInfo, "__required_keys__", frozenset()) | getattr(
        DeviceInfo, "__optional_keys__", frozenset()
    )
DEVICE_INFO_HAS_VIA_DEVICE_ID = "via_device_id" in _DEVICE_INFO_FIELDS
