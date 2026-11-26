# LifeSmart for Home Assistant 集成

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg)](https://github.com/hacs/integration)
![GitHub License](https://img.shields.io/github/license/MapleEve/lifesmart-for-homeassistant)
[![version](https://img.shields.io/github/manifest-json/v/MapleEve/lifesmart-for-homeassistant?filename=custom_components%2Flifesmart%2Fmanifest.json)](https://github.com/MapleEve/lifesmart-for-homeassistant/releases/latest)
[![stars](https://img.shields.io/github/stars/MapleEve/lifesmart-for-homeassistant)](https://github.com/MapleEve/lifesmart-for-homeassistant/stargazers)
[![issues](https://img.shields.io/github/issues/MapleEve/lifesmart-for-homeassistant)](https://github.com/MapleEve/lifesmart-for-homeassistant/issues)
![haasfestworkflow](https://github.com/MapleEve/lifesmart-for-homeassistant/actions/workflows/haas-vali.yml/badge.svg)
![hacsworkflow](https://github.com/MapleEve/lifesmart-for-homeassistant/actions/workflows/hacs-vali.yml/badge.svg)

> 这是中文版文档。如需英文版，请参见 [README.md](./README.md)。

---

## 概述

LifeSmart for Home Assistant 是一款强大的智能家居集成插件，可将 LifeSmart 设备无缝接入 Home
Assistant。支持云端与本地两种模式，自动发现设备，并通过 Home Assistant 服务实现高级自动化。插件支持丰富的 LifeSmart
设备类型，包括开关、传感器、门锁、控制器、SPOT 超级碗、摄像头等。支持 HACS 一键安装与升级。

---

## 主要特性

- **双连接模式**：云端与本地模式（可选 LifeSmart API 或本地中枢）
- **全面设备支持**：开关、传感器、门锁、控制器、插座、窗帘电机、灯光、SPOT、摄像头
- **高级服务功能**：红外遥控（包括空调）、场景触发、开关点动
- **多区域支持**：中国、北美、欧洲、日本、亚太、全球自动
- **双语界面**：中英文 UI 支持
- **强力测试**：两个测试环境均为 1003 项通过 / 1 项跳过，确保可靠性
- **版本要求**：Home Assistant 2026.2.0+ / Python 3.13+

### 近期重大改进 (2025年8月)

- **🏗️ 代码架构**：重大重构 -
  统一客户端接口，分离本地/OAPI客户端 ([#66](https://github.com/MapleEve/lifesmart-HACS-for-hass/pull/66))
- **🐛 Bug修复**：修复 OAPI 场景激活和删除功能 ([#73](https://github.com/MapleEve/lifesmart-HACS-for-hass/pull/73))
- **🐛 本地模式修复**：修复本地模式下设备状态更新问题 ([#65](https://github.com/MapleEve/lifesmart-HACS-for-hass/pull/65))
- **⚡ 性能优化**：用集合替换列表以提高查找速度 ([#55](https://github.com/MapleEve/lifesmart-HACS-for-hass/pull/55))
- **🛠️ 开发体验**：添加全面的 PR 模板和自动 PR 摘要
- **📊 代码质量**：集成 Black 代码格式化和 Flake8 代码检查，行长度88
- **🏷️ 许可证合规**：添加 FOSSA 许可证扫描和徽章 ([#60](https://github.com/MapleEve/lifesmart-HACS-for-hass/pull/60))

---

## 安装方法

### HACS 安装

1. 在 Home Assistant 中进入 HACS > 集成 > 搜索“LifeSmart for Home Assistant”。
2. 点击“安装”。
3. 安装完成后，点击“添加集成”，搜索“LifeSmart”。

[![通过HACS添加集成](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=MapleEve&repository=lifesmart-for-homeassistant&category=integration)
[![添加集成](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=lifesmart)

---

## 🆘 故障排查

如果您在使用集成时遇到任何问题，请查看我们的综合故障排查指南：

📖 **[故障排查指南](./troubleshooting_cn.md)** - 常见问题解决方案

指南涵盖：
- 连接问题（云端和本地模式）
- 设备问题（不可用、状态不更新）
- 性能优化
- 如何生成诊断数据以便问题报告

---

## 初始化配置

### 前置条件

云端模式：需在 [LifeSmart 开放平台](http://www.ilifesmart.com/open/login) 注册新应用，获取 App Key 和 App Token，并在手机
App 设置中获取 User ID。  
本地模式：需获取中枢网关的本地 IP、端口（默认 8888）、用户名（默认 admin）、密码（默认 admin）。

### 配置步骤

#### 云端模式

1. 选择“云端”作为连接方式。
2. 输入 App Key、App Token、User ID，选择区域，并选择认证方式（令牌或密码）。
3. 若选择密码认证，需输入 LifeSmart App 密码，Home Assistant 会自动刷新令牌。

#### 本地模式

1. 选择“本地”作为连接方式。
2. 输入网关 IP、端口（默认 8888）、用户名（默认 admin）、密码（默认 admin）。

---

## 使用说明

### Home Assistant 服务

发送红外按键（如电视、空调）、发送空调按键（支持电源、模式、温度、风速、摆风）、触发场景（指定中枢和场景 ID）、点动开关（指定持续时间）。

服务调用示例（YAML）：

```yaml
service: lifesmart.send_ir_keys
data:
  agt: "_xXXXXXXXXXXXXXXXXX"
  me: "sl_spot_xxxxxxxx"
  ai: "AI_IR_xxxx_xxxxxxxx"
  category: "tv"
  brand: "custom"
  keys: [ "power" ]
```

---

## 支持设备

插件支持丰富的 LifeSmart 设备类型，包括但不限于：

开关类：SL_MC_ND1、SL_MC_ND2、SL_MC_ND3、SL_NATURE、SL_P_SW、SL_S、SL_SF_IF1、SL_SF_IF2、SL_SF_IF3、SL_SF_RC、SL_SPWM、SL_SW_CP1、SL_SW_CP2、SL_SW_CP3、SL_SW_DM1、SL_SW_FE1、SL_SW_FE2、SL_SW_IF1、SL_SW_IF2、SL_SW_IF3、SL_SW_MJ1、SL_SW_MJ2、SL_SW_MJ3、SL_SW_ND1、SL_SW_ND2、SL_SW_ND3、SL_SW_RC、SL_SW_RC1、SL_SW_RC2、SL_SW_RC3、SL_SW_NS1、SL_SW_NS2、SL_SW_NS3、V_IND_S

门锁类：SL_LK_LS、SL_LK_GTM、SL_LK_AG、SL_LK_SG、SL_LK_YL、SL_P_BDLK、OD_JIUWANLI_LOCK1

控制器类：SL_P、SL_JEMA

插座类：SL_OE_DE、SL_OE_3C、SL_OL_W、OD_WE_OT1、SL_OL、SL_OL_3C、SL_OL_DE、SL_OL_UK、SL_OL_UL

窗帘电机类：SL_SW_WIN、SL_CN_IF、SL_CN_FE、SL_DOOYA、SL_P_V2

灯光类：SL_LI_RGBW、SL_CT_RGBW、SL_SC_RGB、OD_WE_QUAN、SL_LI_WW、SL_LI_GD1、SL_LI_UG1、MSL_IRCTL、OD_WE_IRCTL、SL_SPOT、SL_P_IR

传感器类：SL_SC_G、SL_SC_BG、SL_SC_MHW、SL_SC_CM、SL_SC_BM、SL_P_RM、SL_SC_THL、SL_SC_BE、SL_SC_CQ、SL_SC_CA、SL_SC_B1、SL_SC_WA、SL_SC_CH、SL_SC_CP、ELIQ_EM、SL_P_A、SL_DF_GG、SL_DF_MM、SL_DF_SR、SL_DF_BB、SL_SC_CN

SPOT 超级碗：MSL_IRCTL、OD_WE_IRCTL、SL_SPOT、SL_P_IR、SL_P_IR_V2

摄像头类：LSCAM:LSICAMGOS1、LSCAM:LSICAMEZ2

完整设备列表请参考 [代码库 const.py 文件](https://github.com/MapleEve/lifesmart-for-homeassistant/blob/main/custom_components/lifesmart/const.py)。

---

## 兼容性与测试

### Home Assistant 版本支持

最低支持版本：Home Assistant 2026.2.0、Python 3.13。本集成使用 conda 环境在以下 Home Assistant 版本上测试：

| 环境                             | Python  | Home Assistant          | pytest | pytest-ha-custom        | aiohttp | 测试状态            |
|--------------------------------|---------|-------------------------|--------|-------------------------|---------|-----------------|
| **ci-test-ha2026.2.3-py3.13**  | 3.13.18 | **2026.2.3**            | 9.0.0  | 0.13.316                | 3.13.3  | 1003 通过，1 跳过 |
| **ci-test-ha-latest-py3.14**   | 3.14.10 | **latest** (2026.10.4)  | 9.0.3  | 不锁版本 (0.13.375)       | 3.14.5  | 1003 通过，1 跳过 |

latest 线不锁定 `pytest-homeassistant-custom-component` 版本，以安装时的最新版本为准。表中 latest 线的版本是本次门禁（2026-11-26）实测，之后重新安装时会不同。

### 测试基础设施

- **Conda环境**: 为 HA 2026.2.3（Python 3.13）和 HA latest（Python 3.14）预配置的conda环境
- **自动化测试**: 本地CI脚本 (`.testing/test_ci_locally.sh`) 提供交互式界面
- **全面覆盖**: 每个环境 1003 项测试通过 / 1 项跳过
- **CI/CD流水线**: 在 HA 2026.2.3（Python 3.13）和 HA latest（Python 3.14）上的自动化测试

### 代码质量标准

- **Black 代码格式化**：一致的代码风格，行长度88字符
- **Flake8 代码检查**：全面的代码质量检查
- **全面测试**：每个环境 1003 项测试通过 / 1 项跳过
- **CI/CD 流水线**：在 HA 2026.2.3（Python 3.13）和 HA latest（Python 3.14）上的自动化测试

---

## 开发与贡献

### 开发环境设置

```bash
# 克隆仓库
git clone https://github.com/MapleEve/lifesmart-HACS-for-hass.git
cd lifesmart-HACS-for-hass

# 设置conda测试环境（推荐）
# 首先安装conda/anaconda，然后创建测试环境：
conda create -n ci-test-ha2026.2.3-py3.13 python=3.13
conda create -n ci-test-ha-latest-py3.14 python=3.14

# 为 HA 2026.2.3 安装依赖
# （pytest、pytest-asyncio、pytest-cov 由 pytest-homeassistant-custom-component 管理）：
conda activate ci-test-ha2026.2.3-py3.13
pip install "pytest-homeassistant-custom-component==0.13.316"
pip install flake8 black

# 为 HA latest 安装依赖（不锁版本，以安装时最新为准）：
conda activate ci-test-ha-latest-py3.14
pip install pytest-homeassistant-custom-component
pip install flake8 black
```

### 测试

项目使用支持conda环境的综合测试脚本：

```bash
# 运行交互式测试脚本
./.testing/test_ci_locally.sh

# 可用选项：
# 1) ci-test-ha2026.2.3-py3.13 (HA 2026.2.3 + Python 3.13)
# 2) ci-test-ha-latest-py3.14   (HA latest + Python 3.14)
# 3) 完整CI矩阵测试（所有环境）

# 在指定环境运行测试
conda activate ci-test-ha2026.2.3-py3.13
./.testing/test_ci_locally.sh --current

# 运行所有环境测试
./.testing/test_ci_locally.sh --all
```

### 代码质量

```bash
# 使用Black格式化代码（行长度88）
black custom_components/lifesmart/ --line-length 88

# 运行代码检查
flake8 custom_components/lifesmart/

# 运行测试
pytest custom_components/lifesmart/tests/

# 格式化代码
black custom_components/lifesmart/

# 检查代码质量
flake8 custom_components/lifesmart/
```

### 贡献指南

- 遵循现有代码风格（Black 格式化，88字符行长度）
- 为新功能添加全面测试
- 为面向用户的更改更新文档
- 使用约定式提交消息
- 在拉取请求中引用相关问题

详细的贡献指南请参见我们的 [PR 模板](.github/PULL_REQUEST_TEMPLATE.md)。

---

## 图例

**配置示例截图**

![配置示例](./docs/example-configuration.png)
![示例图片](./docs/example-image.png)
![示例图片2](./docs/example-image-2.png)
![示例图片3](./docs/example-image-3.png)
![示例图片4](./docs/example-image-4.png)
