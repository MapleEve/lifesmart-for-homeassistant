# ADR-0005: Gen2 收口的实施风格

- 状态：已接受
- 日期：2026-11-13
- 范围：Gen2 收口（配置对齐规格基线、补测试工厂、把测试接上工厂）的实施风格

## 背景

以下事实是 2026-11-13 只读查证得到的，不是 PM 原话。

- 型号与覆盖：134 个型号里，123 个有配置（`core/config/device_specs.py`）、11 个没有；31 个有测试工厂数据（`tests/utils/typed_factories.py`）、103 个没有。
- Gen2（分支 sync/2026-05-main-fixes-into-gen2 工作区）与本地 main 的兼容面，共 8 项：
  1. 发布状态：不同。main 线有 tag v2026.05.0–v2026.05.3；Gen2 自分叉点 07c7f8d 之后没有任何 tag。
  2. 实体 unique_id 公式：相同（main `helpers.py:58-87`，Gen2 `core/helpers.py:35-75`，输出一致）。这只在公式层面成立：同一设备的 IO 口在 Gen2 是否仍落在与 main 相同的平台和 sub_key 上没有验证；平台或 sub_key 一变，注册表条目就不同。
  3. 实体名称与 entity_id：部分不同。共有平台的 object_id 公式相同；binary_sensor 的显示名不同（main `binary_sensor.py:104` 为设备名加大写 sub_key，Gen2 `binary_sensor.py:171`、`:176` 为设备名加后缀），Gen2 binary_sensor 对 bitmask 虚拟子设备还有 main 没有的命名分支（`binary_sensor.py:172-174`）。
  4. config entry：相同。VERSION 两边都是 1（main `config_flow.py:133`，Gen2 `config_flow.py:160`），都没有迁移函数；main 的 10 个 CONF_* 键在 Gen2 同名同值，Gen2 另有新增键；config entry 的 unique_id 两边都取 userid。
  5. 设备注册表 identifiers：部分不同。共有平台都是 `(DOMAIN, agt, me)`；Gen2 新平台 event、number、lock、camera 用 `(DOMAIN, me)`（`event.py:312`、`number.py:418`、`lock.py:530`、`camera.py:216`）。
  6. 服务：相同。四个服务名、`services.yaml`、处理函数读取的字段两边一致。
  7. 平台列表：不同。main 7 个（`const.py:519-528`）；Gen2 17 个（`core/const.py:283-301`），包含 main 的 7 个，没有减少。
  8. 内部兼容层：不同。main 有 `compatibility.py`；Gen2 工作区已删除 `core/compatibility.py`（已暂存），但仍有回退字段逻辑（如 `core/data/processors/io_processors.py:294-306`），未逐个判定是否属于旧架构回退。

提问措辞更正：主对话提问时写了「Gen2 还没发布过」，当时的依据只是本地没有 Gen2 发布过的证据，GitHub Releases 没有查。2026-11-13 补查远端（只读，未 fetch）：远端 2025-08-05 之后共有 5 个 tag（v2026.05.0–v2026.05.4），其中 v2026.05.2–v2026.05.4 有正式 Release；这 5 个 tag 的提交里都没有 `device_specs.py`。补查后确认，远端也没有 Gen2 线的任何 tag 或 Release。

## 决策

主对话向 PM 提问（逐字）：「Gen2 收口（配置对齐规格基线、补测试工厂、把测试接上工厂）用哪种实施风格？已查：134 个型号里 123 个有配置、31 个有工厂数据；Gen2 与 main 的 unique_id 公式、配置项、服务相同，Gen2 还没发布过。」

三个选项（标签与说明都由主对话拟写，逐字）：

1. 「最小改动，保住老用户 (Recommended)」：「在现有 Gen2 代码上逐型号改配置、补工厂数据、接测试，不重写模块。main 线老用户升级后实体和配置不丢；对齐规格导致个别实体 ID 要变时，逐个报给你定。」
2. 「允许重写，保住老用户」：「对不上的模块（配置表、解析器、处理器）可以整块重写，但 main 线老用户升级后实体和配置仍然不丢。」
3. 「允许重写，不保兼容」：「可以整块重写，也不保证老用户的实体 ID 延续；升级后可能要重新配置，自动化要重绑。」

PM 的回答（逐字）：「允许重写，保住老用户」。PM 选中选项 2。主对话推荐的是选项 1，PM 没有采纳。

据此：

- 对不上的模块（配置表、解析器、处理器）可以整块重写。
- main 线老用户升级后实体和配置不丢。

## 被拒绝的方案

- 选项 1「最小改动，保住老用户」：没有被选。PM 没有说明理由。
- 选项 3「允许重写，不保兼容」：没有被选。PM 没有说明理由。

## 后果

以下事项尚未决定，本 ADR 不作结论：

- 「实体和配置不丢」按什么判定：哪些标识必须保持不变、怎样验证。
- 对齐规格基线必须改变某个实体标识时怎么处理：所选选项 2 的说明没有写；未被选中的选项 1 的说明里有「逐个报给你定」，不适用于所选选项。
- 哪些模块重写、重写到什么程度。
- 逐设备的 IO 口在 Gen2 是否仍落在与 main 相同的平台和 sub_key 上，尚未验证。
- 保住老用户所需的标识延续，与项目 CLAUDE.md「重构验证中，不得为了让验证通过而添加老架构的常量或逻辑」怎样并存。
