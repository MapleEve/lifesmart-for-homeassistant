#!/bin/bash

# LifeSmart Integration - 版本映射函数
# 为不同HA版本定义兼容的pytest和pytest-homeassistant-custom-component版本

# 函数：显示版本映射表
show_version_mapping() {
  echo "LifeSmart Integration - 正确的HA & Test Dependencies Version Mapping:"
  echo "=================================================================="
  echo "| HA目标版本  | Python | pytest插件版本        | 实际安装HA版本 |"
  echo "|-------------|--------|---------------------|---------------|"
  echo "| 2026.2.3    | 3.13   | ==0.13.316          | 2026.2.3      |"
  echo "| latest      | 3.14   | 不锁（安装时最新）  | 安装时最新    |"
  echo "=================================================================="
}
