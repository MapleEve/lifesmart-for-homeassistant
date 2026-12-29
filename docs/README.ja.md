<sub>🌐 <a href="../README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <b>日本語</b> · <a href="README.ko.md">한국어</a> · <a href="README.ru.md">Русский</a></sub>

> [!WARNING]
> **`v2026.12.25-rc.1` は破壊的変更（Breaking Changes）を含む Gen2 のプレリリースです。**
>
> 1. **先にバックアップ**：アップグレードの前に、Home Assistant の完全バックアップを作成してください。
> 2. **バージョンを確認**：Home Assistant `2026.8.0+` と Python `3.14+` が必要です。Home Assistant OS と Container には Python が含まれています。
> 3. **HACS で Beta を有効化**：このリポジトリのプレリリース用スイッチエンティティ（初期状態は無効）をオンにするか、**Redownload（再ダウンロード）→ Need a different version?** でこのバージョンを選択してください。
> 4. **オートメーションを更新**：60 個のアクションのうち 59 個で `config_entry_id` が必須になりました。一部のエンティティも変わっています。
>
> 変更点の一覧は[リリースノート](https://github.com/MapleEve/lifesmart-for-homeassistant/releases/tag/v2026.12.25-rc.1)をご覧ください。安定版が必要な場合は、`v2026.05.4` のままお使いください。

<div align="center">

# LifeSmart IoT Home Assistant インテグレーション

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg)](https://github.com/hacs/integration)
![GitHub License](https://img.shields.io/github/license/MapleEve/lifesmart-for-homeassistant)
[![version](https://img.shields.io/github/manifest-json/v/MapleEve/lifesmart-for-homeassistant?filename=custom_components%2Flifesmart%2Fmanifest.json)](https://github.com/MapleEve/lifesmart-for-homeassistant/releases/latest)
[![stars](https://img.shields.io/github/stars/MapleEve/lifesmart-for-homeassistant)](https://github.com/MapleEve/lifesmart-for-homeassistant/stargazers)
[![issues](https://img.shields.io/github/issues/MapleEve/lifesmart-for-homeassistant)](https://github.com/MapleEve/lifesmart-for-homeassistant/issues)
![haasfestworkflow](https://github.com/MapleEve/lifesmart-for-homeassistant/actions/workflows/haas-vali.yml/badge.svg)
![hacsworkflow](https://github.com/MapleEve/lifesmart-for-homeassistant/actions/workflows/hacs-vali.yml/badge.svg)
[![FOSSA Status](https://app.fossa.com/api/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant.svg?type=shield)](https://app.fossa.com/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant?ref=badge_shield)

<br>
<br>

<img src="./assets/ja/hero.gif" alt="LifeSmart IoT Home Assistant インテグレーション" width="100%" />

<br>

LifeSmart のスマートホームデバイスを、クラウドまたはローカルネットワーク経由で Home Assistant に接続します。<br>
3 種類の接続方式、15 プラットフォーム、60 アクション、127 機種に対応しています。<br>
14,612 件の自動テストが、Home Assistant 2026.8.0 と 2026.10.4 ですべて成功しています。


<br>

[概要](#概要) · [機能](#機能) · [インストール](#インストール) · [初期設定](#初期設定) · [使い方](#使い方) · [対応デバイス](#対応デバイス) · [互換性](#互換性とテスト) · [コントリビューション](#開発とコントリビューション)

</div>

---

## 概要

<img src="./assets/ja/overview.gif" alt="LifeSmart インテグレーション概要" width="100%" />

LifeSmart for Home Assistant は、LifeSmart のハブとそのデバイスを Home Assistant に接続します。デバイスは自動で検出され、状態の変化はハブまたはクラウドからプッシュで届きます。スイッチ、コンセント、照明、カーテン、センサー、空調、ドアロック、セキュリティ機器、SPOT リモコンに対応しており、Home Assistant のアクションからさらに多くの LifeSmart の機能を利用できます。インストールと更新は HACS で行えます。

---

## 機能

<img src="./assets/ja/features.gif" alt="機能" width="100%" />

- **クラウドとローカル**：3 種類の接続方式（下の表を参照）
- **15 プラットフォーム**：`alarm_control_panel`、`binary_sensor`、`button`、`climate`、`cover`、`event`、`light`、`lock`、`number`、`remote`、`scene`、`select`、`sensor`、`siren`、`switch`。カメラと給湯器には対応していません
- **60 アクション**：シーン、赤外線・エアコンのリモコン、ZigBee、LifeSmart のオートメーション、セキュリティ、ドアロック
- **127 機種**：このほか、ZigBee の機種を動的に認識します
- **自動復旧**：切断されると自動で再接続し、復旧後に全体を同期します
- **認証情報のマスク**：ログと診断ファイルでは、パスワードとトークンが伏せられます
- **画面で設定**：YAML は不要です。設定画面は英語と簡体字中国語に対応しています
- **サーバー地域**：中国、北米、欧州、日本、アジア太平洋、または自動選択

### 接続方式

| 方式 | 接続方法 | 必要なもの |
|------|---------|-----------|
| **クラウド** | LifeSmart OpenAPI（WebSocket プッシュ） | App Key、App Token、User ID、およびユーザートークンまたはアプリのパスワード |
| **ローカル** | ハブの TCP `8888` | ハブの IP アドレスとローカルのログイン情報 |
| **ローカル Web** | ハブの HTTP `8008`（プッシュは TCP `8083`） | WebAPI を有効にした 2025 年以降のバージョンのゲートウェイと、ローカルのログイン情報 |

ローカル Web では、セキュリティパネル、キーパッド、RF4CE シャッター、ドアロックの管理も利用できます。

### Gen2 の変更点

- **デバイス対応を全面刷新**：公式デバイス仕様 v2.32 に基づいています
- **ローカル Web API を追加**：3 つ目の接続方式です
- **8 つのプラットフォームを追加**：`alarm_control_panel`、`button`、`event`、`lock`、`number`、`scene`、`select`、`siren`
- **わかりやすいエラー**：アクションが失敗するとエラーになり、ログインに失敗するとサーバーが返した理由が表示されます
- **安定した更新**：接続は自動で復旧し、複数のハブが互いに影響しません

詳しくは [CHANGELOG.md](../CHANGELOG.md) をご覧ください。

---

## インストール

<img src="./assets/ja/installation.gif" alt="HACSからのインストール" width="100%" />

### HACS からのインストール

1. Home Assistant で **HACS** を開き、「LifeSmart」を検索してリポジトリを開きます。
2. **ダウンロード**（Download）をクリックします。このプレリリースを使う場合は、**Need a different version?**（別のバージョン）で `v2026.12.25-rc.1` を選択します。
3. Home Assistant を再起動します。
4. **設定 → デバイスとサービス → 統合を追加**（Add integration）で「LifeSmart」を検索します。

[![HACSで追加](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=MapleEve&repository=lifesmart-for-homeassistant&category=integration)
[![インテグレーションを追加](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=lifesmart)

### v2026.05.x からのアップグレード

1. Home Assistant の完全バックアップを作成し、別のデバイスにもコピーを保存します。
2. HACS で LifeSmart の ⋮ メニューを開いて **Redownload**（再ダウンロード）を選び、**Need a different version?** で `v2026.12.25-rc.1` を選択します。
3. Home Assistant を再起動し、**設定 → システム → 修復**（Repairs）とログを確認します。
4. オートメーションとスクリプトに `config_entry_id` を追加し、[リリースノート](https://github.com/MapleEve/lifesmart-for-homeassistant/releases/tag/v2026.12.25-rc.1)に記載されたエンティティを置き換えます。

zip 版（`v2026.05.0`～`v2026.05.2`）を使っていた場合は、手順 2 の前に `/config/custom_components/lifesmart` フォルダーを削除してください。インテグレーションの設定は残ります。元に戻すときは、手順 1 のバックアップを復元してください。

---

## 初期設定

<img src="./assets/ja/initialization.gif" alt="初期設定" width="100%" />

### 前提条件

- **クラウド**：[LifeSmart Open Platform](http://www.ilifesmart.com/open/login) でアプリを登録し、App Key と App Token を取得します。User ID は LifeSmart アプリで確認できます。
- **ローカル**：ハブの IP アドレス、ポート（デフォルト `8888`）、ユーザー名とパスワード（デフォルトはどちらも `admin`）が必要です。
- **ローカル Web**：2025 年以降のバージョンのゲートウェイが必要です。この API は初期状態で無効なので、先に公式アプリで「enable WebAPI」の QR コードをスキャンしてください。ゲートウェイの IP アドレス、ポート（デフォルト `8008`）、ローカルのログイン情報も必要です。

### 設定手順

設定画面に日本語表示はないため、選択肢は英語で記載しています。

#### クラウド

1. **Cloud connection** を選択します。
2. App Key、App Token、User ID を入力し、サーバー地域と認証方法を選択します。
3. ユーザートークン（User Token）またはアプリのパスワード（App account password）を入力します。トークンは自動で更新されます。

#### ローカル

1. **Local connection** を選択します。
2. ハブの IP アドレス、ポート、ユーザー名、パスワードを入力します。

#### ローカル Web

1. **Local Web connection** を選択します。
2. ネットワーク上で見つかったゲートウェイを選ぶか、IP アドレスを入力します。続けて、ポート、ユーザー名、パスワードを入力します。

ログイン情報を後から変更するには、インテグレーションの ⋮ メニューで**再設定**（Reconfigure）を選びます。デバイスの除外やリモコンの追加は、**設定**（Configure、⚙️）から行います。

---

## 使い方

<img src="./assets/ja/usage.gif" alt="Home Assistantサービス" width="100%" />

### Home Assistant のアクション

アクションは、以前の Home Assistant では「サービス」と呼ばれていました。

| 分類 | 数 | 主なアクション |
|------|----|--------------|
| デバイスとシーン | 17 | `trigger_scene`、`batch_set`、`get_device_attrs`、`add_device`、`ep_cmd` |
| 赤外線リモコン | 14 | `send_ir_keys`、`send_ackeys`、`send_ir_codes`、`learn_ir_code` |
| ZigBee | 4 | `zigbee_set_command`、`zigbee_door_lock_command`、`zigbee_refresh_node_info` |
| LifeSmart のオートメーションとお気に入り | 11 | `get_all_ais`、`create_ai`、`control_ai`、`get_all_favorites` |
| セキュリティとドアロック | 13 | `get_security_area`、`query_keypad_users`、`rf4ce_shutter_command`、`unlock_door` |
| スイッチ | 1 | `press_switch` |

- **59 個のアクションで `config_entry_id` が必須です。** どの LifeSmart 接続を使うかを指定します。**開発者ツール → アクション**でアクションと LifeSmart のエントリを選び、YAML モードに切り替えると確認できます。
- **例外は `press_switch` だけです。** 代わりにスイッチエンティティを指定します。
- **使えるアクションは接続方式によって異なります。** 3 方式すべてで使えるものが 5 個（`trigger_scene`、`send_ir_keys`、`send_ackeys`、`send_ir_codes`、`press_switch`）、クラウドのみが 8 個、クラウドとローカル Web が 15 個、ローカル Web のみが 32 個です。対応していない接続で実行するとエラーになります。
- **アクションが失敗するとスクリプトが止まります。** 失敗してもよいステップには `continue_on_error: true` を追加してください。

赤外線キーを送信する例：

```yaml
action: lifesmart.send_ir_keys
data:
  config_entry_id: "YOUR_CONFIG_ENTRY_ID" # 必須
  agt: "_xXXXXXXXXXXXXXXXXX"
  me: "sl_spot_xxxxxxxx"
  ai: "AI_IR_xxxx_xxxxxxxx"
  category: "tv"
  brand: "custom"
  keys: ["POWER"]
```

スイッチを 1 秒間だけオンにする例：

```yaml
action: lifesmart.press_switch
target:
  entity_id: switch.your_switch
data:
  duration: 1000 # ミリ秒、省略可
```

うまく動かないときは、[トラブルシューティングガイド（英語）](../troubleshooting.md)をご覧ください。

---

## 対応デバイス

<img src="./assets/ja/devices.gif" alt="対応デバイス" width="100%" />

対応する 127 機種の一覧です。

| カテゴリ | 機種 |
|---------|------|
| **スイッチと調光器** | SL_SW_RC、SL_SW_RC1/2/3、SL_SF_RC、SL_SW_IF1/2/3、SL_SF_IF1/2/3、SL_SW_CP1/2/3、SL_SW_FE1/2、SL_SW_ND1/2/3、SL_MC_ND1/2/3、SL_SW_NS1/2/3、SL_SW_BS1/2/3、SL_SW_MJ1/2/3、SL_SW_DM1、SL_SW_WW、SL_SPWM、SL_S、SL_P_SW、V_IND_S、V_HG_L、V_HG_XX |
| **ボタンとシーンパネル** | SL_SC_BB、SL_SC_BB_V2、SL_P_B、SL_SW_NS6 |
| **コンセント** | SL_OL、SL_OL_3C、SL_OL_DE、SL_OL_UK、SL_OL_UL、SL_OL_W、SL_OE_3C、SL_OE_DE、SL_OE_W、OD_WE_OT1 |
| **照明** | SL_LI_WW、SL_LI_RGBW、SL_CT_RGBW、SL_SC_RGB、OD_WE_QUAN、SL_LI_GD1、SL_LI_UG1、SL_LI_IR |
| **カーテンとガレージドア** | SL_SW_WIN、SL_CN_IF、SL_CN_FE、SL_DOOYA、SL_P_V2、SL_ETDOOR |
| **センサー** | SL_SC_G、SL_SC_BG、SL_SC_GS、SL_SC_MHW、SL_SC_BM、SL_SC_CM、SL_BP_MZ、SL_P_RM、SL_SC_THL、SL_SC_BE、SL_SC_B1、SL_SC_CA、SL_SC_CQ、SL_SC_CH、SL_SC_CP、SL_SC_CN、SL_SC_WA、SL_P_A、LSSSMINIV1、ELIQ_EM、V_DLT645_P |
| **空調と換気** | SL_NATURE、SL_FCU、V_AIR_P、SL_UACCB、SL_CP_AIR、SL_CP_DN、SL_DN、SL_CP_VL、V_T8600_P、SL_TR_ACIPM、V_FRESH_P、V_SZJSXR_P、OD_MFRESH_M8088 |
| **ドアロック** | SL_LK_LS、SL_LK_GTM、SL_LK_AG、SL_LK_SG、SL_LK_YL、SL_LK_SWIFTE、SL_LK_TY、SL_LK_DJ、SL_P_BDLK、OD_JIUWANLI_LOCK1、V_DUNJIA_P |
| **セキュリティ** | SL_DF_GG、SL_DF_MM、SL_DF_SR、SL_DF_BB、SL_DF_KP、V_SI、SL_ALM |
| **SPOT と赤外線** | MSL_IRCTL、OD_WE_IRCTL、SL_SPOT、SL_P_IR |
| **コントローラー** | SL_P、SL_JEMA、V_485_P |
| **音声** | SL_SC_CV（認識しますが、まだエンティティは作成されません） |

- バージョン付きの型番は、表に個別の記載がなければ基本型番として扱います。たとえば `SL_LK_YL_V1` は、表の SL_LK_YL に当たります。
- ZigBee の機種は公式の命名規則に従って動的に認識するため、表には載せていません。
- ドアロックは、ロックエンティティではなくセンサーとバイナリセンサーとして表示されます。遠隔解錠は、ローカル Web 接続のアクションで行えます。

すべての定義は[デバイス仕様](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart/core/config/specs)をご覧ください。

---

## 互換性とテスト

<img src="./assets/ja/compatibility.gif" alt="互換性とテスト" width="100%" />

### 対応する Home Assistant のバージョン

| Home Assistant | Python | テスト結果 |
|----------------|--------|----------|
| **2026.8.0**（最低バージョン） | 3.14 | ✅ `14,612 passed / 0 failed` |
| **2026.10.4**（テスト時の最新） | 3.14 | ✅ `14,612 passed / 0 failed` |

コミット `88fc48d` に対する [CI Run 51983681766](https://github.com/MapleEve/lifesmart-for-homeassistant/actions/runs/51983681766) の結果です。

### 実機での検証

本番環境の Home Assistant で検証できたのは、ハブ 1 台とドアロック `SL_LK_YL_V1` 1 台だけです。それ以外は自動テストのみのため、皆さまからの報告をお待ちしています。

動作した場合もしなかった場合も、[Issue](https://github.com/MapleEve/lifesmart-for-homeassistant/issues) でお知らせください。Home Assistant のバージョン、接続方式、機種、診断ファイル、デバッグログを添えてください。公開する前に、ログから App Key と User ID を削除してください。ハブ ID とデバイス ID はどちらのファイルにも残ります。

### コード品質基準

- **Black**：1 行 88 文字
- **Flake8**：インテグレーションのコードで指摘ゼロ
- **CI**：すべてのプルリクエストを、最低バージョンと最新バージョンの Home Assistant でテスト

---

## 開発とコントリビューション

<img src="./assets/ja/contributing.gif" alt="開発とコントリビューション" width="100%" />

### 開発環境セットアップ

Python 3.14 が必要です。

```bash
git clone https://github.com/MapleEve/lifesmart-for-homeassistant.git
cd lifesmart-for-homeassistant

python3.14 -m venv .venv
source .venv/bin/activate
pip install "pytest-homeassistant-custom-component==0.13.354" "habluetooth<10"
pip install flake8 black
```

### テスト

```bash
PYTHONPATH=. pytest -v custom_components/lifesmart/tests/  # テスト実行
flake8 custom_components/lifesmart                         # リント
black custom_components/lifesmart/                         # コードフォーマット
```

### コントリビューションガイドライン

- Black フォーマット（1 行 88 文字）に従う
- 新機能にはテストを追加する
- ユーザーに影響する変更ではドキュメントも更新する
- Conventional Commits 形式のコミットメッセージを使う
- プルリクエストで関連する Issue を参照する

詳しくは [PR テンプレート](../.github/PULL_REQUEST_TEMPLATE.md)をご覧ください。

---

## ライセンス

[![FOSSA Status](https://app.fossa.com/api/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant.svg?type=large)](https://app.fossa.com/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant?ref=badge_large)
