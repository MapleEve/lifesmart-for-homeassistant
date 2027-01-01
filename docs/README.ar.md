<sub>🌐 <a href="../README.md">English</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a> · <a href="README.ru.md">Русский</a> · <b>العربية</b> · <a href="README.th.md">ไทย</a></sub>

<div align="center">

# تكامل LifeSmart IoT لمنصة Home Assistant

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

<img src="./assets/ar/hero.gif" alt="تكامل LifeSmart IoT لمنصة Home Assistant" width="100%" />

<br>

اربط أجهزة LifeSmart للمنزل الذكي بمنصة Home Assistant عبر السحابة أو شبكتك المحلية.<br>
3 أنواع للاتصال، و15 منصة، و62 إجراءً، و158 طرازًا من الأجهزة (121 ثابتًا + 37 SUBLIME CoTP، بالإضافة إلى ZigBee الديناميكي).<br>
اجتياز 14,688 اختبارًا مؤتمتًا على Home Assistant 2026.8.0 و2026.10.4.

<br>

[نظرة عامة](#نظرة-عامة) · [الميزات](#الميزات) · [التثبيت](#التثبيت) · [الإعداد الأولي](#الإعداد-الأولي) · [الاستخدام](#الاستخدام) · [الأجهزة المدعومة](#الأجهزة-المدعومة) · [التوافق والاختبارات](#التوافق-والاختبارات) · [التطوير والمساهمة](#التطوير-والمساهمة)

</div>

---

## نظرة عامة

<img src="./assets/ar/overview.gif" alt="نظرة عامة على تكامل LifeSmart" width="100%" />

يربط تكامل LifeSmart لمنصة Home Assistant مراكز LifeSmart وأجهزتها بمنصة Home Assistant. تُكتشف الأجهزة تلقائيًا، وتُدفع تحديثات الحالة فورًا من المركز أو من السحابة. يشمل الدعم المفاتيح، والمقابس، والإضاءة، والستائر، والمستشعرات، وأنظمة التكييف والتدفئة، وأقفال الأبواب، وأجهزة الأمان، وأجهزة التحكم عن بُعد SPOT، كما تتيح لك إجراءات Home Assistant الوصول إلى المزيد من وظائف LifeSmart. يمكنك التثبيت والتحديث عبر HACS.

---

## الميزات

<img src="./assets/ar/features.gif" alt="الميزات" width="100%" />

- **السحابة والمحلي**: 3 أنواع للاتصال، موضحة في الجدول أدناه
- **15 منصة**: `alarm_control_panel`، `binary_sensor`، `button`، `climate`، `cover`، `event`، `light`، `lock`، `number`، `remote`، `scene`، `select`، `sensor`، `siren`، `switch`. الكاميرات وسخانات المياه غير مدعومة
- **62 إجراءً**: المشاهد، وأجهزة التحكم بالأشعة تحت الحمراء والمكيفات، وZigBee، وأتمتة LifeSmart، والأمان، وأقفال الأبواب
- **158 طرازًا من الأجهزة**: 121 ثابتًا (119 في 10 وحدات + 2 من الملاحق الرسمية) + 37 SUBLIME CoTP (`V_COTP` `modelKey`)، بالإضافة إلى ZigBee الديناميكي
- **الاستعادة التلقائية**: يعيد الاتصال تلقائيًا عند الانقطاع ثم يجري مزامنة كاملة
- **إخفاء بيانات الاعتماد**: تُحجب كلمات المرور والرموز في السجلات وملفات التشخيص
- **الإعداد عبر الواجهة**: لا حاجة إلى كتابة YAML. تدعم الواجهة 7 لغات (الإنجليزية، والصينية المبسطة، والعربية، والتايلاندية، واليابانية، والكورية، والروسية)
- **مناطق الخوادم**: الصين، أمريكا الشمالية، أوروبا، اليابان، آسيا والمحيط الهادئ، الشرق الأوسط (`MIDEAST`)، أو الاختيار التلقائي

### أنواع الاتصال

| النوع | آلية الاتصال | ما تحتاج إليه |
|-------|--------------|---------------|
| **اتصال سحابي (Cloud)** | LifeSmart OpenAPI مع دفع فوري عبر WebSocket | App Key وApp Token وUser ID، ورمز مستخدم (User Token) أو كلمة مرور حساب التطبيق |
| **اتصال محلي (Local)** | TCP على المنفذ `8888` في المركز | عنوان IP للمركز وبيانات تسجيل الدخول المحلية |
| **اتصال Web محلي (Local Web)** | HTTP على المنفذ `8008` مع دفع فوري عبر TCP `8083` | إصدار بوابة من عام 2025 فما بعد مع تفعيل WebAPI، وبيانات تسجيل الدخول المحلية |

يضيف اتصال Web المحلي أيضًا لوحات الأمان، ولوحات المفاتيح، وأبواب RF4CE الدوارة، وإدارة أقفال الأبواب.

### أبرز المزايا

- **إعادة بناء دعم الأجهزة**: وفق مواصفات الأجهزة الرسمية v2.33، بإجمالي 158 طرازًا (121 ثابتًا تشمل `SL_COLW` + 37 `V_COTP` ديناميكيًا) مع ZigBee الديناميكي
- **واجهة Web المحلية (Local Web API)**: كنوع اتصال ثالث
- **8 منصات جديدة**: `alarm_control_panel`، `button`، `event`، `lock`، `number`، `scene`، `select`، `siren`
- **تحديث السحابة OpenAPI v1.40**: إضافة منطقة الشرق الأوسط (`MIDEAST`)، ودعم `EpSetAttrs` و`EpGetAttrs` (`attrMetas`)، واستجابة `EpCmd` الاختيارية (`needDetailed`)، و`EpSetVar` السحابي فقط، و`EpConfigAgt` السحابي للقراءة فقط (9 إجراءات استعلام مسموح بها)
- **الاكتشاف التلقائي لأجهزة SPOT IR وكيانات التكييف (`climate`)**: اكتشاف تلقائي لأجهزة التحكم بالأشعة تحت الحمراء وإنشاء كيانات التحكم والتكييف المقابلة
- **مؤشر حالة البوابة `V_SI`**: عرض مؤشرات حالة بوابة LifeSmart
- **دعم ثنائي الإصدار لواجهة مناخ Home Assistant (`native_*`)**: توافق كامل مع واجهة برمجة `climate` عبر إصدارات Home Assistant المدعومة
- **رسائل خطأ واضحة**: يُطلق الإجراء الفاشل خطأً صريحًا، ويعرض تسجيل الدخول الفاشل السبب الوارد من الخادم
- **تحديثات أكثر استقرارًا**: تستعيد الاتصالات عافيتها تلقائيًا، ولا يؤثر أي مركز على المراكز الأخرى

للاطلاع على التفاصيل، راجع [CHANGELOG.md](../CHANGELOG.md).

---

## التثبيت

<img src="./assets/ar/installation.gif" alt="التثبيت عبر Marketplace (HACS)" width="100%" />

### التثبيت عبر Marketplace (HACS)

1. افتح **الإعدادات → Marketplace** (Settings → Marketplace) في Home Assistant `2026.11+` (أو افتح **HACS** في `2026.8–2026.10`)، وابحث عن **LifeSmart IoT**، ثم افتح المستودع.
2. انقر على **تثبيت** (**Install**؛ أو **Download** في HACS) لتثبيت `v2027.01.3`.
3. أعد تشغيل Home Assistant.
4. انتقل إلى **الإعدادات → الأجهزة والخدمات → إضافة تكامل** (**Settings → Devices & services → Add integration**) وابحث عن **LifeSmart IoT**.

[![فتح في Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=MapleEve&repository=lifesmart-for-homeassistant&category=integration)
[![إضافة تكامل](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start?domain=lifesmart_iot)

### الترحيل من `lifesmart` (`v2027.01.1` والأقدم)

لتفادي التعارض مع تكامل آخر موجود في HACS، تم تغيير النطاق من `lifesmart` إلى `lifesmart_iot` (`custom_components/lifesmart_iot`).

1. حدّث إلى `v2027.01.3` وأعد تشغيل Home Assistant.
2. احذف إدخال `lifesmart` القديم ثم أضف **LifeSmart IoT** (`lifesmart_iot`) مجددًا.
3. حدّث بادئة الإجراءات في الأتمتة والسكربتات من `lifesmart.*` إلى `lifesmart_iot.*`.

---

## الإعداد الأولي

<img src="./assets/ar/initialization.gif" alt="الإعداد الأولي والتهيئة" width="100%" />

### المتطلبات المسبقة

- **الاتصال السحابي**: سجّل تطبيقًا في [منصة LifeSmart المفتوحة](http://www.ilifesmart.com/open/login) للحصول على App Key وApp Token. يمكنك العثور على User ID داخل تطبيق LifeSmart على الهاتف.
- **الاتصال المحلي**: تحتاج إلى عنوان IP للمركز، والمنفذ (الافتراضي `8888`)، واسم المستخدم وكلمة المرور المحليين (الافتراضي لكليهما `admin`).
- **اتصال Web المحلي**: تحتاج إلى إصدار بوابة من عام 2025 فما بعد. تكون الواجهة معطّلة افتراضيًا، لذا امسح أولًا رمز الاستجابة السريعة «تفعيل WebAPI» عبر التطبيق الرسمي. وتحتاج أيضًا إلى عنوان IP للبوابة، والمنفذ (الافتراضي `8008`)، وبيانات تسجيل الدخول المحلية.

### خطوات الإعداد

#### اتصال سحابي

1. اختر **اتصال سحابي**.
2. أدخل App Key وApp Token وUser ID، ثم اختر منطقة الخادم (بما في ذلك الشرق الأوسط `MIDEAST` أو التلقائي) وطريقة المصادقة.
3. أدخل رمز المستخدم (User Token) أو كلمة مرور حساب التطبيق. يجدد التكامل الرمز تلقائيًا.

#### اتصال محلي

1. اختر **اتصال محلي**.
2. أدخل عنوان IP للمركز والمنفذ واسم المستخدم وكلمة المرور.

#### اتصال Web محلي

1. اختر **اتصال Web محلي**.
2. اختر إحدى البوابات المكتشفة على شبكتك أو أدخل عنوان IP يدويًا، ثم أدخل المنفذ واسم المستخدم وكلمة المرور.

لتغيير بيانات تسجيل الدخول لاحقًا، اختر **إعادة التكوين** (**Reconfigure**) من قائمة ⋮ الخاصة بالتكامل. ولاستبعاد الأجهزة أو إضافة أجهزة تحكم عن بُعد، انقر على **تكوين** (**Configure** ⚙️).

---

## الاستخدام

<img src="./assets/ar/usage.gif" alt="إجراءات Home Assistant" width="100%" />

### إجراءات Home Assistant

كانت الإجراءات (Actions) تُسمّى «الخدمات» (Services) في الإصدارات الأقدم من Home Assistant.

| المجموعة | العدد | أمثلة |
|----------|-------|-------|
| الأجهزة والمشاهد | 19 | `trigger_scene`, `batch_set`, `get_device_attrs`, `add_device`, `ep_cmd`, `ep_set_var`, `query_hub_config` |
| أجهزة التحكم بالأشعة تحت الحمراء (IR) | 14 | `send_ir_keys`, `send_ackeys`, `send_ir_codes`, `learn_ir_code` |
| ZigBee | 4 | `zigbee_set_command`, `zigbee_door_lock_command`, `zigbee_refresh_node_info` |
| أتمتة LifeSmart والمفضلة | 11 | `get_all_ais`, `create_ai`, `control_ai`, `get_all_favorites` |
| الأمان وأقفال الأبواب | 13 | `get_security_area`, `query_keypad_users`, `rf4ce_shutter_command`, `unlock_door` |
| المفاتيح | 1 | `press_switch` |

- **يتطلب 61 إجراءً تحديد `config_entry_id`.** يحدد هذا الحقل اتصال LifeSmart المراد استخدامه. للعثور عليه، افتح **أدوات المطور → الإجراءات** (**Developer tools → Actions**)، واختر أي إجراء مع إدخال LifeSmart الخاص بك، ثم بدّل إلى وضع YAML.
- **`press_switch` هو الاستثناء الوحيد.** إذ يستهدف كيان مفتاح مباشرةً بدلًا من ذلك.
- **تعتمد الإجراءات المتاحة على نوع الاتصال.** تعمل **5** إجراءات عبر الأنواع الثلاثة (`trigger_scene`، `send_ir_keys`، `send_ackeys`، `send_ir_codes`، `press_switch`)، و**10** عبر السحابة فقط، و**16** عبر السحابة واتصال Web المحلي، و**31** عبر اتصال Web المحلي فقط (الإجمالي **62**). يُرجع أي إجراء لا يدعمه نوع اتصالك رسالة خطأ.
- **الإجراء الفاشل يوقف السكربت.** أضف `continue_on_error: true` للخطوات التي قد تفشل.
- **40 إجراءً حساسًا تتطلب صلاحيات المسؤول.** إجراءات الأقفال ولوحة المفاتيح والمناطق الأمنية وإدارة المحور والأوامر الخام مقتصرة على المسؤولين مع إزالة المفاتيح ورموز PIN النصية من الردود.

إرسال زر أشعة تحت حمراء (IR):

```yaml
action: lifesmart_iot.send_ir_keys
data:
  config_entry_id: "YOUR_CONFIG_ENTRY_ID" # مطلوب
  agt: "_xXXXXXXXXXXXXXXXXX"
  me: "sl_spot_xxxxxxxx"
  ai: "AI_IR_xxxx_xxxxxxxx"
  category: "tv"
  brand: "custom"
  keys: ["POWER"]
```

الضغط على مفتاح لمدة ثانية واحدة:

```yaml
action: lifesmart_iot.press_switch
target:
  entity_id: switch.your_switch
data:
  duration: 1000 # بالمللي ثانية، اختياري
```

هل تواجه مشكلة؟ راجع [دليل استكشاف الأخطاء وإصلاحها](../troubleshooting.md).

---

## الأجهزة المدعومة

<img src="./assets/ar/devices.gif" alt="الأجهزة المدعومة" width="100%" />

جميع الطرازات الـ 158 (121 ثابتًا + 37 SUBLIME CoTP `V_COTP`، المواصفة v2.33):

| الفئة | العدد | الطرازات |
|------|------|------|
| **المفاتيح ومخفتات الإضاءة** | 36 | SL_SW_RC, SL_SW_RC1/2/3, SL_SF_RC, SL_SW_IF1/2/3, SL_SF_IF1/2/3, SL_SW_CP1/2/3, SL_SW_FE1/2, SL_SW_ND1/2/3, SL_MC_ND1/2/3, SL_SW_NS1/2/3, SL_SW_BS1/2/3, SL_SW_MJ1/2/3, SL_SW_DM1, SL_SW_WW, SL_SPWM, SL_S, SL_P_SW |
| **SUBLIME CoTP (`V_COTP`)** | 37 | `V_COTP` ضمن `SL_COLW`: URA, SRA, URB, SRB, URC, SRC, URD, SRD, URE, SRE, URF, SRF, URG, SRG, UYA, SYA, UFA, UFB, UAU, UOA, ULA, UM1, US3, US6, UB4, US4, UD3, AA1, AA2, AM1, AB1, AB2, AB3, AB4, ABV, AC4, AC8, AL2, AL3, BC1, BY1, BY2, BY4, BE1, BE2 |
| **المستشعرات** | 19 | SL_SC_G, SL_SC_BG, SL_SC_GS, SL_SC_MHW, SL_SC_BM, SL_SC_CM, SL_BP_MZ, SL_P_RM, SL_SC_THL, SL_SC_BE, SL_SC_CA, SL_SC_CQ, SL_SC_CH, SL_SC_CP, SL_SC_CN, SL_SC_WA, SL_P_A, ELIQ_EM, V_DLT645_P |
| **التكييف والهواء** | 13 | SL_NATURE, SL_FCU, V_AIR_P, SL_UACCB, SL_CP_AIR, SL_CP_DN, SL_DN, SL_CP_VL, V_T8600_P, SL_TR_ACIPM, V_FRESH_P, V_SZJSXR_P, OD_MFRESH_M8088 |
| **أقفال الأبواب** | 11 | SL_LK_LS, SL_LK_GTM, SL_LK_AG, SL_LK_SG, SL_LK_YL, SL_LK_SWIFTE, SL_LK_TY, SL_LK_DJ, SL_P_BDLK, OD_JIUWANLI_LOCK1, V_DUNJIA_P |
| **المقابس** | 10 | SL_OL, SL_OL_3C, SL_OL_DE, SL_OL_UK, SL_OL_UL, SL_OL_W, SL_OE_3C, SL_OE_DE, SL_OE_W, OD_WE_OT1 |
| **الإضاءة** | 8 | SL_LI_WW, SL_LI_RGBW, SL_CT_RGBW, SL_SC_RGB, OD_WE_QUAN, SL_LI_GD1, SL_LI_UG1, SL_LI_IR |
| **الأمان** | 7 | SL_DF_GG, SL_DF_MM, SL_DF_SR, SL_DF_BB, SL_DF_KP, V_SI, SL_ALM |
| **الستائر وأبواب المرآب** | 6 | SL_SW_WIN, SL_CN_IF, SL_CN_FE, SL_DOOYA, SL_P_V2, SL_ETDOOR |
| **الأزرار ولوحات المشاهد** | 3 | SL_SC_BB, SL_SC_BB_V2, SL_SW_NS6 |
| **SPOT والأشعة تحت الحمراء** | 4 | MSL_IRCTL, OD_WE_IRCTL, SL_SPOT, SL_P_IR |
| **وحدات التحكم** | 4 | SL_P, SL_JEMA, V_485_P, SL_COLW |

- تستخدم الرموز ذات لاحقة الإصدار الطراز الأساسي ما لم تُدرج بشكل منفصل. فعلى سبيل المثال، يُدرج `SL_LK_YL_V1` تحت SL_LK_YL.
- يُتعرَّف على طرازات ZigBee ديناميكيًا وفق قواعد التسمية الرسمية، لذلك لا تُدرج في هذا الجدول.
- يُتعرَّف على أجهزة SUBLIME CoTP (`V_COTP`) ديناميكيًا عبر 37 قيمة `modelKey` ضمن وحدة تحكم شبكة CoTP الفرعية `SL_COLW`، ولا تُدرج بشكل منفصل في هذا الجدول.
- تظهر أقفال الأبواب كمستشعرات ومستشعرات ثنائية، لا ككيانات قفل (`lock`). يتوفر فتح القفل عن بُعد كإجراء عبر اتصال Web المحلي.

**مصدر المواصفات الرسمية.** جميع تعريفات الأجهزة في هذا التكامل مأخوذة من مستندات LifeSmart الرسمية: *Smart Device Specification* v2.33 (2025-09-15)، و*Cloud Platform OpenAPI* v1.40 (2025-12-12)، و*Local Web API* v2.1 وملاحقه الرسمية (DEFED، DEFED Keypad، Door Lock، SPOT/IR)، و*ZigBee API* (السحابة v2.4 / المحلي v1.0). تتبع أسماء IO وترميزات القيم وأنواع الأوامر تلك المستندات مع الإشارة إلى الأقسام والصفحات داخل [`core/config/specs`](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart_iot/core/config/specs).

- **للقراءة فقط عند غياب الأمر.** إذا عرّف المستند الرسمي مدخل IO كقابل للكتابة دون تحديد الأمر المطلوب إرساله، يُعرض للقراءة فقط دون إرسال أي أمر. ينطبق ذلك على `SL_P`/`SL_JEMA` `P1`، و`OD_MFRESH_M8088` `RM`، و`SL_CP_AIR` `P4`، و`SL_CP_DN` `P2`، و`SL_TR_ACIPM` `P3`. (تبقى `SL_P` `P2–P4` قابلة للكتابة وفق ملاحظة v2.33 ص 62–63 والاستخدام الحالي للمرحّل.)
- **أقفال الملحق فقط.** تظهر `SL_LK_SWIFTE` و`OD_JIUWANLI_LOCK1` و`SL_P_BDLK` و`V_DUNJIA_P` بالاسم فقط في الملحق، والكيانات المشتقة من جدول الأقفال العام (§2.8.1) للقراءة فقط، بينما تظل إجراءات Local Web المستقلة المخصصة للمسؤولين (مثل `control_door_lock_swifte` لـ `SL_LK_SWIFTE` و`unlock_door`) متاحة.
- **مستند إلى المواصفات ≠ مُختبر على أجهزة فعلية.** يعني الإدراج هنا التوافق مع المستندات الرسمية والاختبارات المؤتمتة؛ أما على الأجهزة الحقيقية فقد جرى التحقق حتى الآن من مركز واحد وقفل باب واحد `SL_LK_YL_V1` فقط (راجع [الاختبار على أجهزة حقيقية](#الاختبار-على-أجهزة-حقيقية)).

للاطلاع على التعريفات الكاملة، راجع [مواصفات الأجهزة](https://github.com/MapleEve/lifesmart-for-homeassistant/tree/main/custom_components/lifesmart_iot/core/config/specs).

---

## التوافق والاختبارات

<img src="./assets/ar/compatibility.gif" alt="التوافق والاختبارات" width="100%" />

### دعم إصدارات Home Assistant

| Home Assistant | Python | نتيجة الاختبار |
|----------------|--------|----------------|
| **2026.8.0** (الحد الأدنى) | 3.14 | ✅ `14,688 passed / 0 failed` |
| **2026.10.4** (الأحدث عند الاختبار) | 3.14 | ✅ `14,688 passed / 0 failed` |

تم التحقق عبر CI لإصدار `v2027.01.3` على فرعي إصدارات Home Assistant.

### الاختبار على أجهزة حقيقية

تم التحقق من مركز واحد وقفل باب واحد من طراز `SL_LK_YL_V1` على بيئة Home Assistant فعلية. أما بقية الأجهزة فمغطاة بالاختبارات المؤتمتة فقط، لذا فإن ملاحظاتك بالغة الأهمية.

يُرجى [فتح بلاغ (Issue)](https://github.com/MapleEve/lifesmart-for-homeassistant/issues) لإخبارنا بما يعمل وما لا يعمل. أرفق إصدار Home Assistant، ونوع الاتصال، وطراز الجهاز، وملف التشخيص، وسجل التصحيح (debug log). قبل مشاركة الملفات، احذف App Key وUser ID من السجل. كما يحتفظ كلا الملفين بمعرّفات المركز والأجهزة.

### معايير جودة الشيفرة

- **Black**: حد أقصى 88 حرفًا للسطر
- **Flake8**: خالٍ من المشكلات في شيفرة التكامل
- **CI**: يُختبر كل طلب دمج (Pull Request) على الحد الأدنى وأحدث إصدار من Home Assistant

---

## التطوير والمساهمة

<img src="./assets/ar/contributing.gif" alt="التطوير والمساهمة" width="100%" />

### إعداد بيئة التطوير

يتطلب Python 3.14.

```bash
git clone https://github.com/MapleEve/lifesmart-for-homeassistant.git
cd lifesmart-for-homeassistant

python3.14 -m venv .venv
source .venv/bin/activate
pip install "pytest-homeassistant-custom-component==0.13.354" "habluetooth<10"
pip install flake8 black
```

### الاختبار

```bash
PYTHONPATH=. pytest -v custom_components/lifesmart_iot/tests/  # تشغيل الاختبارات
flake8 custom_components/lifesmart_iot                         # فحص جودة الشيفرة
black custom_components/lifesmart_iot/                         # تنسيق الشيفرة
```

### إرشادات المساهمة

- الالتزام بتنسيق Black بحد أقصى 88 حرفًا للسطر
- إضافة اختبارات للميزات الجديدة
- تحديث التوثيق عند وجود تغييرات مرئية للمستخدم
- استخدام رسائل commit وفق المعيار المتّبع (Conventional Commits)
- الإشارة إلى البلاغات (Issues) ذات الصلة في طلبات الدمج

راجع [قالب طلب الدمج (PR template)](../.github/PULL_REQUEST_TEMPLATE.md) للاطلاع على التفاصيل.

---

## الترخيص

[![FOSSA Status](https://app.fossa.com/api/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant.svg?type=large)](https://app.fossa.com/projects/git%2Bgithub.com%2FMapleEve%2Flifesmart-for-homeassistant?ref=badge_large)
