# Changelog

## v2027.01.3

HACS catalog review compliance release (follow-up to `v2027.01.2`). Published as a new version so Home Assistant / HACS users receive the update automatically.

Breaking changes:
- **`SL_CP_AIR` `P4` target temperature is now a read-only diagnostic `sensor` (`°C`).** Because LifeSmart's *Smart Device Specification* v2.33 (§2.9.4, p.57) leaves the command column blank, `climate.set_temperature` is no longer supported on `SL_CP_AIR` and `temperature` is no longer exposed on the `climate` entity; read the setpoint from the new diagnostic `sensor` instead.
- **`SL_CP_DN` `P2` relay is now a read-only diagnostic `binary_sensor` (`device_class: running`).** Because v2.33 (§2.9.3, p.55) leaves the command column blank, the previous writable `switch` entity is replaced; delete the unavailable orphan `switch` entity manually in the entity registry after upgrading.
- **`SL_TR_ACIPM` `P3` VOC setpoint is now a read-only diagnostic `sensor` (`ppm`).** Because v2.33 (§2.9.2, p.55) gives only scaling without specifying the command `type`, the previous writable `number` entity is replaced; delete the unavailable orphan `number` entity manually in the entity registry after upgrading.
- **Removed models without official IO tables: `V_IND_S`, `SL_SC_B1`, `SL_P_B`, and `SL_SC_CV`.** None of these models have an IO specification table in LifeSmart's official PDFs (`SL_SC_CV` only appears by name in the appendix and created zero entities). Delete any unavailable orphan entities manually in the entity registry after upgrading.

Other changes:
- **Official specification provenance documented** across all 8 READMEs, citing LifeSmart *Smart Device Specification* v2.33 (2025-09-15), *Cloud Platform OpenAPI* v1.40 (2025-12-12), *Local Web API* v2.1 and its official add-ons (DEFED, DEFED Keypad, Door Lock, SPOT/IR), and *ZigBee API* (cloud v2.4 / local v1.0). The mapped §2.8.1 entities for the 4 appendix-only door locks (`SL_LK_SWIFTE`, `OD_JIUWANLI_LOCK1`, `SL_P_BDLK`, `V_DUNJIA_P`) are read-only, while separate admin-only Local Web actions (such as `control_door_lock_swifte` for `SL_LK_SWIFTE` and `unlock_door`) remain available.
- Kept `SL_P` `P2–P4` writable to preserve existing relay users (corrected misleading comments to cite v2.33 p.62–63 Note).
- Updated stale v2.32 appendix page citations (+3 offset in v2.33) and UI temperature clamp comments in `specs/`.
- Updated supported model counts: 158 documented device models (121 static + 37 SUBLIME CoTP `V_COTP`) across 12 categories.
- Fixed the Russian README pluralization after the CI test count.

## v2027.01.2

HACS catalog review compliance release.

Breaking changes:
- **Integration domain renamed from `lifesmart` to `lifesmart_iot`** (`custom_components/lifesmart_iot/`) to avoid conflicting with an existing HACS integration (`iKaew/hass-lifesmart-addon`).
  - Migration steps: (1) upgrade to `v2027.01.2` and restart Home Assistant; (2) remove the old `lifesmart` entry and add **LifeSmart IoT** (`lifesmart_iot`) again; (3) update automation/script calls from `lifesmart.*` to `lifesmart_iot.*`.
- **40 sensitive actions now require Home Assistant administrator privileges** via `async_register_admin_service`, including door lock/keypad credential, security area, hub management, ZigBee, raw command, AI/favorite mutation, and IR remote mutation actions (`query_keypad_users`, `operate_keypad_user`, `get_door_lock_users`, `unlock_door`, `set_door_lock_temp_password`, `control_door_lock_v3`, `control_door_lock_swifte`, `zigbee_*`, `ep_cmd`, `ep_set_var`, `add_gateway`, `add_device`, `remove_device`, `add_smart_device`, `add_idev`, etc.).
- **Plaintext credential fields stripped from service responses**: `query_keypad_users`, `operate_keypad_user`, `get_door_lock_users`, `set_door_lock_temp_password`, `control_door_lock_v3`, `control_door_lock_swifte`, and `zigbee_door_lock_command` recursively remove plaintext keys/PINs/passwords/tokens before returning.
- **Removed support for `V_HG_L`, `V_HG_XX`, and `LSSSMINIV1`.** These models appear only in the specification appendix and have no official IO table. If you upgrade from `v2027.01.1` (or an earlier `v2027.01.2` build), their entities may remain as unavailable orphans; delete them manually in the entity registry.
- **`SL_P` / `SL_JEMA` `P1` configuration fields are now read-only.** Work mode, switch action, auto-off 1–3, and auto-off delay are diagnostic `sensor` entities instead of writable `select`, `switch`, and `number` entities, because the official specification leaves the command column empty. Update any automation that wrote to the old entities. The previous writable `select`, `switch`, and `number` entities may remain as unavailable orphans in the entity registry after upgrading from an earlier `v2027.01.2` build and can be deleted manually.
- **`OD_MFRESH_M8088` `RM` mode is now a read-only enum `sensor`** instead of a `select`, for the same reason. The previous `select` entity may remain as an unavailable orphan in the entity registry after upgrading from an earlier `v2027.01.2` build and can be deleted manually.

