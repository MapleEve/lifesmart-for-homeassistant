<sub>🌐 <b>English</b> · <a href="docs/README.zh-CN.md">简体中文</a> · <a href="docs/README.ja.md">日本語</a> · <a href="docs/README.ko.md">한국어</a> · <a href="docs/README.ru.md">Русский</a> · <a href="docs/README.ar.md">العربية</a> · <a href="docs/README.th.md">ไทย</a></sub>

<div align="center">

# LifeSmart IoT Integration for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg)](https://github.com/hacs/integration)
![GitHub License](https://img.shields.io/github/license/MapleEve/lifesmart-for-homeassistant)
[![version](https://img.shields.io/github/manifest-json/v/MapleEve/lifesmart-for-homeassistant?filename=custom_components%2Flifesmart_iot%2Fmanifest.json)](https://github.com/MapleEve/lifesmart-for-homeassistant/releases/latest)
[![stars](https://img.shields.io/github/stars/MapleEve/lifesmart-for-homeassistant)](https://github.com/MapleEve/lifesmart-for-homeassistant/stargazers)
[![issues](https://img.shields.io/github/issues/MapleEve/lifesmart-for-homeassistant)](https://github.com/MapleEve/lifesmart-for-homeassistant/issues)
![haasfestworkflow](https://github.com/MapleEve/lifesmart-for-homeassistant/actions/workflows/haas-vali.yml/badge.svg)
![hacsworkflow](https://github.com/MapleEve/lifesmart-for-homeassistant/actions/workflows/hacs-vali.yml/badge.svg)
[![FOSSA Status](https://app.fossa.com/api/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant.svg?type=shield)](https://app.fossa.com/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant?ref=badge_shield)

<br>
<br>

<img src="./docs/assets/en/hero.gif" alt="LifeSmart IoT Integration for Home Assistant" width="100%" />

<br>

Connect LifeSmart smart home devices to Home Assistant over the cloud or your local network.<br>
3 connection types, 15 platforms, 62 actions and 158 device models (121 static + 37 SUBLIME CoTP, plus dynamic ZigBee).<br>
14,705 automated tests pass on Home Assistant 2026.8.0 and 2026.10.4.

<br>

[Overview](#overview) · [Features](#features) · [Installation](#installation) · [Initialization](#initialization) · [Usage](#usage) · [Supported Devices](#supported-devices) · [Compatibility](#compatibility--testing) · [Contributing](#development--contributing)

</div>

---

## Overview

<img src="./docs/assets/en/overview.gif" alt="LifeSmart Integration Overview" width="100%" />

LifeSmart for Home Assistant connects LifeSmart hubs and their devices to Home Assistant. Devices are found automatically, and state changes are pushed from the hub or the cloud. It covers switches, outlets, lights, curtains, sensors, climate, door locks, security devices and SPOT remotes, and Home Assistant actions give you access to more LifeSmart functions. You can install and update it with HACS.

---

## Features

<img src="./docs/assets/en/features.gif" alt="Features" width="100%" />

- **Cloud and local**: 3 connection types, listed below
- **15 platforms**: `alarm_control_panel`, `binary_sensor`, `button`, `climate`, `cover`, `event`, `light`, `lock`, `number`, `remote`, `scene`, `select`, `sensor`, `siren`, `switch`. Cameras and water heaters are not supported
- **62 actions**: scenes, IR and A/C remotes, ZigBee, LifeSmart automations, security and door locks
- **158 device models**: 121 static (119 in 10 spec modules + 2 unsplit add-on models) plus 37 SUBLIME CoTP (`V_COTP` `modelKey`s) and dynamic ZigBee
- **Automatic recovery**: reconnects by itself, then does a full sync
- **Masked credentials**: passwords and tokens are hidden in logs and diagnostics
- **Set up in the UI**: no YAML needed. The interface is available in 7 languages: English, Simplified Chinese, Arabic, Thai, Japanese, Korean, and Russian
- **Server regions**: China (`cn0`/`cn1`/`cn2`), North America, Europe, Japan, Asia Pacific, Middle East (`MIDEAST`), or automatic

### Connection Types

| Type | How it connects | What you need |
|------|-----------------|---------------|
| **Cloud** | LifeSmart OpenAPI, with WebSocket push | App Key, App Token, User ID, and a user token or your app password |
| **Local** | TCP `8888` on the hub | Hub IP address and local login |
| **Local Web** | HTTP `8008` on the hub, with push over TCP `8083` | A gateway version from 2025 or later with WebAPI turned on, and its local login |

Local Web also adds security panels, keypads, RF4CE roller doors and door lock management.

### Highlights

- **Rebuilt device support**, aligned with official device specification **v2.33** (158 models: 121 static incl. `SL_COLW` + 37 dynamic `V_COTP`)
- **Cloud OpenAPI v1.40**: added Middle East (`MIDEAST`) region, `EpSetAttrs` / `EpGetAttrs` (`attrMetas`), `EpCmd` (`needDetailed`), cloud-only `EpSetVar`, and cloud-only read-only `EpConfigAgt` (9 allowlisted query actions)
- **Local Web API** as a third connection type, plus `V_SI` gateway status indicator support
- **SPOT IR auto-discovery & climate entities**, plus dual-version HA `native_*` climate temperature API support
- **8 new platforms**: `alarm_control_panel`, `button`, `event`, `lock`, `number`, `scene`, `select`, `siren`
- **7 UI & documentation languages**: English, Simplified Chinese, Arabic (RTL animations), Thai, Japanese, Korean, and Russian
- **Clear errors & steadier updates**: failed actions raise errors, failed sign-ins show server reasons, connections recover automatically, and hubs stay isolated

For details, see [CHANGELOG.md](./CHANGELOG.md).

---

## Installation

<img src="./docs/assets/en/installation.gif" alt="Installation via Marketplace (HACS)" width="100%" />

### Install via Marketplace (HACS)

1. Open **Settings → Marketplace** in Home Assistant `2026.11+` (or open **HACS** on Home Assistant `2026.8–2026.10`), search for **LifeSmart IoT**, and open the repository.
2. Click **Install** (or **Download** in HACS) to install `v2027.01.3`.
3. Restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration** and search for **LifeSmart IoT**.

[![Open in Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=MapleEve&repository=lifesmart-for-homeassistant&category=integration)
[![Add Integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=lifesmart_iot)

### Migrating from `lifesmart` (`v2027.01.1` and earlier)

The integration domain changed from `lifesmart` to `lifesmart_iot` (`custom_components/lifesmart_iot`) to avoid colliding with an existing HACS integration:

1. Upgrade to `v2027.01.3` and restart Home Assistant.
2. Remove the old `lifesmart` integration entry, then add **LifeSmart IoT** (`lifesmart_iot`) again.
3. Update automation/script action calls from `lifesmart.*` to `lifesmart_iot.*`.

---

## Initialization

<img src="./docs/assets/en/initialization.gif" alt="Initialization and Setup" width="100%" />

### Prerequisites

- **Cloud**: Register an app on the [LifeSmart Open Platform](http://www.ilifesmart.com/open/login) to get your App Key and App Token. Find your User ID in the LifeSmart mobile app.
- **Local**: You need the hub's IP address, port (default `8888`), username and password (both `admin` by default).
- **Local Web**: You need a gateway version from 2025 or later. The API is off by default, so first scan the "enable WebAPI" QR code with the official app. You also need the gateway's IP address, port (default `8008`) and local login.

### Setup Steps

#### Cloud

1. Select **Cloud connection**.
2. Enter your App Key, App Token and User ID, then select your server region and authentication method.
3. Enter your user token or app account password. The integration renews the token automatically.

#### Local

1. Select **Local connection**.
2. Enter the hub's IP address, port, username and password.

#### Local Web

1. Select **Local Web connection**.
2. Pick a gateway found on your network or enter its IP address, then enter the port, username and password.

To change your login later, choose **Reconfigure** in the integration's ⋮ menu. To exclude devices or add remotes, click **Configure** (⚙️).

---

## Usage

<img src="./docs/assets/en/usage.gif" alt="Home Assistant Services" width="100%" />

### Home Assistant Actions

Actions were called services in older Home Assistant versions.

| Group | Count | Examples |
|-------|-------|----------|
| Devices and scenes | 19 | `trigger_scene`, `batch_set`, `get_device_attrs`, `add_device`, `ep_cmd`, `ep_set_var`, `query_hub_config` |
| IR remotes | 14 | `send_ir_keys`, `send_ackeys`, `send_ir_codes`, `learn_ir_code` |
| ZigBee | 4 | `zigbee_set_command`, `zigbee_door_lock_command`, `zigbee_refresh_node_info` |
| LifeSmart automations and favorites | 11 | `get_all_ais`, `create_ai`, `control_ai`, `get_all_favorites` |
| Security and door locks | 13 | `get_security_area`, `query_keypad_users`, `rf4ce_shutter_command`, `unlock_door` |
| Switches | 1 | `press_switch` |

- **61 actions require `config_entry_id`.** It selects which LifeSmart connection to use. To find it, open **Developer tools → Actions**, pick an action and your LifeSmart entry, then switch to YAML mode.
- **`press_switch` is the only exception.** It targets a switch entity instead.
- **Available actions depend on the connection type.** 5 work on all three (`trigger_scene`, `send_ir_keys`, `send_ackeys`, `send_ir_codes`, `press_switch`), 10 on cloud only, 16 on cloud and Local Web (including `set_device_attrs`), and 31 on Local Web only. An action your connection does not support returns an error.
- **A failed action stops the script.** Add `continue_on_error: true` to steps that may fail.
- **40 sensitive actions require administrator access.** Door lock/keypad, security area, hub management, and raw command actions are admin-only, and responses strip plaintext keys and PINs.

Send an IR key:

```yaml
action: lifesmart_iot.send_ir_keys
data:
  config_entry_id: "YOUR_CONFIG_ENTRY_ID" # required
  agt: "_xXXXXXXXXXXXXXXXXX"
  me: "sl_spot_xxxxxxxx"
  ai: "AI_IR_xxxx_xxxxxxxx"
  category: "tv"
  brand: "custom"
  keys: ["POWER"]
```

Press a switch for one second:

```yaml
action: lifesmart_iot.press_switch
target:
  entity_id: switch.your_switch
data:
  duration: 1000 # milliseconds, optional
```

Something not working? See the [troubleshooting guide](./troubleshooting.md).

---

## Supported Devices

<img src="./docs/assets/en/devices.gif" alt="Supported Devices" width="100%" />

All 158 documented device models (121 static + 37 SUBLIME CoTP `V_COTP`):

| Category | Count | Models |
|------|------|------|
| **Switches and dimmers** | 36 | SL_SW_RC, SL_SW_RC1/2/3, SL_SF_RC, SL_SW_IF1/2/3, SL_SF_IF1/2/3, SL_SW_CP1/2/3, SL_SW_FE1/2, SL_SW_ND1/2/3, SL_MC_ND1/2/3, SL_SW_NS1/2/3, SL_SW_BS1/2/3, SL_SW_MJ1/2/3, SL_SW_DM1, SL_SW_WW, SL_SPWM, SL_S, SL_P_SW |
| **SUBLIME CoTP (`V_COTP`)** | 37 | `V_COTP` under `SL_COLW`: URA, SRA, URB, SRB, URC, SRC, URD, SRD, URE, SRE, URF, SRF, URG, SRG, UYA, SYA, UFA, UFB, UAU, UOA, ULA, UM1, US3, US6, UB4, US4, UD3, AA1, AA2, AM1, AB1, AB2, AB3, AB4, ABV, AC4, AC8, AL2, AL3, BC1, BY1, BY2, BY4, BE1, BE2 |
| **Sensors** | 19 | SL_SC_G, SL_SC_BG, SL_SC_GS, SL_SC_MHW, SL_SC_BM, SL_SC_CM, SL_BP_MZ, SL_P_RM, SL_SC_THL, SL_SC_BE, SL_SC_CA, SL_SC_CQ, SL_SC_CH, SL_SC_CP, SL_SC_CN, SL_SC_WA, SL_P_A, ELIQ_EM, V_DLT645_P |
| **Climate and air** | 13 | SL_NATURE, SL_FCU, V_AIR_P, SL_UACCB, SL_CP_AIR, SL_CP_DN, SL_DN, SL_CP_VL, V_T8600_P, SL_TR_ACIPM, V_FRESH_P, V_SZJSXR_P, OD_MFRESH_M8088 |
| **Door locks** | 11 | SL_LK_LS, SL_LK_GTM, SL_LK_AG, SL_LK_SG, SL_LK_YL, SL_LK_SWIFTE, SL_LK_TY, SL_LK_DJ, SL_P_BDLK, OD_JIUWANLI_LOCK1, V_DUNJIA_P |
| **Outlets** | 10 | SL_OL, SL_OL_3C, SL_OL_DE, SL_OL_UK, SL_OL_UL, SL_OL_W, SL_OE_3C, SL_OE_DE, SL_OE_W, OD_WE_OT1 |
| **Lights** | 8 | SL_LI_WW, SL_LI_RGBW, SL_CT_RGBW, SL_SC_RGB, OD_WE_QUAN, SL_LI_GD1, SL_LI_UG1, SL_LI_IR |
| **Security** | 7 | SL_DF_GG, SL_DF_MM, SL_DF_SR, SL_DF_BB, SL_DF_KP, V_SI, SL_ALM |
| **Curtains and garage doors** | 6 | SL_SW_WIN, SL_CN_IF, SL_CN_FE, SL_DOOYA, SL_P_V2, SL_ETDOOR |
| **Buttons and scene panels** | 3 | SL_SC_BB, SL_SC_BB_V2, SL_SW_NS6 |
| **SPOT and IR** | 4 | MSL_IRCTL, OD_WE_IRCTL, SL_SPOT, SL_P_IR |
| **Controllers** | 4 | SL_P, SL_JEMA, V_485_P, SL_COLW |

- Codes with a version suffix use the base model unless they are listed separately. For example, `SL_LK_YL_V1` is listed as SL_LK_YL.
- ZigBee models are recognized dynamically by the official naming rules, so they are not listed here.
- SUBLIME CoTP components (`V_COTP`, 37 official `modelKey` entries under `SL_COLW`) are recognized dynamically from their reported `L`/`O`/`WW` IO ports and `modelKey` attribute.
- Door locks appear as sensors and binary sensors, not as lock entities. Remote unlocking is an action on Local Web connections.

**Official Specification Provenance.** Every device mapping in this integration comes from LifeSmart's official specification documents: *Smart Device Specification* v2.33 (2025-09-15), *Cloud Platform OpenAPI* v1.40 (2025-12-12), *Local Web API* v2.1 and its official add-ons (DEFED, DEFED Keypad, Door Lock, SPOT/IR), and *ZigBee API* (cloud v2.4 / local v1.0). IO names, value encodings and command types follow those documents and cite their section and page inside [`core/config/specs`](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart_iot/core/config/specs).

- **Read-only where commands are omitted.** If an official document marks an IO as writable without specifying the command to send, the integration exposes it read-only and sends nothing. This applies to `SL_P`/`SL_JEMA` `P1`, `OD_MFRESH_M8088` `RM`, `SL_CP_AIR` `P4`, `SL_CP_DN` `P2`, and `SL_TR_ACIPM` `P3`. (`SL_P` `P2–P4` remain writable per the v2.33 p.62–63 Note and existing relay usage.)
- **Appendix-only door locks.** `SL_LK_SWIFTE`, `OD_JIUWANLI_LOCK1`, `SL_P_BDLK`, and `V_DUNJIA_P` appear only by name in the appendix; their mapped entities reuse the generic smart-door-lock table (§2.8.1) and are read-only, while separate admin-only Local Web actions (such as `control_door_lock_swifte` for `SL_LK_SWIFTE` and `unlock_door`) remain available.
- **Spec-backed ≠ hardware-tested.** Being listed here means the mapping follows LifeSmart's official documents and is covered by automated tests; on real hardware, only one hub and one `SL_LK_YL_V1` door lock have been verified so far (see [Tested on Real Hardware](#tested-on-real-hardware)).

For the full definitions, see the [device specifications](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart_iot/core/config/specs).

---

## Compatibility & Testing

<img src="./docs/assets/en/compatibility.gif" alt="Compatibility and Testing" width="100%" />

### Home Assistant Version Support

| Home Assistant | Python | Test result |
|----------------|--------|-------------|
| **2026.8.0** (minimum) | 3.14 | ✅ `14,705 passed / 0 failed` |
| **2026.10.4** (latest when tested) | 3.14 | ✅ `14,705 passed / 0 failed` |

Verified on `v2027.01.3` CI across both Home Assistant lines.

### Tested on Real Hardware

One hub and one `SL_LK_YL_V1` door lock have been verified on a production Home Assistant. Everything else is covered by automated tests only, so your feedback matters.

Please [open an issue](https://github.com/MapleEve/lifesmart-for-homeassistant/issues) to tell us what works and what doesn't. Include your Home Assistant version, connection type, device model, diagnostics file and debug log. Before you share files, remove your App Key and User ID from the log. Both files also keep hub and device IDs.

### Code Quality Standards

- **Black**: 88-character line length
- **Flake8**: no issues in the integration code
- **CI**: every pull request is tested on the minimum and the latest Home Assistant version

---

## Development & Contributing

<img src="./docs/assets/en/contributing.gif" alt="Development and Contributing" width="100%" />

### Development Setup

Python 3.14 is required.

```bash
git clone https://github.com/MapleEve/lifesmart-for-homeassistant.git
cd lifesmart-for-homeassistant

python3.14 -m venv .venv
source .venv/bin/activate
pip install "pytest-homeassistant-custom-component==0.13.354" "habluetooth<10"
pip install flake8 black
```

### Testing

```bash
PYTHONPATH=. pytest -v custom_components/lifesmart_iot/tests/  # run tests
flake8 custom_components/lifesmart_iot                         # lint code
black custom_components/lifesmart_iot/                         # format code
```

### Contributing Guidelines

- Follow Black formatting with 88 character line length
- Add tests for new features
- Update documentation for user-facing changes
- Use conventional commit messages
- Reference relevant issues in pull requests

See our [PR template](.github/PULL_REQUEST_TEMPLATE.md) for details.

---

## License

[![FOSSA Status](https://app.fossa.com/api/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant.svg?type=large)](https://app.fossa.com/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant?ref=badge_large)
