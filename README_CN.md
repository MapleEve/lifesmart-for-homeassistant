<sub>🌐 <a href="README.md">English</a> · <b>简体中文</b> · <a href="docs/README.ja.md">日本語</a> · <a href="docs/README.ko.md">한국어</a> · <a href="docs/README.ru.md">Русский</a> · <a href="docs/README.ar.md">العربية</a> · <a href="docs/README.th.md">ไทย</a></sub>

<div align="center">

# LifeSmart 智能家居 Home Assistant 集成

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

<img src="./docs/assets/zh-CN/hero.gif" alt="LifeSmart 智能家居 Home Assistant 集成" width="100%" />

<br>

通过云端或局域网，把 LifeSmart 智能家居设备接入 Home Assistant。<br>
3 种连接方式、15 个平台、62 个服务、158 个设备型号（121 个静态 + 37 个 SUBLIME CoTP，另支持 ZigBee 动态识别）。<br>
14,688 个自动化测试在 Home Assistant 2026.8.0 与 2026.10.4 上全部通过。

<br>

[概述](#概述) · [功能特性](#功能特性) · [安装方法](#安装方法) · [初始化配置](#初始化配置) · [使用说明](#使用说明) · [支持的设备](#支持的设备) · [兼容性与测试](#兼容性与测试) · [开发与贡献](#开发与贡献)

</div>

---

## 概述

<img src="./docs/assets/zh-CN/overview.gif" alt="LifeSmart 集成概述" width="100%" />

LifeSmart for Home Assistant 把 LifeSmart 中枢及其设备接入 Home Assistant。设备会自动识别，状态变化由中枢或云端主动推送。支持开关、插座、灯光、窗帘、传感器、温控、门锁、安防设备和超级碗遥控器，也可以通过 Home Assistant 服务使用更多 LifeSmart 功能。可通过 HACS 安装和更新。

---

## 功能特性

<img src="./docs/assets/zh-CN/features.gif" alt="功能特性" width="100%" />

- **云端与本地**：3 种连接方式，见下表
- **15 个平台**：`alarm_control_panel`、`binary_sensor`、`button`、`climate`、`cover`、`event`、`light`、`lock`、`number`、`remote`、`scene`、`select`、`sensor`、`siren`、`switch`。不支持摄像头和热水器
- **62 个服务**：场景、红外与空调遥控、ZigBee、LifeSmart 自动化、安防和门锁
- **158 个设备型号**：121 个静态（10 个品类模块 119 个 + 官方分册 2 个）+ 37 个 SUBLIME CoTP（`V_COTP` `modelKey`），另支持 ZigBee 动态识别
- **断线自动恢复**：自动重连，恢复后立即全量同步
- **凭据遮盖**：日志和诊断文件中的密码与令牌会被遮盖
- **界面配置**：不需要写 YAML，界面提供 7 种语言：英文、简体中文、阿拉伯语、泰语、日语、韩语、俄语
- **服务器区域**：中国（`cn0`/`cn1`/`cn2`）、北美、欧洲、日本、亚太、中东（`MIDEAST`），或自动选择

### 连接方式

| 方式 | 如何连接 | 需要准备 |
|------|---------|---------|
| **云端** | LifeSmart OpenAPI，WebSocket 推送 | App Key、App Token、User ID，以及用户令牌或 APP 密码 |
| **本地** | 中枢的 TCP `8888` 端口 | 中枢 IP 地址和本地账号密码 |
| **本地 Web** | 中枢的 HTTP `8008` 端口，TCP `8083` 推送 | 2025 年及以后的网关版本并已开启 WebAPI，以及本地账号密码 |

本地 Web 还支持安防面板、云防键盘、RF4CE 卷帘门和门锁管理。

### 核心能力与更新

- **设备支持重写**：对齐官方设备规格 **v2.33**（158 个型号：121 个静态含 `SL_COLW` + 37 个动态 `V_COTP`）
- **云平台 API v1.40**：新增中东服务器区域（`MIDEAST`）、云端与本地 Web `EpSetAttrs` / `EpGetAttrs`（支持 `attrMetas`）、`EpCmd` 可选 `needDetailed` 返回、仅云端 `EpSetVar` 与仅云端只读 `EpConfigAgt`（9 个只读白名单动作）
- **新增本地 Web API**：第三种连接方式，并支持 `V_SI` 网关状态指示
- **超级碗红外遥控器自动发现与空调实体**，并完成气候实体 `native_*` 温度 API 双版本适配
- **新增 8 个平台**：`alarm_control_panel`、`button`、`event`、`lock`、`number`、`scene`、`select`、`siren`
- **7 语种界面与文档**：英文、简体中文、阿拉伯语（RTL 动图）、泰语、日语、韩语、俄语
- **错误更清楚、更新更稳定**：服务失败会报错，登录失败会显示服务器原因，断线自动恢复且多中枢互不干扰

详细更新日志请参见 [CHANGELOG.md](./CHANGELOG.md)。

---

## 安装方法

<img src="./docs/assets/zh-CN/installation.gif" alt="通过市场（HACS）安装" width="100%" />

### 通过市场（HACS）安装

1. 在 Home Assistant `2026.11+` 中打开**设置 → 市场**（`2026.8–2026.10` 打开 **HACS**），搜索 **LifeSmart IoT** 并进入仓库页面。
2. 点击**安装**（HACS 中为**下载**）安装 `v2027.01.3`。
3. 重启 Home Assistant。
4. 进入**设置 → 设备与服务 → 添加集成**，搜索 **LifeSmart IoT**。

[![通过市场打开](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=MapleEve&repository=lifesmart-for-homeassistant&category=integration)
[![添加集成](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=lifesmart_iot)

### 从 `lifesmart`（`v2027.01.1` 及更早版本）迁移

为避免与 HACS 目录中既有集成冲突，集成域名已从 `lifesmart` 变更为 `lifesmart_iot`（目录 `custom_components/lifesmart_iot`）：

1. 升级到 `v2027.01.3` 并重启 Home Assistant。
2. 删除旧的 `lifesmart` 集成条目，然后重新添加 **LifeSmart IoT**（`lifesmart_iot`）。
3. 将自动化与脚本中的动作前缀从 `lifesmart.*` 替换为 `lifesmart_iot.*`。

---

## 初始化配置

<img src="./docs/assets/zh-CN/initialization.gif" alt="初始化配置" width="100%" />

### 前提条件

- **云端**：在 [LifeSmart 开放平台](http://www.ilifesmart.com/open/login) 注册应用，获取 App Key 和 App Token；User ID 在 LifeSmart 手机 App 中查看。
- **本地**：需要中枢的 IP 地址、端口（默认 `8888`）、账号和密码（默认都是 `admin`）。
- **本地 Web**：需要 2025 年及以后的网关版本。该接口默认关闭，请先用官方 App 扫描「开启 WebAPI」二维码。还需要网关的 IP 地址、端口（默认 `8008`）和本地账号密码。

### 配置步骤

#### 云端

1. 选择**云端连接**。
2. 填写 App Key、App Token 和 User ID，选择服务器区域和认证方式。
3. 填写用户令牌或 APP 密码。集成会自动续期令牌。

#### 本地

1. 选择**本地连接**。
2. 填写中枢的 IP 地址、端口、账号和密码。

#### 本地 Web

1. 选择**本地 Web 连接**。
2. 选择搜索到的网关或直接填写 IP 地址，再填写端口、账号和密码。

以后要修改登录信息，在集成的 ⋮ 菜单中选择**重新配置**。要排除设备或添加遥控器，点击**配置**（⚙️）。

---

## 使用说明

<img src="./docs/assets/zh-CN/usage.gif" alt="Home Assistant 服务" width="100%" />

### Home Assistant 服务

新版 Home Assistant 界面把服务称为「动作」。

| 类别 | 数量 | 代表服务 |
|------|------|---------|
| 设备与场景 | 19 | `trigger_scene`、`batch_set`、`get_device_attrs`、`add_device`、`ep_cmd`、`ep_set_var`、`query_hub_config` |
| 红外遥控 | 14 | `send_ir_keys`、`send_ackeys`、`send_ir_codes`、`learn_ir_code` |
| ZigBee | 4 | `zigbee_set_command`、`zigbee_door_lock_command`、`zigbee_refresh_node_info` |
| LifeSmart 自动化与区域组 | 11 | `get_all_ais`、`create_ai`、`control_ai`、`get_all_favorites` |
| 安防与门锁 | 13 | `get_security_area`、`query_keypad_users`、`rf4ce_shutter_command`、`unlock_door` |
| 开关 | 1 | `press_switch` |

- **61 个服务必须填写 `config_entry_id`**，用来指定使用哪个 LifeSmart 连接。打开**开发者工具 → 动作**，选好服务和 LifeSmart 条目，再切换到 YAML 模式就能看到。
- **`press_switch` 是唯一的例外**，它直接选择开关实体。
- **可用服务取决于连接方式**：三种都能用的有 5 个（`trigger_scene`、`send_ir_keys`、`send_ackeys`、`send_ir_codes`、`press_switch`），仅云端 10 个，云端和本地 Web 共用 16 个（含 `set_device_attrs`），仅本地 Web 31 个。当前连接不支持时会报错。
- **服务失败会中断脚本**。允许失败的步骤请加 `continue_on_error: true`。
- **40 个敏感服务仅限管理员调用**：门锁与键盘凭据、安防防区、中枢管理及底层原始命令需管理员权限，且响应会自动剥离明文密钥与 PIN。

发送红外按键：

```yaml
action: lifesmart_iot.send_ir_keys
data:
  config_entry_id: "你的配置条目 ID" # 必填
  agt: "_xXXXXXXXXXXXXXXXXX"
  me: "sl_spot_xxxxxxxx"
  ai: "AI_IR_xxxx_xxxxxxxx"
  category: "tv"
  brand: "custom"
  keys: ["POWER"]
```

点动开关一秒：

```yaml
action: lifesmart_iot.press_switch
target:
  entity_id: switch.your_switch
data:
  duration: 1000 # 毫秒，可省略
```

遇到问题请先看[故障排查指南](./troubleshooting_cn.md)。

---

## 支持的设备

<img src="./docs/assets/zh-CN/devices.gif" alt="支持的设备" width="100%" />

全部 158 个设备型号（121 个静态 + 37 个 SUBLIME CoTP `V_COTP`）：

| 分类 | 数量 | 型号 |
|------|------|------|
| **开关与调光** | 36 | SL_SW_RC、SL_SW_RC1/2/3、SL_SF_RC、SL_SW_IF1/2/3、SL_SF_IF1/2/3、SL_SW_CP1/2/3、SL_SW_FE1/2、SL_SW_ND1/2/3、SL_MC_ND1/2/3、SL_SW_NS1/2/3、SL_SW_BS1/2/3、SL_SW_MJ1/2/3、SL_SW_DM1、SL_SW_WW、SL_SPWM、SL_S、SL_P_SW |
| **SUBLIME CoTP（`V_COTP`）** | 37 | `SL_COLW` 下 `V_COTP`：URA, SRA, URB, SRB, URC, SRC, URD, SRD, URE, SRE, URF, SRF, URG, SRG, UYA, SYA, UFA, UFB, UAU, UOA, ULA, UM1, US3, US6, UB4, US4, UD3, AA1, AA2, AM1, AB1, AB2, AB3, AB4, ABV, AC4, AC8, AL2, AL3, BC1, BY1, BY2, BY4, BE1, BE2 |
| **传感器** | 19 | SL_SC_G、SL_SC_BG、SL_SC_GS、SL_SC_MHW、SL_SC_BM、SL_SC_CM、SL_BP_MZ、SL_P_RM、SL_SC_THL、SL_SC_BE、SL_SC_CA、SL_SC_CQ、SL_SC_CH、SL_SC_CP、SL_SC_CN、SL_SC_WA、SL_P_A、ELIQ_EM、V_DLT645_P |
| **温控与空气** | 13 | SL_NATURE、SL_FCU、V_AIR_P、SL_UACCB、SL_CP_AIR、SL_CP_DN、SL_DN、SL_CP_VL、V_T8600_P、SL_TR_ACIPM、V_FRESH_P、V_SZJSXR_P、OD_MFRESH_M8088 |
| **门锁** | 11 | SL_LK_LS、SL_LK_GTM、SL_LK_AG、SL_LK_SG、SL_LK_YL、SL_LK_SWIFTE、SL_LK_TY、SL_LK_DJ、SL_P_BDLK、OD_JIUWANLI_LOCK1、V_DUNJIA_P |
| **插座** | 10 | SL_OL、SL_OL_3C、SL_OL_DE、SL_OL_UK、SL_OL_UL、SL_OL_W、SL_OE_3C、SL_OE_DE、SL_OE_W、OD_WE_OT1 |
| **灯光** | 8 | SL_LI_WW、SL_LI_RGBW、SL_CT_RGBW、SL_SC_RGB、OD_WE_QUAN、SL_LI_GD1、SL_LI_UG1、SL_LI_IR |
| **安防** | 7 | SL_DF_GG、SL_DF_MM、SL_DF_SR、SL_DF_BB、SL_DF_KP、V_SI、SL_ALM |
| **窗帘与车库门** | 6 | SL_SW_WIN、SL_CN_IF、SL_CN_FE、SL_DOOYA、SL_P_V2、SL_ETDOOR |
| **按键与场景面板** | 3 | SL_SC_BB、SL_SC_BB_V2、SL_SW_NS6 |
| **超级碗与红外** | 4 | MSL_IRCTL、OD_WE_IRCTL、SL_SPOT、SL_P_IR |
| **控制器** | 4 | SL_P、SL_JEMA、V_485_P、SL_COLW |

- 带版本后缀的型号如果没有单独列出，就按基础型号处理，例如 `SL_LK_YL_V1` 对应表中的 SL_LK_YL。
- ZigBee 型号按官方命名规则动态识别，不在表中列出。
- SUBLIME CoTP 组件设备（`SL_COLW` 下的 `V_COTP`，共 37 个官方 `modelKey`）按上报的 `L`/`O`/`WW` IO 口与 `modelKey` 动态识别。
- 门锁显示为传感器和二元传感器，没有门锁实体。远程开锁是本地 Web 连接下的服务。

**官方规格资料来源。** 本集成全部设备映射均来自 LifeSmart 官方规格文档：《智慧设备规格属性说明》v2.33（2025-09-15）、《云平台服务接口》v1.40（2025-12-12）、《本地 Web 服务接口》v2.1 及其官方分册（DEFED、DEFED Keypad、门锁、超级碗）以及《ZigBee API》（云端 v2.4 / 本地 v1.0）。IO 名称、数值编码与命令类型均遵循上述文档，并在 [`core/config/specs`](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart_iot/core/config/specs) 中标注章节与页码。

- **命令栏为空的项按只读暴露。** 若官方文档将某 IO 标为可写但未定义下发命令，本集成仅作只读暴露且不下发命令。当前涵盖 `SL_P`/`SL_JEMA` `P1`、`OD_MFRESH_M8088` `RM`、`SL_CP_AIR` `P4`、`SL_CP_DN` `P2` 与 `SL_TR_ACIPM` `P3`。（`SL_P` `P2–P4` 依据 v2.33 p.62–63 说明及既有继电器使用情况保留可写。）
- **仅见附录名称的门锁。** `SL_LK_SWIFTE`、`OD_JIUWANLI_LOCK1`、`SL_P_BDLK` 与 `V_DUNJIA_P` 仅在附录列出名称，其映射的实体按通用智能门锁表（§2.8.1）读取且为只读；独立的仅管理员本地 Web 服务（如 `SL_LK_SWIFTE` 的 `control_door_lock_swifte` 与 `unlock_door`）仍可用。
- **有规格依据不等于实机已验证。** 上表表示映射遵循官方文档并经自动化测试覆盖；实机目前仅验证过 1 台中枢和 1 把 `SL_LK_YL_V1` 门锁（见[实机验证](#实机验证)）。

完整定义请参见[设备规格配置](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart_iot/core/config/specs)。

---

## 兼容性与测试

<img src="./docs/assets/zh-CN/compatibility.gif" alt="兼容性与测试" width="100%" />

### Home Assistant 版本支持

| Home Assistant | Python | 测试结果 |
|----------------|--------|---------|
| **2026.8.0**（最低版本） | 3.14 | ✅ `14,688 passed / 0 failed` |
| **2026.10.4**（测试时的最新版本） | 3.14 | ✅ `14,688 passed / 0 failed` |

经 `v2027.01.3` CI 在两条 Home Assistant 版本线上验证通过。

### 实机验证

目前只有 1 台中枢和 1 把 `SL_LK_YL_V1` 门锁在生产环境的 Home Assistant 上验证过。其余型号和连接方式只有自动化测试，需要大家反馈。

无论能否正常使用，都欢迎[提交 issue](https://github.com/MapleEve/lifesmart-for-homeassistant/issues)，并附上 Home Assistant 版本、连接方式、设备型号、诊断文件和 debug 日志。公开前请删掉日志里的 App Key 和 User ID；两种文件都会保留网关 ID 和设备 ID。

### 代码质量标准

- **Black**：行长 88 字符
- **Flake8**：集成代码零告警
- **CI**：每个 Pull Request 都会在最低和最新的 Home Assistant 版本上测试

---

## 开发与贡献

<img src="./docs/assets/zh-CN/contributing.gif" alt="开发与贡献" width="100%" />

### 开发环境搭建

需要 Python 3.14。

```bash
git clone https://github.com/MapleEve/lifesmart-for-homeassistant.git
cd lifesmart-for-homeassistant

python3.14 -m venv .venv
source .venv/bin/activate
pip install "pytest-homeassistant-custom-component==0.13.354" "habluetooth<10"
pip install flake8 black
```

### 测试

```bash
PYTHONPATH=. pytest -v custom_components/lifesmart_iot/tests/  # 运行测试
flake8 custom_components/lifesmart_iot                         # 代码检查
black custom_components/lifesmart_iot/                         # 格式化代码
```

### 贡献指南

- 遵循 Black 格式化规范（行长 88 字符）
- 为新功能添加测试
- 为面向用户的变更更新文档
- 使用规范化提交信息
- 在 Pull Request 中引用相关 Issue

详见 [PR 模板](.github/PULL_REQUEST_TEMPLATE.md)。

---

## 许可证

[![FOSSA Status](https://app.fossa.com/api/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant.svg?type=large)](https://app.fossa.com/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant?ref=badge_large)