Security fixes:
- Cloud setup, reauthentication, reconfigure, and options forms now use `password_selector()` for `appkey`, `apptoken`, and `usertoken` with zero visible prefill. Leaving `appkey` or `apptoken` blank during reauth/reconfigure retains the stored value without displaying it.
- `appkey` is now redacted in debug logs.

Other changes:
- Fixed the README version badge to read `custom_components/lifesmart_iot/manifest.json`.
- Supported model counts: 162 documented device models (125 static plus 37 SUBLIME CoTP).

## v2027.01.1

First formal monthly CalVer release (`vYYYY.MM.N`; pre-release candidates use `vYYYY.MM.DD-rc.N`). Back up Home Assistant before upgrading from `v2026.05.4`. If you need Home Assistant older than `2026.8.0`, stay on `v2026.05.4`.

Breaking changes:
- Home Assistant `2026.8.0` or later and Python `3.14` or later are required.
- 61 of the 62 actions now require `config_entry_id`. The only exception is `press_switch`, which targets a switch entity.
- Failed actions raise an error instead of only writing a log line.
- Some entities are removed or replaced compared to `v2026.05.4` (for example, `SL_P_V2` is now one cover and `SL_SC_BB_V2` buttons are event entities).
- Entities no longer carry the `agt`, `me`, and `devtype` attributes.
- Color temperature is no longer reversed on `SL_LI_WW`, `SL_SW_WW`, and `SL_LI_IR`. Re-save affected automations and scenes.
- The two "include in Scenes" options are removed.

Release scope:
- Device Specification v2.33: 165 documented device models — 128 static models (119 across 10 category modules + 9 unsplit) plus 37 SUBLIME CoTP (`V_COTP`) official `modelKey` devices under `SL_COLW`, dynamic ZigBee recognition, and `V_SI` gateway status indicator (per DEFED Local Web PDF §2.5 p.15-16).
- Cloud OpenAPI v1.40 full update: Middle East (`MIDEAST`) region (API and WebSocket endpoints), cloud and local Web `EpSetAttrs` / `EpGetAttrs` (`attrMetas`), `EpCmd` optional `needDetailed=1` response, cloud-only `EpSetVar`, and cloud-only read-only `EpConfigAgt` (strictly 9 allowlisted query actions; responses redacted in logs).
- Three connection types (Cloud OpenAPI + WS, Local TCP `8888`, Local Web HTTP `8008` + TCP `8083` push) and 15 platforms.
- 62 actions (5 all three channels, 10 cloud-only, 16 cloud and Local Web, 31 Local Web-only).
- Automatic IR remote discovery and stateful A/C climate entities, plus dual-version `native_*` climate temperature API support (no HA `2027.11` deprecation warnings).
- Restored the original official LifeSmart brand assets (`icon.png`, `icon@2x.png`, `logo.png`, `logo@2x.png`) from `home-assistant/brands`.
- 7 Home Assistant UI languages (`en`, `zh-Hans`, `ja`, `ko`, `ru`, `ar`, `th`), matching 7-language documentation and animated diagrams.
- Renamed HACS display name in `hacs.json` to `LifeSmart IoT` for `hacs/default` compliance (kept `homeassistant: "2026.8.0"`, no `country` restriction, source-archive mode with no custom release asset).
- Hardened reconnect backoff, recovery full sync, per-entry `agt+me` isolation, and log/diagnostic redaction.
- Fixed legacy URL region parsing so `api.mideast.ilifesmart.com` is not misclassified (only `mideast.api.ilifesmart.com` maps to `mideast`).
- Updated `.github/workflows/release.yml` tag validation to accept `vYYYY.MM.N` and `vYYYY.MM.DD-rc.N`.

