"""LifeSmart 客户端能力枚举与命令确认状态定义。

本模块定义跨通道共享的底层能力标识与返回哨兵：
- ``ClientCapability``：各通道按需实现的可选能力枚举；
- ``_SentUnconfirmed`` / ``COMMAND_SENT``：命令已发出但对端未返回显式确认的哨兵值。
"""

from enum import StrEnum


class ClientCapability(StrEnum):
    """不是每个通道都有的能力；值是实现它的 `_async_<值>` 方法名。"""

    ADD_SCENE = "add_scene"
    DELETE_SCENE = "delete_scene"
    SCENE_LIST = "get_scene_list"
    SCENE_SET_ARGS = "set_scene_with_args"
    ROOM_LIST = "get_room_list"
    HUB_LIST = "get_hub_list"
    GET_ALL_AGTS = "get_all_agts"
    GET_AGT_STATE = "get_agt_state"
    ADD_AGT = "add_agt"
    ADD_DEVICE = "add_device"
    REMOVE_DEVICE = "remove_device"
    SEARCH_SMART = "search_smart"
    ADD_SMART = "add_smart"
    SEARCH_IDEV = "search_idev"
    ADD_IDEV = "add_idev"
    EP_CMD = "ep_cmd"
    EP_SET_VAR = "ep_set_var"
    QUERY_HUB_CONFIG = "query_hub_config"
    GET_DEVICE_ATTRS = "get_device_attrs"
    BATCH_SET = "batch_set"
    NATURE_CTL = "nature_ctl"
    CHANGE_DEVICE_ICON = "change_device_icon"
    SET_DEVICE_EEPROM = "set_device_eeprom"
    ADD_DEVICE_TIMER = "add_device_timer"
    IR_RAW_CONTROL = "ir_raw_control"
    SEND_IR_CODE = "send_ir_code"
    IR_REMOTE_LIST = "get_ir_remote_list"
    AREA_LIST = "get_area_list"
    SWITCH_AREA_MODE = "switch_area_mode"
    ADD_IR_REMOTE = "add_ir_remote"
    DEL_IR_REMOTE = "del_ir_remote"
    SET_IR_REMOTE_NAME = "set_ir_remote_name"
    SEND_REMOTES_KEYS = "send_remotes_keys"
    GET_IR_REMOTE = "get_ir_remote"
    GET_AC_REMOTE_STATE = "get_ac_remote_state"
    ZIGBEE_DOOR_LOCK_COMMAND = "zigbee_door_lock_command"
    ZIGBEE_SET_COMMAND = "zigbee_set_command"
    ZIGBEE_CANCEL_COMMAND = "zigbee_cancel_command"
    ZIGBEE_REFRESH_NODE_INFO = "zigbee_refresh_node_info"
    # --- Local Web Core / AI / Fav / Spot ---
    GET_DEVICE = "get_device"
    GET_DEVICE_DD = "get_device_dd"
    GET_ALL_AIS = "get_all_ais"
    GET_AI = "get_ai"
    CREATE_AI = "create_ai"
    MODIFY_AI = "modify_ai"
    DELETE_AI = "delete_ai"
    CONTROL_AI = "control_ai"
    GET_ALL_FAVORITES = "get_all_favorites"
    GET_FAVORITE = "get_favorite"
    CREATE_FAVORITE = "create_favorite"
    MODIFY_FAVORITE = "modify_favorite"
    DELETE_FAVORITE = "delete_favorite"
    GET_CUSTOM_IR_KEYS = "get_custom_ir_keys"
    GET_IR_REMOTE_FEATURE = "get_ir_remote_feature"
    LEARN_IR_CODE = "learn_ir_code"
    ADD_CUSTOM_IR_REMOTE = "add_custom_ir_remote"
    SET_IR_REMOTE_CODES = "set_ir_remote_codes"
    # --- Local Web DEFED / Keypad / RF4CE / DoorLock ---
    GET_SECURITY_AREA = "get_security_area"
    CREATE_SECURITY_SUB_AREA = "create_security_sub_area"
    MODIFY_SECURITY_AREA = "modify_security_area"
    DELETE_SECURITY_SUB_AREA = "delete_security_sub_area"
    SET_DEVICE_ATTRS = "set_device_attrs"
    QUERY_KEYPAD_USERS = "query_keypad_users"
    OPERATE_KEYPAD_USER = "operate_keypad_user"
    RF4CE_SHUTTER_COMMAND = "rf4ce_shutter_command"
    RF4CE_CANCEL_COMMAND = "rf4ce_cancel_command"
    GET_DOOR_LOCK_USERS = "get_door_lock_users"
    UNLOCK_DOOR = "unlock_door"
    SET_DOOR_LOCK_TEMP_PASSWORD = "set_door_lock_temp_password"
    CONTROL_DOOR_LOCK_V3 = "control_door_lock_v3"
    CONTROL_DOOR_LOCK_SWIFTE = "control_door_lock_swifte"


class _SentUnconfirmed(int):
    """数值同成功的 0。"""


# 命令已发出、对端没有确认时的返回值；调用方按成功处理，需要区分时用 `is` 判断
COMMAND_SENT = _SentUnconfirmed(0)
