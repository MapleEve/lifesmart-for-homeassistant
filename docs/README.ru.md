<sub>🌐 <a href="../README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a> · <b>Русский</b> · <a href="README.ar.md">العربية</a> · <a href="README.th.md">ไทย</a></sub>

> [!WARNING]
> **`v2027.01.1` — стабильный выпуск Gen2 с несовместимыми изменениями (Breaking Changes).**
>
> 1. **Сначала сделайте резервную копию.** Перед обновлением создайте полную резервную копию Home Assistant.
> 2. **Проверьте версии.** Нужны Home Assistant `2026.8.0+` и Python `3.14+`. В Home Assistant OS и Container Python уже есть.
> 3. **Обновите автоматизации.** Для 61 из 62 действий теперь обязателен `config_entry_id`, изменились и некоторые объекты.
>
> Полный список изменений — в [примечаниях к выпуску](https://github.com/MapleEve/lifesmart-for-homeassistant/releases/tag/v2027.01.1). Если у вас более старая версия Home Assistant, оставайтесь на `v2026.05.4`.

<div align="center">

# LifeSmart IoT Интеграция для Home Assistant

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

<img src="./assets/ru/hero.gif" alt="LifeSmart IoT Интеграция для Home Assistant" width="100%" />

<br>

Подключайте устройства умного дома LifeSmart к Home Assistant через облако или локальную сеть.<br>
3 способа подключения, 15 платформ, 62 действия и 128 моделей устройств.<br>
14 731 автоматический тест успешно проходит на Home Assistant 2026.8.0 и 2026.10.4.


<br>

[Обзор](#обзор) · [Функции](#функции) · [Установка](#установка) · [Инициализация](#инициализация) · [Использование](#использование) · [Устройства](#поддерживаемые-устройства) · [Совместимость](#совместимость-и-тестирование) · [Участие](#разработка-и-вклад)

</div>

---

## Обзор

<img src="./assets/ru/overview.gif" alt="Обзор интеграции LifeSmart" width="100%" />

LifeSmart для Home Assistant подключает хабы LifeSmart и их устройства к Home Assistant. Устройства обнаруживаются автоматически, а хаб или облако сразу сообщает об изменении состояния. Поддерживаются выключатели, розетки, светильники, шторы, датчики, климатическая техника, дверные замки, охранные устройства и пульты SPOT, а действия Home Assistant открывают доступ к другим функциям LifeSmart. Установка и обновление выполняются через HACS.

---

## Функции

<img src="./assets/ru/features.gif" alt="Функции" width="100%" />

- **Облако и локальная сеть**: 3 способа подключения (см. таблицу ниже)
- **15 платформ**: `alarm_control_panel`, `binary_sensor`, `button`, `climate`, `cover`, `event`, `light`, `lock`, `number`, `remote`, `scene`, `select`, `sensor`, `siren`, `switch`. Камеры и водонагреватели не поддерживаются
- **62 действия**: сцены, ИК-пульты и кондиционеры, ZigBee, автоматизации LifeSmart, охрана и дверные замки
- **128 моделей устройств**: кроме них, динамически распознаются модели ZigBee и компоненты SUBLIME CoTP (`V_COTP`, 37 `modelKey`)
- **Автоматическое восстановление**: интеграция сама переподключается, а затем полностью синхронизирует состояния
- **Скрытие учётных данных**: пароли и токены скрыты в журналах и файлах диагностики
- **Настройка через интерфейс**: YAML не нужен. Интерфейс доступен на 7 языках: английском, упрощённом китайском, арабском, тайском, японском, корейском и русском
- **Регионы серверов**: Китай, Северная Америка, Европа, Япония, Азиатско-Тихоокеанский регион, Ближний Восток (`MIDEAST`) или автоматический выбор

### Способы подключения

| Способ | Как подключается | Что понадобится |
|--------|------------------|-----------------|
| **Облако** | LifeSmart OpenAPI, обновления через WebSocket | App Key, App Token, User ID и токен пользователя или пароль приложения |
| **Локально** | TCP `8888` на хабе | IP-адрес хаба, локальные логин и пароль |
| **Локальный Web** | HTTP `8008` на хабе, обновления через TCP `8083` | Шлюз с версией 2025 года или новее и включённым WebAPI, локальные логин и пароль |

Локальный Web также даёт доступ к охранным панелям, клавиатурам, рулонным воротам RF4CE и управлению дверными замками.

### Что нового в Gen2

- **Переработана поддержка устройств** на основе официальной спецификации v2.33: 128 статических моделей, включая `SL_COLW`, а также динамическое распознавание ZigBee и компонентов SUBLIME CoTP (`V_COTP`, 37 `modelKey`)
- **Облачный OpenAPI v1.40**: добавлен регион Ближний Восток (`MIDEAST`), `EpSetAttrs` / `EpGetAttrs` (`attrMetas`), необязательный подробный ответ `EpCmd` (`needDetailed`), облачный `EpSetVar` и облачный `EpConfigAgt` только для чтения (9 разрешённых запросов)
- **Добавлен Local Web API** — третий способ подключения
- **8 новых платформ**: `alarm_control_panel`, `button`, `event`, `lock`, `number`, `scene`, `select`, `siren`
- **ИК-пульты SPOT и климат**: автоматическое обнаружение ИК-устройств SPOT и создание объектов `climate`
- **Индикатор статуса шлюза `V_SI`**
- **Совместимость с API `climate` двух версий HA**: поддержка `native_*` в поддерживаемых версиях Home Assistant
- **Понятные ошибки**: при сбое действие возвращает ошибку, а при неудачном входе показывается причина, которую сообщил сервер
- **Более стабильные обновления**: соединения восстанавливаются сами, а хабы не влияют друг на друга

Подробности см. в [CHANGELOG.md](../CHANGELOG.md).

---

## Установка

<img src="./assets/ru/installation.gif" alt="Установка через HACS" width="100%" />

### Установка через HACS

1. Откройте **HACS** в Home Assistant, найдите «LifeSmart» и откройте репозиторий.
2. Нажмите **Download** (Скачать), чтобы установить последний стабильный выпуск (`v2027.01.1`).
3. Перезапустите Home Assistant.
4. Откройте **Настройки → Устройства и службы → Добавить интеграцию** и найдите «LifeSmart».

[![Добавить через HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=MapleEve&repository=lifesmart-for-homeassistant&category=integration)
[![Добавить интеграцию](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=lifesmart)

### Обновление с v2026.05.x

1. Создайте полную резервную копию Home Assistant и сохраните её ещё на одном устройстве.
2. В HACS откройте меню ⋮ для LifeSmart и выберите **Update** (или **Redownload**), чтобы обновиться до `v2027.01.1`.
3. Перезапустите Home Assistant, затем проверьте **Настройки → Система → Исправления** (Repairs) и журнал.
4. Добавьте `config_entry_id` в автоматизации и скрипты и замените объекты, перечисленные в [примечаниях к выпуску](https://github.com/MapleEve/lifesmart-for-homeassistant/releases/tag/v2027.01.1).

Если вы устанавливали zip-сборку (`v2026.05.0`–`v2026.05.2`), перед шагом 2 удалите папку `/config/custom_components/lifesmart`. Настройки интеграции сохранятся. Чтобы вернуться назад, восстановите резервную копию из шага 1.

---

## Инициализация

<img src="./assets/ru/initialization.gif" alt="Инициализация и настройка" width="100%" />

### Предварительные требования

- **Облако**: зарегистрируйте приложение на [LifeSmart Open Platform](http://www.ilifesmart.com/open/login) и получите App Key и App Token. User ID указан в мобильном приложении LifeSmart.
- **Локально**: нужны IP-адрес хаба, порт (по умолчанию `8888`), имя пользователя и пароль (по умолчанию оба `admin`).
- **Локальный Web**: нужен шлюз с версией 2025 года или новее. По умолчанию этот API отключён, поэтому сначала отсканируйте QR-код «enable WebAPI» в официальном приложении. Также понадобятся IP-адрес шлюза, порт (по умолчанию `8008`), локальные логин и пароль.

### Шаги настройки

В русской локализации интерфейса названия пунктов переведены; ниже приведены английские обозначения.

#### Облако

1. Выберите **Cloud connection**.
2. Введите App Key, App Token и User ID, затем выберите регион сервера и способ аутентификации.
3. Введите токен пользователя (User Token) или пароль приложения (App account password). Токен обновляется автоматически.

#### Локально

1. Выберите **Local connection**.
2. Введите IP-адрес хаба, порт, имя пользователя и пароль.

#### Локальный Web

1. Выберите **Local Web connection**.
2. Выберите найденный в сети шлюз или введите его IP-адрес, затем укажите порт, имя пользователя и пароль.

Чтобы позже изменить данные для входа, выберите **Перенастроить** (Reconfigure) в меню ⋮ интеграции. Чтобы исключить устройства или добавить пульты, нажмите **Настроить** (Configure, ⚙️).

---

## Использование

<img src="./assets/ru/usage.gif" alt="Сервисы Home Assistant" width="100%" />

### Действия Home Assistant

В старых версиях Home Assistant действия назывались сервисами, или службами.

| Группа | Кол-во | Примеры |
|--------|--------|---------|
| Устройства и сцены | 19 | `trigger_scene`, `batch_set`, `get_device_attrs`, `add_device`, `ep_cmd`, `ep_set_var`, `query_hub_config` |
| ИК-пульты | 14 | `send_ir_keys`, `send_ackeys`, `send_ir_codes`, `learn_ir_code` |
| ZigBee | 4 | `zigbee_set_command`, `zigbee_door_lock_command`, `zigbee_refresh_node_info` |
| Автоматизации и избранное LifeSmart | 11 | `get_all_ais`, `create_ai`, `control_ai`, `get_all_favorites` |
| Охрана и дверные замки | 13 | `get_security_area`, `query_keypad_users`, `rf4ce_shutter_command`, `unlock_door` |
| Выключатели | 1 | `press_switch` |

- **Для 61 действия обязателен `config_entry_id`.** Он указывает, какое подключение LifeSmart использовать. Чтобы его узнать, откройте **Панель разработчика → Действия**, выберите действие и запись LifeSmart, затем переключитесь в режим YAML.
- **Единственное исключение — `press_switch`.** Для него указывается объект выключателя.
- **Набор действий зависит от способа подключения.** 5 действий работают при любом подключении (`trigger_scene`, `send_ir_keys`, `send_ackeys`, `send_ir_codes`, `press_switch`), 10 — только через облако, 16 — через облако и локальный Web (включая `set_device_attrs`), 31 — только через локальный Web. Если подключение не поддерживает действие, возвращается ошибка.
- **Сбой действия останавливает скрипт.** Для шагов, которые могут завершиться ошибкой, добавьте `continue_on_error: true`.

Отправка ИК-команды:

```yaml
action: lifesmart.send_ir_keys
data:
  config_entry_id: "YOUR_CONFIG_ENTRY_ID" # обязательно
  agt: "_xXXXXXXXXXXXXXXXXX"
  me: "sl_spot_xxxxxxxx"
  ai: "AI_IR_xxxx_xxxxxxxx"
  category: "tv"
  brand: "custom"
  keys: ["POWER"]
```

Нажатие выключателя на одну секунду:

```yaml
action: lifesmart.press_switch
target:
  entity_id: switch.your_switch
data:
  duration: 1000 # миллисекунды, необязательно
```

Что-то не работает? См. [руководство по устранению неполадок (на английском)](../troubleshooting.md).

---

## Поддерживаемые устройства

<img src="./assets/ru/devices.gif" alt="Поддерживаемые устройства" width="100%" />

Все 128 статических моделей устройств:

| Категория | Модели |
|-----------|--------|
| **Выключатели и диммеры** | SL_SW_RC, SL_SW_RC1/2/3, SL_SF_RC, SL_SW_IF1/2/3, SL_SF_IF1/2/3, SL_SW_CP1/2/3, SL_SW_FE1/2, SL_SW_ND1/2/3, SL_MC_ND1/2/3, SL_SW_NS1/2/3, SL_SW_BS1/2/3, SL_SW_MJ1/2/3, SL_SW_DM1, SL_SW_WW, SL_SPWM, SL_S, SL_P_SW, V_IND_S, V_HG_L, V_HG_XX |
| **Кнопки и панели сцен** | SL_SC_BB, SL_SC_BB_V2, SL_P_B, SL_SW_NS6 |
| **Розетки** | SL_OL, SL_OL_3C, SL_OL_DE, SL_OL_UK, SL_OL_UL, SL_OL_W, SL_OE_3C, SL_OE_DE, SL_OE_W, OD_WE_OT1 |
| **Светильники** | SL_LI_WW, SL_LI_RGBW, SL_CT_RGBW, SL_SC_RGB, OD_WE_QUAN, SL_LI_GD1, SL_LI_UG1, SL_LI_IR |
| **Шторы и гаражные ворота** | SL_SW_WIN, SL_CN_IF, SL_CN_FE, SL_DOOYA, SL_P_V2, SL_ETDOOR |
| **Датчики** | SL_SC_G, SL_SC_BG, SL_SC_GS, SL_SC_MHW, SL_SC_BM, SL_SC_CM, SL_BP_MZ, SL_P_RM, SL_SC_THL, SL_SC_BE, SL_SC_B1, SL_SC_CA, SL_SC_CQ, SL_SC_CH, SL_SC_CP, SL_SC_CN, SL_SC_WA, SL_P_A, LSSSMINIV1, ELIQ_EM, V_DLT645_P |
| **Климат и вентиляция** | SL_NATURE, SL_FCU, V_AIR_P, SL_UACCB, SL_CP_AIR, SL_CP_DN, SL_DN, SL_CP_VL, V_T8600_P, SL_TR_ACIPM, V_FRESH_P, V_SZJSXR_P, OD_MFRESH_M8088 |
| **Дверные замки** | SL_LK_LS, SL_LK_GTM, SL_LK_AG, SL_LK_SG, SL_LK_YL, SL_LK_SWIFTE, SL_LK_TY, SL_LK_DJ, SL_P_BDLK, OD_JIUWANLI_LOCK1, V_DUNJIA_P |
| **Охрана** | SL_DF_GG, SL_DF_MM, SL_DF_SR, SL_DF_BB, SL_DF_KP, V_SI, SL_ALM |
| **SPOT и ИК** | MSL_IRCTL, OD_WE_IRCTL, SL_SPOT, SL_P_IR |
| **Контроллеры** | SL_P, SL_JEMA, V_485_P, SL_COLW |
| **Голосовое управление** | SL_SC_CV (распознаётся, но пока не создаёт объектов) |

- Код с суффиксом версии относится к базовой модели, если он не указан в таблице отдельно. Например, `SL_LK_YL_V1` соответствует SL_LK_YL в таблице.
- Модели ZigBee распознаются динамически по официальным правилам именования, поэтому в таблице их нет.
- Компоненты SUBLIME CoTP (`V_COTP`, 37 `modelKey`) распознаются динамически согласно спецификации v2.33, поэтому в таблице их нет.
- Дверные замки представлены датчиками и бинарными датчиками, а не объектами замка. Удалённое открытие доступно как действие при подключении через локальный Web.

Полные определения см. в [спецификациях устройств](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart/core/config/specs).

---

## Совместимость и тестирование

<img src="./assets/ru/compatibility.gif" alt="Совместимость и тестирование" width="100%" />

### Поддержка версий Home Assistant

| Home Assistant | Python | Результат тестов |
|----------------|--------|------------------|
| **2026.8.0** (минимальная) | 3.14 | ✅ `14,731 passed / 0 failed` |
| **2026.10.4** (последняя на момент тестов) | 3.14 | ✅ `14,731 passed / 0 failed` |

Проверено в CI для выпуска `v2027.01.1`.

### Проверка на реальных устройствах

На рабочем Home Assistant проверены один хаб и один дверной замок `SL_LK_YL_V1`. Всё остальное покрыто только автоматическими тестами, поэтому нам важны ваши отзывы.

[Создайте issue](https://github.com/MapleEve/lifesmart-for-homeassistant/issues) и расскажите, что работает, а что нет. Укажите версию Home Assistant, способ подключения и модель устройства, приложите файл диагностики и журнал отладки. Перед публикацией удалите из журнала App Key и User ID. Идентификаторы хаба и устройств остаются в обоих файлах.

### Стандарты качества кода

- **Black**: длина строки 88 символов
- **Flake8**: нет замечаний к коду интеграции
- **CI**: каждый pull request проверяется на минимальной и последней версиях Home Assistant

---

## Разработка и вклад

<img src="./assets/ru/contributing.gif" alt="Разработка и вклад" width="100%" />

### Настройка среды разработки

Требуется Python 3.14.

```bash
git clone https://github.com/MapleEve/lifesmart-for-homeassistant.git
cd lifesmart-for-homeassistant

python3.14 -m venv .venv
source .venv/bin/activate
pip install "pytest-homeassistant-custom-component==0.13.354" "habluetooth<10"
pip install flake8 black
```

### Тестирование

```bash
PYTHONPATH=. pytest -v custom_components/lifesmart/tests/  # запуск тестов
flake8 custom_components/lifesmart                         # линтинг
black custom_components/lifesmart/                         # форматирование кода
```

### Руководство по вкладу

- Соблюдать форматирование Black (длина строки 88 символов)
- Добавлять тесты для новых функций
- Обновлять документацию при изменениях, заметных пользователям
- Писать сообщения коммитов в формате Conventional Commits
- Указывать связанные issue в pull request

Подробности см. в [шаблоне PR](../.github/PULL_REQUEST_TEMPLATE.md).

---

## Лицензия

[![FOSSA Status](https://app.fossa.com/api/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant.svg?type=large)](https://app.fossa.com/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant?ref=badge_large)