Validation notes:
- Gate 2 CI run `52811820770` (and Gate 3 release prep CI): `14,731 passed, 0 failed` on both Home Assistant `2026.8.0` and `2026.10.4` with Python `3.14`; Flake8 0 errors; HassFest passed with 0 `[WARNING] [BRAND_IMAGES]`; HACS validation passed `10/10`.
- Production hardware verification remains one hub and one `SL_LK_YL_V1` door lock; appendix-only codes without official IO tables (`SL_SC_CV`, `LSSSMINIV1`, `V_HG_L`, `V_HG_XX`) remain known unverified gaps.
- No custom release asset is uploaded; HACS installs from the GitHub source archive.

## v2026.12.25-rc.1 - Gen2 release candidate

This is a pre-release with breaking changes. Back up Home Assistant before you upgrade. If you need a stable version, stay on `v2026.05.4`.

Breaking changes:
- Home Assistant `2026.8.0` or later and Python `3.14` or later are required.
- 59 of the 60 actions now require `config_entry_id`. The only exception is `press_switch`, which targets a switch entity.
- Failed actions raise an error instead of only writing a log line.
- Some entities are removed or replaced. For example, `SL_P_V2` is now one cover, and `SL_SC_BB_V2` buttons are event entities. See the release notes for the list.
- Entities no longer carry the `agt`, `me` and `devtype` attributes.
- Color temperature is no longer reversed on `SL_LI_WW`, `SL_SW_WW` and `SL_LI_IR`. Set it again in automations and scenes.
- The two "include in Scenes" options are removed. They only wrote a log line.

Release scope:
- Rebuild device support from the official device specification v2.32: 127 static models, plus dynamic recognition of ZigBee models.
- Add `V_SI` (Gateway Status Indicator, per official DEFED Local Web PDF §2.5 p.15-16) with on-demand diagnostic entities for reported IOs.
- Add the Local Web API as a third connection type (HTTP `8008` with TCP `8083` push), next to cloud OpenAPI and local TCP `8888`.
- Add 8 platforms, for 15 in total: `alarm_control_panel`, `button`, `event`, `lock`, `number`, `scene`, `select` and `siren`.
- Provide 60 actions for devices, IR remotes, ZigBee, LifeSmart automations, security and door locks. The connection type decides which ones are available.
- Keep retrying after a dropped connection, do a full sync on recovery, and ask for a new sign-in when credentials are rejected.
- Keep hubs separate: updates are isolated per config entry, and devices are matched by both `agt` and `me`.
- Mask passwords and tokens in logs and diagnostics.
- Closes #127, #87, #85 and #84.
- Refs #142, #141, #137, #136, #124, #121, #119, #118, #117, #101, #100, #99, #91, #90, #86 and #81. These still need confirmation on real hardware or more work.
- No custom release asset is uploaded for this release; HACS should use the repository/source archive mode.

Validation notes:
- CI run `51983681766` on commit `88fc48d`: 14,612 passed and 0 failed on both Home Assistant 2026.8.0 and 2026.10.4 with Python 3.14.
- Verified on production hardware: one hub and one `SL_LK_YL_V1` door lock. All other models and connection types have not been verified on real hardware yet.

## v2026.05.4 - Local mode numeric enum fix

Release scope:
- Fix local mode get-config numeric enum packing so values such as `enum:91` are encoded as protocol numeric enum bytes instead of raw string payloads.
- Keep non-numeric enum values on the existing string-safe path.
- Refs #117 and #119.
- No custom release asset is uploaded for this release; HACS should use the repository/source archive mode.

Known CI note:
- PR #120 had a non-code `Issue Auto Comment` setup failure: `Repository access blocked`.

## v2026.05.3 - HACS release packaging repair

Release scope:
- Restore the historical HACS repository/source-archive release mode.
- Remove the unintended `zip_release` / `filename` configuration from `hacs.json`.
- Disable the legacy `release: published` uploader so releases do not attach `lifesmart.zip` or `RELEASE_NOTES.md` after publication.
- Keep the integration in the standard repository path `custom_components/lifesmart`.

No feature changes are included in this release.

## Unreleased - v2026.05.2 (main/current patch release candidate)

