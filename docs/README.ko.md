<sub>🌐 <a href="../README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a> · <b>한국어</b> · <a href="README.ru.md">Русский</a> · <a href="README.ar.md">العربية</a> · <a href="README.th.md">ไทย</a></sub>

<div align="center">

# LifeSmart IoT Home Assistant 통합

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

<img src="./assets/ko/hero.gif" alt="LifeSmart IoT Home Assistant 통합" width="100%" />

<br>

LifeSmart 스마트홈 기기를 클라우드 또는 로컬 네트워크로 Home Assistant에 연결합니다.<br>
연결 방식 3가지, 플랫폼 15개, 액션 62개, 기기 모델 158개(정적 121 + SUBLIME CoTP 37, ZigBee 동적 인식)를 지원합니다.<br>
14,688개의 자동화 테스트가 Home Assistant 2026.8.0과 2026.10.4에서 모두 통과했습니다.


<br>

[개요](#개요) · [기능](#기능) · [설치](#설치) · [초기 설정](#초기-설정) · [사용 방법](#사용-방법) · [지원 기기](#지원-기기) · [호환성](#호환성-및-테스트) · [기여](#개발-및-기여)

</div>

---

## 개요

<img src="./assets/ko/overview.gif" alt="LifeSmart 통합 개요" width="100%" />

LifeSmart for Home Assistant는 LifeSmart 허브와 기기를 Home Assistant에 연결합니다. 기기는 자동으로 검색되며, 상태 변화는 허브나 클라우드에서 푸시로 전달됩니다. 스위치, 콘센트, 조명, 커튼, 센서, 냉난방, 도어록, 보안 기기, SPOT 리모컨을 지원하고, Home Assistant 액션으로 더 많은 LifeSmart 기능을 사용할 수 있습니다. HACS로 설치하고 업데이트할 수 있습니다.

---

## 기능

<img src="./assets/ko/features.gif" alt="기능" width="100%" />

- **클라우드와 로컬**: 3가지 연결 방식(아래 표 참조)
- **플랫폼 15개**: `alarm_control_panel`, `binary_sensor`, `button`, `climate`, `cover`, `event`, `light`, `lock`, `number`, `remote`, `scene`, `select`, `sensor`, `siren`, `switch`. 카메라와 온수기는 지원하지 않습니다
- **액션 62개**: 장면, 적외선 및 에어컨 리모컨, ZigBee, LifeSmart 자동화, 보안, 도어록
- **기기 모델 158개**: 정적 121개(10개 모듈 119 + 공식 부속 문서 2) + SUBLIME CoTP(`V_COTP`) 37개 `modelKey`, ZigBee 동적 인식 포함
- **자동 복구**: 연결이 끊기면 자동으로 다시 연결하고, 복구 후 전체 상태를 동기화합니다
- **인증 정보 가림**: 로그와 진단 파일에서 비밀번호와 토큰이 가려집니다
- **UI에서 설정**: YAML이 필요 없습니다. 설정 화면은 7개 언어(영어, 중국어 간체, 아랍어, 태국어, 일본어, 한국어, 러시아어)로 제공됩니다
- **서버 지역**: 중국, 북미, 유럽, 일본, 아시아 태평양, 중동(`MIDEAST`) 또는 자동 선택

### 연결 방식

| 방식 | 연결 방법 | 필요한 것 |
|------|---------|---------|
| **클라우드** | LifeSmart OpenAPI(WebSocket 푸시) | App Key, App Token, User ID, 그리고 사용자 토큰 또는 앱 비밀번호 |
| **로컬** | 허브의 TCP `8888` | 허브 IP 주소와 로컬 로그인 정보 |
| **로컬 Web** | 허브의 HTTP `8008`(푸시는 TCP `8083`) | WebAPI를 켠 2025년 이후 버전의 게이트웨이와 로컬 로그인 정보 |

로컬 Web에서는 보안 패널, 키패드, RF4CE 롤러 도어, 도어록 관리도 사용할 수 있습니다.

### 주요 특징

- **기기 지원 전면 개편**: 공식 기기 사양 v2.33을 기준으로 다시 구현했습니다
- **로컬 Web API 추가**: 세 번째 연결 방식입니다
- **플랫폼 8개 추가**: `alarm_control_panel`, `button`, `event`, `lock`, `number`, `scene`, `select`, `siren`
- **클라우드 OpenAPI v1.40 지원**: 중동(`MIDEAST`) 서버 지역, `EpSetAttrs` / `EpGetAttrs`(`attrMetas`), `EpCmd` 선택적 `needDetailed` 응답, 클라우드 전용 `EpSetVar`, 클라우드 전용 읽기 전용 `EpConfigAgt`(허용된 9개 조회 동작)를 지원합니다
- **SPOT 적외선 및 냉난방 지원**: SPOT 적외선 리모컨 자동 검색과 `climate` 엔티티를 지원합니다
- **게이트웨이 상태 표시기**: `V_SI` 게이트웨이 상태 표시기를 지원합니다
- **양버전 `climate` API 호환**: Home Assistant 양버전의 `native_*` climate API를 지원합니다
- **명확한 오류**: 액션이 실패하면 오류가 발생하고, 로그인에 실패하면 서버가 알려 준 이유가 표시됩니다
- **더 안정적인 업데이트**: 연결이 자동으로 복구되고, 여러 허브가 서로 영향을 주지 않습니다

자세한 내용은 [CHANGELOG.md](../CHANGELOG.md)를 참조하세요.

---

## 설치

<img src="./assets/ko/installation.gif" alt="Marketplace(HACS)를 통한 설치" width="100%" />

### Marketplace(HACS)를 통한 설치

1. Home Assistant `2026.11+`에서 **설정 → 마켓플레이스**(Marketplace)(`2026.8–2026.10`에서는 **HACS**)를 열고 **LifeSmart IoT**를 검색한 뒤 저장소를 엽니다.
2. **설치**(HACS에서는 **다운로드**)를 클릭해 `v2027.01.3`을 설치합니다.
3. Home Assistant를 다시 시작합니다.
4. **설정 → 기기 및 서비스 → 통합 추가**(Add integration)에서 **LifeSmart IoT**를 검색합니다.

[![Marketplace에서 열기](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=MapleEve&repository=lifesmart-for-homeassistant&category=integration)
[![통합 추가](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=lifesmart_iot)

### `lifesmart`(`v2027.01.1` 이하)에서 마이그레이션

기존 HACS 통합과의 충돌을 피하기 위해 도메인이 `lifesmart`에서 `lifesmart_iot`(`custom_components/lifesmart_iot`)로 변경되었습니다.

1. `v2027.01.3`으로 업데이트한 뒤 Home Assistant를 재시작합니다.
2. 기존 `lifesmart` 항목을 삭제하고 **LifeSmart IoT**(`lifesmart_iot`)를 다시 추가합니다.
3. 자동화·스크립트의 액션 접두사를 `lifesmart.*`에서 `lifesmart_iot.*`로 변경합니다.

---

## 초기 설정

<img src="./assets/ko/initialization.gif" alt="초기 설정" width="100%" />

### 사전 요구사항

- **클라우드**: [LifeSmart 오픈 플랫폼](http://www.ilifesmart.com/open/login)에서 앱을 등록하고 App Key와 App Token을 받습니다. User ID는 LifeSmart 앱에서 확인할 수 있습니다.
- **로컬**: 허브의 IP 주소, 포트(기본값 `8888`), 사용자 이름과 비밀번호(기본값은 모두 `admin`)가 필요합니다.
- **로컬 Web**: 2025년 이후 버전의 게이트웨이가 필요합니다. 이 API는 기본적으로 꺼져 있으므로, 먼저 공식 앱으로 "enable WebAPI" QR 코드를 스캔하세요. 게이트웨이의 IP 주소, 포트(기본값 `8008`), 로컬 로그인 정보도 필요합니다.

### 설정 단계

설정 화면은 한국어를 포함한 7개 언어를 지원하며, 아래 항목명은 영어 화면 기준입니다.

#### 클라우드

1. **Cloud connection**을 선택합니다.
2. App Key, App Token, User ID를 입력하고 서버 지역과 인증 방법을 선택합니다.
3. 사용자 토큰(User Token) 또는 앱 비밀번호(App account password)를 입력합니다. 토큰은 자동으로 갱신됩니다.

#### 로컬

1. **Local connection**을 선택합니다.
2. 허브의 IP 주소, 포트, 사용자 이름, 비밀번호를 입력합니다.

#### 로컬 Web

1. **Local Web connection**을 선택합니다.
2. 네트워크에서 검색된 게이트웨이를 선택하거나 IP 주소를 입력한 다음, 포트, 사용자 이름, 비밀번호를 입력합니다.

나중에 로그인 정보를 바꾸려면 통합의 ⋮ 메뉴에서 **재구성**(Reconfigure)을 선택하세요. 기기를 제외하거나 리모컨을 추가하려면 **구성**(Configure, ⚙️)을 클릭하세요.

---

## 사용 방법

<img src="./assets/ko/usage.gif" alt="Home Assistant 서비스" width="100%" />

### Home Assistant 액션

이전 버전의 Home Assistant에서는 액션을 서비스라고 불렀습니다.

| 분류 | 개수 | 대표 액션 |
|------|------|---------|
| 기기 및 장면 | 19 | `trigger_scene`, `batch_set`, `get_device_attrs`, `add_device`, `ep_cmd`, `ep_set_var`, `query_hub_config` |
| 적외선 리모컨 | 14 | `send_ir_keys`, `send_ackeys`, `send_ir_codes`, `learn_ir_code` |
| ZigBee | 4 | `zigbee_set_command`, `zigbee_door_lock_command`, `zigbee_refresh_node_info` |
| LifeSmart 자동화 및 즐겨찾기 | 11 | `get_all_ais`, `create_ai`, `control_ai`, `get_all_favorites` |
| 보안 및 도어록 | 13 | `get_security_area`, `query_keypad_users`, `rf4ce_shutter_command`, `unlock_door` |
| 스위치 | 1 | `press_switch` |

- **액션 61개에는 `config_entry_id`가 필수입니다.** 어떤 LifeSmart 연결을 사용할지 지정합니다. **개발자 도구 → 액션**(Actions)에서 액션과 LifeSmart 항목을 선택하고 YAML 모드로 전환하면 확인할 수 있습니다.
- **예외는 `press_switch`뿐입니다.** 대신 스위치 엔티티를 지정합니다.
- **사용할 수 있는 액션은 연결 방식에 따라 다릅니다.** 세 방식 모두에서 5개(`trigger_scene`, `send_ir_keys`, `send_ackeys`, `send_ir_codes`, `press_switch`), 클라우드에서만 10개, 클라우드와 로컬 Web에서 16개(`set_device_attrs` 포함), 로컬 Web에서만 31개를 사용할 수 있습니다(총 62개). 지원하지 않는 연결에서 실행하면 오류가 발생합니다.
- **액션이 실패하면 스크립트가 중단됩니다.** 실패해도 되는 단계에는 `continue_on_error: true`를 추가하세요.
- **40개 민감 액션은 관리자 권한이 필요합니다.** 도어락/키패드, 보안 구역, 허브 관리 및 원시 명령 액션은 관리자 전용이며 응답에서 평문 키와 PIN을 제거합니다。

적외선 키 전송:

```yaml
action: lifesmart_iot.send_ir_keys
data:
  config_entry_id: "YOUR_CONFIG_ENTRY_ID" # 필수
  agt: "_xXXXXXXXXXXXXXXXXX"
  me: "sl_spot_xxxxxxxx"
  ai: "AI_IR_xxxx_xxxxxxxx"
  category: "tv"
  brand: "custom"
  keys: ["POWER"]
```

스위치를 1초 동안 켜기:

```yaml
action: lifesmart_iot.press_switch
target:
  entity_id: switch.your_switch
data:
  duration: 1000 # 밀리초, 생략 가능
```

문제가 있으면 [문제 해결 가이드(영문)](../troubleshooting.md)를 참조하세요.

---

## 지원 기기

<img src="./assets/ko/devices.gif" alt="지원 기기" width="100%" />

지원하는 기기 모델 158개(정적 121 + SUBLIME CoTP `V_COTP` 37)의 전체 목록입니다.

| 분류 | 개수 | 모델 |
|------|------|------|
| **스위치 및 디머** | 36 | SL_SW_RC, SL_SW_RC1/2/3, SL_SF_RC, SL_SW_IF1/2/3, SL_SF_IF1/2/3, SL_SW_CP1/2/3, SL_SW_FE1/2, SL_SW_ND1/2/3, SL_MC_ND1/2/3, SL_SW_NS1/2/3, SL_SW_BS1/2/3, SL_SW_MJ1/2/3, SL_SW_DM1, SL_SW_WW, SL_SPWM, SL_S, SL_P_SW |
| **SUBLIME CoTP(`V_COTP`)** | 37 | `SL_COLW` 하위 `V_COTP`: URA, SRA, URB, SRB, URC, SRC, URD, SRD, URE, SRE, URF, SRF, URG, SRG, UYA, SYA, UFA, UFB, UAU, UOA, ULA, UM1, US3, US6, UB4, US4, UD3, AA1, AA2, AM1, AB1, AB2, AB3, AB4, ABV, AC4, AC8, AL2, AL3, BC1, BY1, BY2, BY4, BE1, BE2 |
| **센서** | 19 | SL_SC_G, SL_SC_BG, SL_SC_GS, SL_SC_MHW, SL_SC_BM, SL_SC_CM, SL_BP_MZ, SL_P_RM, SL_SC_THL, SL_SC_BE, SL_SC_CA, SL_SC_CQ, SL_SC_CH, SL_SC_CP, SL_SC_CN, SL_SC_WA, SL_P_A, ELIQ_EM, V_DLT645_P |
| **냉난방 및 환기** | 13 | SL_NATURE, SL_FCU, V_AIR_P, SL_UACCB, SL_CP_AIR, SL_CP_DN, SL_DN, SL_CP_VL, V_T8600_P, SL_TR_ACIPM, V_FRESH_P, V_SZJSXR_P, OD_MFRESH_M8088 |
| **도어록** | 11 | SL_LK_LS, SL_LK_GTM, SL_LK_AG, SL_LK_SG, SL_LK_YL, SL_LK_SWIFTE, SL_LK_TY, SL_LK_DJ, SL_P_BDLK, OD_JIUWANLI_LOCK1, V_DUNJIA_P |
| **콘센트** | 10 | SL_OL, SL_OL_3C, SL_OL_DE, SL_OL_UK, SL_OL_UL, SL_OL_W, SL_OE_3C, SL_OE_DE, SL_OE_W, OD_WE_OT1 |
| **조명** | 8 | SL_LI_WW, SL_LI_RGBW, SL_CT_RGBW, SL_SC_RGB, OD_WE_QUAN, SL_LI_GD1, SL_LI_UG1, SL_LI_IR |
| **보안** | 7 | SL_DF_GG, SL_DF_MM, SL_DF_SR, SL_DF_BB, SL_DF_KP, V_SI, SL_ALM |
| **커튼 및 차고문** | 6 | SL_SW_WIN, SL_CN_IF, SL_CN_FE, SL_DOOYA, SL_P_V2, SL_ETDOOR |
| **버튼 및 장면 패널** | 3 | SL_SC_BB, SL_SC_BB_V2, SL_SW_NS6 |
| **SPOT 및 적외선** | 4 | MSL_IRCTL, OD_WE_IRCTL, SL_SPOT, SL_P_IR |
| **컨트롤러** | 4 | SL_P, SL_JEMA, V_485_P, SL_COLW |

- 버전이 붙은 모델명은 표에 따로 없으면 기본 모델로 처리합니다. 예를 들어 `SL_LK_YL_V1`은 표의 SL_LK_YL에 해당합니다.
- ZigBee 모델은 공식 명명 규칙에 따라 동적으로 인식하므로 표에 넣지 않았습니다.
- SUBLIME CoTP(`V_COTP`) 기기는 `modelKey` 37개를 기준으로 동적으로 인식합니다.
- 도어록은 잠금 엔티티가 아니라 센서와 이진 센서로 표시됩니다. 원격 잠금 해제는 로컬 Web 연결의 액션으로 할 수 있습니다.

**공식 사양 출처.** 이 통합의 모든 기기 매핑은 LifeSmart 공식 사양 문서를 근거로 합니다: *Smart Device Specification* v2.33(2025-09-15), *Cloud Platform OpenAPI* v1.40(2025-12-12), *Local Web API* v2.1 및 공식 부속 문서(DEFED, DEFED Keypad, 도어록, SPOT/IR), *ZigBee API*(클라우드 v2.4 / 로컬 v1.0). IO 이름, 값 인코딩, 명령 `type`은 해당 문서를 따르며 [`core/config/specs`](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart_iot/core/config/specs)에 절과 쪽수를 명시했습니다.

- **명령이 비어 있는 항목은 읽기 전용으로 제공.** 공식 문서에 쓰기 가능으로 표시되어 있으나 전송할 명령이 명시되지 않은 IO는 읽기 전용으로만 노출하며 아무 명령도 보내지 않습니다. 해당 항목은 `SL_P`/`SL_JEMA` `P1`, `OD_MFRESH_M8088` `RM`, `SL_CP_AIR` `P4`, `SL_CP_DN` `P2`, `SL_TR_ACIPM` `P3`입니다(`SL_P` `P2–P4`는 v2.33 p.62–63 주석 및 기존 릴레이 사용을 위해 쓰기 가능 유지).
- **부록에 이름만 있는 도어록.** `SL_LK_SWIFTE`, `OD_JIUWANLI_LOCK1`, `SL_P_BDLK`, `V_DUNJIA_P`는 부록에 이름만 있으며, 공용 도어록 표(§2.8.1)로 매핑된 엔티티는 읽기 전용입니다. 별도의 관리자 전용 로컬 Web 액션(`SL_LK_SWIFTE`용 `control_door_lock_swifte`, `unlock_door` 등)은 계속 사용할 수 있습니다.
- **사양 근거와 실기기 검증은 다름.** 목록에 있다는 것은 공식 문서와 자동화 테스트를 따른다는 의미이며, 실기기에서는 현재 허브 1대와 `SL_LK_YL_V1` 도어록 1대만 검증되었습니다([실제 기기 검증](#실제-기기-검증) 참조).

전체 정의는 [기기 사양](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart_iot/core/config/specs)을 참조하세요.

---

## 호환성 및 테스트

<img src="./assets/ko/compatibility.gif" alt="호환성 및 테스트" width="100%" />

### Home Assistant 버전 지원

| Home Assistant | Python | 테스트 결과 |
|----------------|--------|-----------|
| **2026.8.0**(최소 버전) | 3.14 | ✅ `14,688 passed / 0 failed` |
| **2026.10.4**(테스트 당시 최신 버전) | 3.14 | ✅ `14,688 passed / 0 failed` |

`v2027.01.3` CI 검증 결과입니다.

### 실제 기기 검증

실제 운영 중인 Home Assistant에서 검증한 것은 허브 1대와 `SL_LK_YL_V1` 도어록 1대뿐입니다. 나머지는 자동화 테스트만 거쳤으므로 여러분의 피드백이 필요합니다.

잘 되는 점과 안 되는 점을 [이슈](https://github.com/MapleEve/lifesmart-for-homeassistant/issues)로 알려 주세요. Home Assistant 버전, 연결 방식, 기기 모델, 진단 파일, 디버그 로그를 첨부해 주세요. 공개하기 전에 로그에서 App Key와 User ID를 삭제하세요. 두 파일 모두 허브 ID와 기기 ID는 그대로 남습니다.

### 코드 품질 기준

- **Black**: 한 줄 88자
- **Flake8**: 통합 코드에서 지적 사항 0건
- **CI**: 모든 Pull Request를 최소 버전과 최신 버전의 Home Assistant에서 테스트

---

## 개발 및 기여

<img src="./assets/ko/contributing.gif" alt="개발 및 기여" width="100%" />

### 개발 환경 설정

Python 3.14가 필요합니다.

```bash
git clone https://github.com/MapleEve/lifesmart-for-homeassistant.git
cd lifesmart-for-homeassistant

python3.14 -m venv .venv
source .venv/bin/activate
pip install "pytest-homeassistant-custom-component==0.13.354" "habluetooth<10"
pip install flake8 black
```

### 테스트

```bash
PYTHONPATH=. pytest -v custom_components/lifesmart_iot/tests/  # 테스트 실행
flake8 custom_components/lifesmart_iot                         # 린트
black custom_components/lifesmart_iot/                         # 코드 포맷
```

### 기여 가이드라인

- Black 포맷팅 준수(한 줄 88자)
- 새 기능에는 테스트 추가
- 사용자에게 영향을 주는 변경은 문서도 업데이트
- Conventional Commits 형식의 커밋 메시지 사용
- Pull Request에서 관련 이슈 참조

자세한 내용은 [PR 템플릿](../.github/PULL_REQUEST_TEMPLATE.md)을 참조하세요.

---

## 라이선스

[![FOSSA Status](https://app.fossa.com/api/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant.svg?type=large)](https://app.fossa.com/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant?ref=badge_large)
