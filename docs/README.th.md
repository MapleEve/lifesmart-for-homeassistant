<sub>🌐 <a href="../README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a> · <a href="README.ru.md">Русский</a> · <a href="README.ar.md">العربية</a> · <b>ไทย</b></sub>

<div align="center">

# อินทิเกรชัน LifeSmart IoT สำหรับ Home Assistant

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

<img src="./assets/th/hero.gif" alt="อินทิเกรชัน LifeSmart IoT สำหรับ Home Assistant" width="100%" />

<br>

เชื่อมต่ออุปกรณ์สมาร์ทโฮม LifeSmart เข้ากับ Home Assistant ผ่านคลาวด์หรือเครือข่ายภายในบ้าน<br>
รองรับ 3 รูปแบบการเชื่อมต่อ, 15 แพลตฟอร์ม, 62 แอ็กชัน และอุปกรณ์ 158 รุ่น (คงที่ 121 + SUBLIME CoTP 37 พร้อมจดจำ ZigBee แบบไดนามิก)<br>
ผ่านการทดสอบอัตโนมัติ 14,688 รายการบน Home Assistant 2026.8.0 และ 2026.10.4

<br>

[ภาพรวม](#ภาพรวม) · [คุณสมบัติเด่น](#คุณสมบัติเด่น) · [การติดตั้ง](#การติดตั้ง) · [การตั้งค่าเริ่มต้น](#การตั้งค่าเริ่มต้น) · [การใช้งาน](#การใช้งาน) · [อุปกรณ์ที่รองรับ](#อุปกรณ์ที่รองรับ) · [ความเข้ากันได้และการทดสอบ](#ความเข้ากันได้และการทดสอบ) · [การพัฒนาและการมีส่วนร่วม](#การพัฒนาและการมีส่วนร่วม)

</div>

---

## ภาพรวม

<img src="./assets/th/overview.gif" alt="ภาพรวมอินทิเกรชัน LifeSmart" width="100%" />

LifeSmart for Home Assistant ช่วยเชื่อมต่อฮับและอุปกรณ์ในระบบ LifeSmart เข้ากับ Home Assistant ระบบจะค้นหาอุปกรณ์ให้โดยอัตโนมัติ และรับการอัปเดตสถานะแบบเรียลไทม์จากฮับหรือคลาวด์ รองรับทั้งสวิตช์ ปลั๊กไฟ หลอดไฟ ผ้าม่าน เซนเซอร์ ระบบปรับอากาศ กลอนประตูดิจิทัล อุปกรณ์รักษาความปลอดภัย และรีโมต SPOT รวมถึงเรียกใช้ฟังก์ชันเพิ่มเติมของ LifeSmart ผ่านแอ็กชันของ Home Assistant ได้ โดยสามารถติดตั้งและอัปเดตผ่าน HACS

---

## คุณสมบัติเด่น

<img src="./assets/th/features.gif" alt="คุณสมบัติเด่น" width="100%" />

- **คลาวด์และเครือข่ายภายใน**: รองรับการเชื่อมต่อ 3 รูปแบบ ตามตารางด้านล่าง
- **15 แพลตฟอร์ม**: `alarm_control_panel`, `binary_sensor`, `button`, `climate`, `cover`, `event`, `light`, `lock`, `number`, `remote`, `scene`, `select`, `sensor`, `siren`, `switch` (ไม่รองรับกล้องและเครื่องทำน้ำอุ่น)
- **62 แอ็กชัน**: ครอบคลุมซีน รีโมตอินฟราเรดและแอร์ อุปกรณ์ ZigBee ระบบอัตโนมัติของ LifeSmart ระบบรักษาความปลอดภัย และกลอนประตู
- **อุปกรณ์ 158 รุ่น**: คงที่ 121 รุ่น (119 ใน 10 โมดูล + เอกสารเสริมทางการ 2) + SUBLIME CoTP (`V_COTP`) 37 `modelKey` พร้อมจดจำ ZigBee แบบไดนามิก
- **กู้คืนการเชื่อมต่ออัตโนมัติ**: เชื่อมต่อใหม่ได้เองเมื่อหลุด และซิงก์ข้อมูลทั้งหมดใหม่อัตโนมัติหลังกลับมาเชื่อมต่อได้
- **ซ่อนข้อมูลสำคัญอัตโนมัติ**: ปิดบังรหัสผ่านและโทเคนในล็อกและไฟล์วินิจฉัย
- **ตั้งค่าผ่านหน้า UI**: ไม่ต้องเขียน YAML รองรับหน้าจออินเทอร์เฟซ 7 ภาษา ได้แก่ อังกฤษ จีนตัวย่อ อาหรับ ไทย ญี่ปุ่น เกาหลี และรัสเซีย
- **ภูมิภาคเซิร์ฟเวอร์**: จีน อเมริกาเหนือ ยุโรป ญี่ปุ่น เอเชียแปซิฟิก ตะวันออกกลาง (`MIDEAST`) หรือเลือกอัตโนมัติ

### ประเภทการเชื่อมต่อ

| ประเภท | วิธีการเชื่อมต่อ | สิ่งที่ต้องใช้ |
|--------|------------------|----------------|
| **Cloud** | LifeSmart OpenAPI พร้อมรับข้อมูลแบบพุชผ่าน WebSocket | App Key, App Token, User ID และ User Token หรือรหัสผ่านแอป |
| **Local** | พอร์ต TCP `8888` บนฮับ | หมายเลข IP ของฮับ และชื่อผู้ใช้/รหัสผ่านภายใน |
| **Local Web** | พอร์ต HTTP `8008` บนฮับ พร้อมรับข้อมูลแบบพุชผ่าน TCP `8083` | เกตเวย์รุ่นปี 2025 ขึ้นไปที่เปิดใช้งาน WebAPI แล้ว และชื่อผู้ใช้/รหัสผ่านภายใน |

การเชื่อมต่อแบบ Local Web ยังเพิ่มการรองรับแผงควบคุมความปลอดภัย แป้นกดรหัส ประตูม้วน RF4CE และการจัดการกลอนประตูอีกด้วย

### จุดเด่นหลัก

- **ออกแบบการรองรับอุปกรณ์ใหม่ทั้งหมด** อิงตามเอกสารข้อมูลจำเพาะอุปกรณ์อย่างเป็นทางการ v2.33 รวม 158 รุ่น (คงที่ 121 + `V_COTP` ไดนามิก 37) พร้อมรองรับ ZigBee แบบไดนามิก
- **เพิ่ม Local Web API** เป็นช่องทางการเชื่อมต่อแบบที่ 3
- **เพิ่ม 8 แพลตฟอร์มใหม่**: `alarm_control_panel`, `button`, `event`, `lock`, `number`, `scene`, `select`, `siren`
- **รองรับ Cloud OpenAPI v1.40**: เพิ่มภูมิภาคตะวันออกกลาง (`MIDEAST`), `EpSetAttrs` / `EpGetAttrs` (`attrMetas`), การตอบกลับแบบละเอียด `EpCmd` (`needDetailed`), `EpSetVar` เฉพาะ Cloud และ `EpConfigAgt` แบบอ่านอย่างเดียวเฉพาะ Cloud (9 คำสั่งที่อนุญาต)
- **ค้นหารีโมตอินฟราเรด SPOT อัตโนมัติและเอนทิตีเครื่องปรับอากาศ**: ค้นหารีโมต IR บนฮับให้โดยอัตโนมัติ และสร้างเอนทิตี `climate` สำหรับเครื่องปรับอากาศแบบรายงานสถานะ
- **ตัวบ่งชี้สถานะเกตเวย์ `V_SI`**: เพิ่มเอนทิตีวินิจฉัยแบบอ่านอย่างเดียวตามสเปก DEFED อย่างเป็นทางการ
- **รองรับ API อุณหภูมิ `native_*` ของเครื่องปรับอากาศแบบสองเวอร์ชัน HA**: ใช้พร็อพเพอร์ตี้อุณหภูมิ `native_*` ตามเวอร์ชัน Home Assistant เพื่อความเข้ากันได้ต่อเนื่องระหว่างรุ่น
- **ข้อผิดพลาดที่ชัดเจนขึ้น**: เมื่อแอ็กชันทำงานล้มเหลวจะแจ้งข้อผิดพลาด และการเข้าสู่ระบบไม่สำเร็จจะแสดงสาเหตุที่ได้รับจากเซิร์ฟเวอร์
- **การอัปเดตที่เสถียรกว่าเดิม**: การเชื่อมต่อกู้คืนได้เอง และการทำงานของแต่ละฮับแยกจากกันโดยไม่รบกวนกัน

ดูรายละเอียดเพิ่มเติมได้ที่ [CHANGELOG.md](../CHANGELOG.md)

---

## การติดตั้ง

<img src="./assets/th/installation.gif" alt="การติดตั้งผ่าน Marketplace (HACS)" width="100%" />

### ติดตั้งผ่าน Marketplace (HACS)

1. เปิด **Settings → Marketplace** ใน Home Assistant `2026.11+` (หรือเปิด **HACS** บน `2026.8–2026.10`) ค้นหา **LifeSmart IoT** แล้วเปิดหน้ารีโพสิทอรี
2. คลิก **Install** (หรือ **Download** ใน HACS) เพื่อติดตั้ง `v2027.01.3`
3. รีสตาร์ท Home Assistant
4. ไปที่ **Settings → Devices & services → Add integration** แล้วค้นหา **LifeSmart IoT**

[![เปิดใน Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=MapleEve&repository=lifesmart-for-homeassistant&category=integration)
[![เพิ่มอินทิเกรชัน](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=lifesmart_iot)

### การย้ายจาก `lifesmart` (`v2027.01.1` และก่อนหน้า)

เพื่อหลีกเลี่ยงการชนกับอินทิเกรชันที่มีอยู่ใน HACS โดเมนถูกเปลี่ยนจาก `lifesmart` เป็น `lifesmart_iot` (`custom_components/lifesmart_iot`)

1. อัปเดตเป็น `v2027.01.3` แล้วรีสตาร์ท Home Assistant
2. ลบรายการ `lifesmart` เดิม แล้วเพิ่ม **LifeSmart IoT** (`lifesmart_iot`) ใหม่อีกครั้ง
3. เปลี่ยนคำนำหน้าแอ็กชันในออโตเมชัน/สคริปต์จาก `lifesmart.*` เป็น `lifesmart_iot.*`

---

## การตั้งค่าเริ่มต้น

<img src="./assets/th/initialization.gif" alt="การตั้งค่าเริ่มต้น" width="100%" />

### สิ่งที่ต้องเตรียม

- **Cloud**: ลงทะเบียนแอปบน [LifeSmart Open Platform](http://www.ilifesmart.com/open/login) เพื่อรับ App Key และ App Token โดยสามารถดู User ID ได้จากแอปมือถือ LifeSmart
- **Local**: ต้องทราบหมายเลข IP ของฮับ พอร์ต (ค่าเริ่มต้น `8888`) ชื่อผู้ใช้ และรหัสผ่าน (ค่าเริ่มต้นคือ `admin` ทั้งคู่)
- **Local Web**: ต้องใช้เกตเวย์รุ่นปี 2025 ขึ้นไป โดยค่าเริ่มต้นจะปิด WebAPI ไว้ ให้ใช้แอป LifeSmart อย่างเป็นทางการสแกนคิวอาร์โค้ด "เปิดใช้งาน WebAPI" ก่อน พร้อมเตรียมหมายเลข IP ของเกตเวย์ พอร์ต (ค่าเริ่มต้น `8008`) และชื่อผู้ใช้/รหัสผ่านภายใน

### ขั้นตอนการตั้งค่า

#### Cloud

1. เลือก **Cloud connection**
2. กรอก App Key, App Token และ User ID จากนั้นเลือกภูมิภาคเซิร์ฟเวอร์และวิธีการยืนยันตัวตน
3. กรอก User Token หรือรหัสผ่านบัญชีแอป อินทิเกรชันจะต่ออายุโทเคนให้โดยอัตโนมัติ

#### Local

1. เลือก **Local connection**
2. กรอกหมายเลข IP ของฮับ พอร์ต ชื่อผู้ใช้ และรหัสผ่าน

#### Local Web

1. เลือก **Local Web connection**
2. เลือกเกตเวย์ที่ค้นพบบนเครือข่ายหรือกรอกหมายเลข IP ด้วยตนเอง จากนั้นระบุพอร์ต ชื่อผู้ใช้ และรหัสผ่าน

หากต้องการแก้ไขข้อมูลเข้าสู่ระบบในภายหลัง ให้เลือก **Reconfigure** จากเมนู ⋮ ของอินทิเกรชัน และหากต้องการยกเว้นอุปกรณ์หรือเพิ่มรีโมต ให้คลิก **Configure** (⚙️)

---

## การใช้งาน

<img src="./assets/th/usage.gif" alt="แอ็กชันใน Home Assistant" width="100%" />

### แอ็กชันใน Home Assistant

ใน Home Assistant เวอร์ชันก่อนหน้า แอ็กชัน (Actions) จะเรียกว่าเซอร์วิส (Services)

| หมวดหมู่ | จำนวน | ตัวอย่างแอ็กชัน |
|----------|-------|-----------------|
| อุปกรณ์และซีน | 19 | `trigger_scene`, `batch_set`, `get_device_attrs`, `add_device`, `ep_cmd`, `ep_set_var`, `query_hub_config` |
| รีโมตอินฟราเรด | 14 | `send_ir_keys`, `send_ackeys`, `send_ir_codes`, `learn_ir_code` |
| ZigBee | 4 | `zigbee_set_command`, `zigbee_door_lock_command`, `zigbee_refresh_node_info` |
| ระบบอัตโนมัติและรายการโปรดของ LifeSmart | 11 | `get_all_ais`, `create_ai`, `control_ai`, `get_all_favorites` |
| ระบบรักษาความปลอดภัยและกลอนประตู | 13 | `get_security_area`, `query_keypad_users`, `rf4ce_shutter_command`, `unlock_door` |
| สวิตช์ | 1 | `press_switch` |

- **61 แอ็กชันต้องระบุ `config_entry_id`** เพื่อเลือกว่าจะส่งคำสั่งผ่านการเชื่อมต่อ LifeSmart รายการใด วิธีดูค่านี้ให้เปิด **Developer tools → Actions** เลือกแอ็กชันและรายการ LifeSmart ของคุณ แล้วสลับเป็นโหมด YAML
- **`press_switch` เป็นข้อยกเว้นเพียงตัวเดียว** โดยสามารถเลือกเป้าหมายเป็นเอนทิตีสวิตช์ได้โดยตรง
- **แอ็กชันที่ใช้ได้ขึ้นอยู่กับประเภทการเชื่อมต่อ**: 5 แอ็กชันใช้ได้ทั้งสามรูปแบบ (`trigger_scene`, `send_ir_keys`, `send_ackeys`, `send_ir_codes`, `press_switch`), 10 แอ็กชันใช้ได้เฉพาะ Cloud, 16 แอ็กชันใช้ได้ทั้ง Cloud และ Local Web และ 31 แอ็กชันใช้ได้เฉพาะ Local Web (รวม 62 แอ็กชัน) หากเรียกใช้แอ็กชันที่การเชื่อมต่อนั้นไม่รองรับ ระบบจะคืนค่าข้อผิดพลาด
- **หากแอ็กชันล้มเหลว สคริปต์จะหยุดทำงาน** สำหรับขั้นตอนที่ยอมให้ล้มเหลวได้ให้เพิ่ม `continue_on_error: true`
- **40 แอ็กชันที่อ่อนไหวต้องใช้สิทธิ์ผู้ดูแลระบบ** แอ็กชันกลอนประตู/แป้นพิมพ์ พื้นที่ความปลอดภัย การจัดการฮับ และคำสั่งดิบจำกัดเฉพาะผู้ดูแลระบบ และจะตัดคีย์/PIN แบบข้อความธรรมดาออกจากผลลัพธ์

ส่งปุ่มกดอินฟราเรด:

```yaml
action: lifesmart_iot.send_ir_keys
data:
  config_entry_id: "YOUR_CONFIG_ENTRY_ID" # จำเป็น
  agt: "_xXXXXXXXXXXXXXXXXX"
  me: "sl_spot_xxxxxxxx"
  ai: "AI_IR_xxxx_xxxxxxxx"
  category: "tv"
  brand: "custom"
  keys: ["POWER"]
```

กดสวิตช์ค้างไว้ 1 วินาที:

```yaml
action: lifesmart_iot.press_switch
target:
  entity_id: switch.your_switch
data:
  duration: 1000 # มิลลิวินาที (ไม่ระบุก็ได้)
```

พบปัญหาการใช้งานใช่หรือไม่ โปรดดู[คู่มือการแก้ไขปัญหา](../troubleshooting.md)

---

## อุปกรณ์ที่รองรับ

<img src="./assets/th/devices.gif" alt="อุปกรณ์ที่รองรับ" width="100%" />

อุปกรณ์ทั้งหมด 158 รุ่น (คงที่ 121 + SUBLIME CoTP `V_COTP` 37):

| หมวดหมู่ | จำนวน | รุ่น |
|------|------|------|
| **สวิตช์และหรี่ไฟ** | 36 | SL_SW_RC, SL_SW_RC1/2/3, SL_SF_RC, SL_SW_IF1/2/3, SL_SF_IF1/2/3, SL_SW_CP1/2/3, SL_SW_FE1/2, SL_SW_ND1/2/3, SL_MC_ND1/2/3, SL_SW_NS1/2/3, SL_SW_BS1/2/3, SL_SW_MJ1/2/3, SL_SW_DM1, SL_SW_WW, SL_SPWM, SL_S, SL_P_SW |
| **SUBLIME CoTP (`V_COTP`)** | 37 | `V_COTP` ภายใต้ `SL_COLW`: URA, SRA, URB, SRB, URC, SRC, URD, SRD, URE, SRE, URF, SRF, URG, SRG, UYA, SYA, UFA, UFB, UAU, UOA, ULA, UM1, US3, US6, UB4, US4, UD3, AA1, AA2, AM1, AB1, AB2, AB3, AB4, ABV, AC4, AC8, AL2, AL3, BC1, BY1, BY2, BY4, BE1, BE2 |
| **เซนเซอร์** | 19 | SL_SC_G, SL_SC_BG, SL_SC_GS, SL_SC_MHW, SL_SC_BM, SL_SC_CM, SL_BP_MZ, SL_P_RM, SL_SC_THL, SL_SC_BE, SL_SC_CA, SL_SC_CQ, SL_SC_CH, SL_SC_CP, SL_SC_CN, SL_SC_WA, SL_P_A, ELIQ_EM, V_DLT645_P |
| **เครื่องปรับอากาศและคุณภาพอากาศ** | 13 | SL_NATURE, SL_FCU, V_AIR_P, SL_UACCB, SL_CP_AIR, SL_CP_DN, SL_DN, SL_CP_VL, V_T8600_P, SL_TR_ACIPM, V_FRESH_P, V_SZJSXR_P, OD_MFRESH_M8088 |
| **กลอนประตู** | 11 | SL_LK_LS, SL_LK_GTM, SL_LK_AG, SL_LK_SG, SL_LK_YL, SL_LK_SWIFTE, SL_LK_TY, SL_LK_DJ, SL_P_BDLK, OD_JIUWANLI_LOCK1, V_DUNJIA_P |
| **ปลั๊กไฟ** | 10 | SL_OL, SL_OL_3C, SL_OL_DE, SL_OL_UK, SL_OL_UL, SL_OL_W, SL_OE_3C, SL_OE_DE, SL_OE_W, OD_WE_OT1 |
| **หลอดไฟ** | 8 | SL_LI_WW, SL_LI_RGBW, SL_CT_RGBW, SL_SC_RGB, OD_WE_QUAN, SL_LI_GD1, SL_LI_UG1, SL_LI_IR |
| **ความปลอดภัย** | 7 | SL_DF_GG, SL_DF_MM, SL_DF_SR, SL_DF_BB, SL_DF_KP, V_SI, SL_ALM |
| **ผ้าม่านและประตูโรงรถ** | 6 | SL_SW_WIN, SL_CN_IF, SL_CN_FE, SL_DOOYA, SL_P_V2, SL_ETDOOR |
| **ปุ่มกดและแผงซีน** | 3 | SL_SC_BB, SL_SC_BB_V2, SL_SW_NS6 |
| **SPOT และรีโมต IR** | 4 | MSL_IRCTL, OD_WE_IRCTL, SL_SPOT, SL_P_IR |
| **คอนโทรลเลอร์** | 4 | SL_P, SL_JEMA, V_485_P, SL_COLW |

- รหัสรุ่นที่มีส่วนต่อท้ายเวอร์ชันจะใช้การกำหนดค่าของรุ่นหลัก หากไม่ได้ระบุแยกไว้ในตาราง เช่น `SL_LK_YL_V1` จะอ้างอิงจาก SL_LK_YL
- รุ่น ZigBee จะถูกจดจำแบบไดนามิกตามกฎการตั้งชื่ออย่างเป็นทางการ จึงไม่ได้แสดงรายชื่อไว้ในตารางนี้
- อุปกรณ์ SUBLIME CoTP (`V_COTP`) จะถูกจดจำแบบไดนามิกตาม `modelKey` ทั้ง 37 รายการ จึงไม่ได้แสดงแยกทีละรายการไว้ในตารางนี้
- กลอนประตูจะแสดงเป็นเอนทิตีเซนเซอร์และไบนารีเซนเซอร์ ไม่ใช่เอนทิตี `lock` ส่วนการปลดล็อกจากระยะไกลสามารถสั่งผ่านแอ็กชันเมื่อเชื่อมต่อแบบ Local Web

**แหล่งที่มาของข้อกำหนดอย่างเป็นทางการ** การจับคู่อุปกรณ์ทั้งหมดอ้างอิงเอกสารทางการของ LifeSmart ได้แก่ *Smart Device Specification* v2.33 (2025-09-15), *Cloud Platform OpenAPI* v1.40 (2025-12-12), *Local Web API* v2.1 และเอกสารภาคผนวกทางการ (DEFED, DEFED Keypad, Door Lock, SPOT/IR) รวมถึง *ZigBee API* (Cloud v2.4 / Local v1.0) ชื่อ IO การเข้ารหัสค่า และ `type` ของคำสั่งอ้างอิงตามเอกสารเหล่านี้และระบุหัวข้อ/หน้าไว้ใน [`core/config/specs`](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart_iot/core/config/specs)

- **อ่านอย่างเดียวเมื่อเอกสารไม่ระบุคำสั่ง** หากเอกสารทางการระบุว่า IO เขียนได้แต่ไม่ระบุคำสั่งที่ต้องส่ง อินทิเกรชันจะเปิดเผยเป็นอ่านอย่างเดียวและไม่ส่งคำสั่งใด ๆ ได้แก่ `SL_P`/`SL_JEMA` `P1`, `OD_MFRESH_M8088` `RM`, `SL_CP_AIR` `P4`, `SL_CP_DN` `P2` และ `SL_TR_ACIPM` `P3` (`SL_P` `P2–P4` ยังคงเขียนได้ตามหมายเหตุ v2.33 หน้า 62–63 และการใช้งานรีเลย์เดิม)
- **กลอนประตูที่มีเฉพาะชื่อในภาคผนวก** `SL_LK_SWIFTE`, `OD_JIUWANLI_LOCK1`, `SL_P_BDLK` และ `V_DUNJIA_P` ปรากฏเพียงชื่อในภาคผนวก เอนทิตีที่แมปจากตารางกลอนประตูทั่วไป (§2.8.1) เป็นแบบอ่านอย่างเดียว ส่วนแอ็กชัน Local Web สำหรับผู้ดูแลระบบที่แยกต่างหาก (เช่น `control_door_lock_swifte` สำหรับ `SL_LK_SWIFTE` และ `unlock_door`) ยังคงใช้งานได้
- **อิงเอกสาร ≠ ทดสอบบนฮาร์ดแวร์จริง** รายการนี้หมายถึงการจับคู่ตรงตามเอกสารทางการและผ่านการทดสอบอัตโนมัติ บนฮาร์ดแวร์จริงเพิ่งตรวจสอบเฉพาะฮับ 1 เครื่องและกลอนประตู `SL_LK_YL_V1` 1 เครื่อง (ดู[การทดสอบบนฮาร์ดแวร์จริง](#การทดสอบบนฮาร์ดแวร์จริง))

ดูคำนิยามทั้งหมดได้ที่[ข้อกำหนดอุปกรณ์](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart_iot/core/config/specs)

---

## ความเข้ากันได้และการทดสอบ

<img src="./assets/th/compatibility.gif" alt="ความเข้ากันได้และการทดสอบ" width="100%" />

### เวอร์ชัน Home Assistant ที่รองรับ

| Home Assistant | Python | ผลการทดสอบ |
|----------------|--------|------------|
| **2026.8.0** (ขั้นต่ำ) | 3.14 | ✅ `14,688 passed / 0 failed` |
| **2026.10.4** (ล่าสุดขณะทดสอบ) | 3.14 | ✅ `14,688 passed / 0 failed` |

ตรวจสอบแล้วบน CI ของ `v2027.01.3` ทั้งสองสายเวอร์ชันของ Home Assistant

### การทดสอบบนฮาร์ดแวร์จริง

ปัจจุบันมีการตรวจสอบบน Home Assistant ที่ใช้งานจริงแล้ว 1 ฮับ และกลอนประตู `SL_LK_YL_V1` จำนวน 1 เครื่อง อุปกรณ์รุ่นอื่นและรูปแบบการเชื่อมต่ออื่นครอบคลุมด้วยการทดสอบอัตโนมัติเท่านั้น ดังนั้นข้อเสนอแนะของคุณจึงมีความสำคัญมาก

โปรด[เปิด issue](https://github.com/MapleEve/lifesmart-for-homeassistant/issues) เพื่อแจ้งว่ารุ่นใดใช้งานได้หรือพบปัญหาอะไร โดยแนบเวอร์ชัน Home Assistant ประเภทการเชื่อมต่อ รุ่นอุปกรณ์ ไฟล์วินิจฉัย และล็อกแบบ debug ก่อนแชร์ไฟล์กรุณาลบ App Key และ User ID ออกจากล็อกก่อน และโปรดทราบว่าไฟล์ทั้งสองยังคงเก็บ ID ของฮับและอุปกรณ์ไว้

### มาตรฐานคุณภาพโค้ด

- **Black**: ความยาวบรรทัด 88 ตัวอักษร
- **Flake8**: ไม่มีคำเตือนหรือข้อผิดพลาดในโค้ดอินทิเกรชัน
- **CI**: ทุก Pull Request จะถูกทดสอบบน Home Assistant ทั้งเวอร์ชันขั้นต่ำและเวอร์ชันล่าสุด

---

## การพัฒนาและการมีส่วนร่วม

<img src="./assets/th/contributing.gif" alt="การพัฒนาและการมีส่วนร่วม" width="100%" />

### การตั้งค่าสภาพแวดล้อมพัฒนา

ต้องใช้ Python 3.14

```bash
git clone https://github.com/MapleEve/lifesmart-for-homeassistant.git
cd lifesmart-for-homeassistant

python3.14 -m venv .venv
source .venv/bin/activate
pip install "pytest-homeassistant-custom-component==0.13.354" "habluetooth<10"
pip install flake8 black
```

### การรันทดสอบ

```bash
PYTHONPATH=. pytest -v custom_components/lifesmart_iot/tests/  # รันชุดทดสอบ
flake8 custom_components/lifesmart_iot                         # ตรวจสอบโค้ด
black custom_components/lifesmart_iot/                         # จัดรูปแบบโค้ด
```

### แนวทางการมีส่วนร่วม

- จัดรูปแบบโค้ดตามมาตรฐาน Black โดยจำกัดความยาวบรรทัดที่ 88 ตัวอักษร
- เพิ่มชุดทดสอบสำหรับฟีเจอร์ใหม่
- อัปเดตเอกสารสำหรับการเปลี่ยนแปลงที่มีผลต่อผู้ใช้
- ใช้รูปแบบข้อความคอมมิตแบบ Conventional Commits
- อ้างอิง issue ที่เกี่ยวข้องใน Pull Request

ดูรายละเอียดเพิ่มเติมได้ที่ [แม่แบบ PR](../.github/PULL_REQUEST_TEMPLATE.md)

---

## สัญญาอนุญาต

[![FOSSA Status](https://app.fossa.com/api/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant.svg?type=large)](https://app.fossa.com/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant?ref=badge_large)