Release branch context:
- Prepared on `fix/main-doc-backed-issue-patch` after `664c07f7605547cb434a0abbee6b938653f2832a`.
- This is a main/current patch release candidate. Gen2 / `v25.08.1` architecture work is not part of this release line.
- `custom_components/lifesmart/manifest.json` now reports `v2026.05.2` for the main/current patch release candidate.
- `v2026.05.2` non-destructively supersedes failed `v2026.05.1`, which did not produce usable assets because the release workflow was blocked by HassFest.
- Local tag `v2026.05.0` points at `4fd1d1c`, before the later main feedback fixes in `664c07f`; publish these notes as the next patch (`v2026.05.2`).

### Highlights

- Cloud password login: use the authentication region returned by `/auth.login` during `/auth.do_auth`, and persist returned `usertoken`, `userid`, and region data when available.
- Local protocol decoding: normalize non-hashable parsed keys before building dictionaries, avoiding `TypeError: unhashable type: 'dict'` from unusual nested local packets.
- Device discovery aliases: recognize runtime-reported `SL_SC_BG_V1` and `SL_P_V1` as their documented base device families.
- RGBW / SPOT lighting: restore single-IO RGBW entity creation when devices do not expose a DYN endpoint, and improve SPOT brightness / color-temperature state handling where P1/P2 data exists.
- DOOYA curtains: correct movement direction interpretation and merge partial websocket updates without dropping existing cover state.
- Climate / thermostat state: improve `SL_NATURE` thermostat detection, temperature parsing fallback, fan mode fallback, hub-aware refresh, and partial websocket state merging.

### Issue handling notes

Do not auto-close every issue below purely from this changelog. The table distinguishes direct fix candidates from partial refs or items that still need reporter validation/hardware confirmation.

| Issue | Status for this release candidate | Suggested PR keyword | Notes |
| --- | --- | --- | --- |
| #92 | Direct fix candidate | `Fixes #92` | Local protocol dict/list decoding now normalizes non-hashable keys before building dictionaries. This matches the reported `TypeError: unhashable type: 'dict'`, but should still be validated against the reporter's smoke sensor/local packet if possible. |
| #95 | Direct fix candidate | `Fixes #95` | Cloud password login now carries the region returned by step 1 into step 2 and stores returned token/user/region data. Live credential-specific validation is required before claiming universal cloud-login coverage. |
| #93 | Direct fix candidate | `Fixes #93` | Adds runtime aliases for `SL_SC_BG_V1` and `SL_P_V1`, including generic controller non-positional cover mapping for `SL_P_V1`. |
| #98 | Direct/partial fix candidate | `Fixes #98` if validated; otherwise `Refs #98` | Restores single-IO RGBW entity creation and improves SPOT brightness/color-temperature handling. This addresses the RGBW/SPOT control path, but local device-list failure mentioned in the same issue belongs with #96/#99 and is not fully resolved here. |
| #91 | Direct/partial fix candidate | `Fixes #91` if validated; otherwise `Refs #91` | Climate temperature and fan-mode parsing were improved, including raw `val / 10` fallback and additional `SL_NATURE` thermostat mode handling. Needs reporter-device validation for the exact AC/Nature variant. |
| #90 | Partial reference | `Refs #90` | Broad smart-panel / downstream-device issue. This release improves climate/control state handling but does not prove every smart-panel-attached switch, VRF, floor-heating, or fresh-air case is fixed. |
| #94 | Direct fix candidate | `Fixes #94` | DOOYA direction bit handling and partial websocket merge were corrected for curtain position/state feedback. Hardware validation is still recommended. |
| #87 | Direct/partial fix candidate | `Fixes #87` if validated; otherwise `Refs #87` | Climate websocket partial-update merging and hub-aware refresh reduce stale frontend state after cloud commands. Reporter validation is recommended before closure. |
| #99 | Partial reference | `Refs #99` | Cloud token/login handling and local websocket/state merge paths improved. The broader local polling-delay and token-expiry report is not fully proven resolved. |
| #101 | Partial reference | `Refs #101` | Cloud password login and some model support overlap with this aggregate request. Door-lock support, dynamic sensor extra entities, and automatic cloud remote import remain outside this main/current patch scope. |
| #96 | Reference / not fixed | `Refs #96` | Local mode remains best-effort; this patch does not claim a full fix for local device-list retrieval failures on affected hub firmware. |

### Validation notes

- Focused code/test fixes were already present before this documentation commit.
- A full main/current regression was running separately in `tmp/2026-05-06-main-664c07f-full-regression.log` at documentation-preparation time; this docs commit did not start or interrupt that regression.
- This documentation-only release-preparation commit only ran lightweight markdown/content checks.
