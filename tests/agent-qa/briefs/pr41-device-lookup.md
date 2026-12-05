# fix: replace deprecated device_registry.async_get_device lookups

## Summary
Home Assistant now logs a deprecation warning (removal in **2027.8.0**) when integrations call `device_registry.async_get_device(identifiers=...)`, because device identifiers are no longer unique across config entries.

```
Detected that custom integration 'etsyapp' calls `device_registry.async_get_device`, which is deprecated ...
  at custom_components/etsyapp/coordinator.py, line 828
  at custom_components/etsyapp/__init__.py, line 141
```

## Changes
- Add `async_get_entry_device(hass, entry_id)` in `utils.py`, which scopes the lookup to the entry's own devices via `dr.async_entries_for_config_entry`. This works on the minimum supported HA (2025.8.3), unlike the new `async_get_device_by_identifier`.
- Use it in the coordinator's device-trigger check and in the `fire_test_event` service (a third call site the log didn't show).
- `cleanup_old_device` now takes the entry ID and removes that entry's devices with the legacy malformed `(DOMAIN,)` identifier, replacing the registry-wide lookup.
- Update the coordinator tests to patch the helper, and add `tests/test_device_lookup.py`, which uses a real device registry to test entry scoping and the cleanup.

## Testing
- `pytest`: 54 passed (HA 2026.3.4)
- New tests also pass with `-W error::DeprecationWarning`
