from __future__ import annotations
from typing import Any
# EQ preset numeric mapping
# Maps numeric EQ preset values to preset names
# EQ Preset names
EQ_PRESET_OFF = "off"  # Special value: EQ is disabled (not a preset, but used in sound_mode)
EQ_PRESET_FLAT = "flat"
EQ_PRESET_ACOUSTIC = "acoustic"
EQ_PRESET_BASS = "bass"
EQ_PRESET_BASSBOOST = "bassboost"
EQ_PRESET_BASSREDUCER = "bassreducer"
EQ_PRESET_CLASSICAL = "classical"
EQ_PRESET_DANCE = "dance"
EQ_PRESET_DEEP = "deep"
EQ_PRESET_ELECTRONIC = "electronic"
EQ_PRESET_HIPHOP = "hiphop"
EQ_PRESET_JAZZ = "jazz"
EQ_PRESET_LOUDNESS = "loudness"
EQ_PRESET_POP = "pop"
EQ_PRESET_ROCK = "rock"
EQ_PRESET_TREBLE = "treble"
EQ_PRESET_VOCAL = "vocal"
EQ_PRESET_CUSTOM = "custom"

# EQ Preset mapping (preset name -> display name)
# Note: EQ_PRESET_OFF is intentionally NOT in this map - it's handled separately
# as it represents "EQ disabled" rather than an actual EQ preset
EQ_PRESET_MAP: dict[str, str] = {
    EQ_PRESET_FLAT: "Flat",
    EQ_PRESET_ACOUSTIC: "Acoustic",
    EQ_PRESET_BASS: "Bass",
    EQ_PRESET_BASSBOOST: "Bass Booster",
    EQ_PRESET_BASSREDUCER: "Bass Reducer",
    EQ_PRESET_CLASSICAL: "Classical",
    EQ_PRESET_DANCE: "Dance",
    EQ_PRESET_DEEP: "Deep",
    EQ_PRESET_ELECTRONIC: "Electronic",
    EQ_PRESET_HIPHOP: "Hip-Hop",
    EQ_PRESET_JAZZ: "Jazz",
    EQ_PRESET_LOUDNESS: "Loudness",
    EQ_PRESET_POP: "Pop",
    EQ_PRESET_ROCK: "Rock",
    EQ_PRESET_TREBLE: "Treble",
    EQ_PRESET_VOCAL: "Vocal",
    EQ_PRESET_CUSTOM: "Custom",
}

EQ_NUMERIC_MAP: dict[str, str] = {
    "0": "flat",
    "1": "pop",
    "2": "rock",
    "3": "jazz",
    "4": "classical",
    "5": "bass",
    "6": "treble",
    "7": "vocal",
    "8": "loudness",
    "9": "dance",
    "10": "acoustic",
    "11": "electronic",
    "12": "deep",
}

# Vendor identifiers
VENDOR_WIIM = "wiim"
VENDOR_ARYLIC = "arylic"
VENDOR_AUDIO_PRO = "audio_pro"
VENDOR_LINKPLAY_GENERIC = "linkplay_generic"

# Default connection settings
DEFAULT_PORT = 443  # HTTPS port
DEFAULT_TIMEOUT = 5.0  # seconds

# Protocol probe timeout constants
# These timeouts are set to accommodate mTLS handshake requirements for devices
# like Audio Pro Link2 which use port 4443 and require mutual TLS authentication.
# The mTLS exchange can take several seconds to complete, so these values provide
# sufficient headroom for reliable connection establishment.
PROBE_TIMEOUT_CONNECT = 1.0  # Connection timeout for protocol probe (seconds)
PROBE_TIMEOUT_TOTAL = 5.0  # Total timeout for protocol probe (seconds)
PROBE_ASYNC_TIMEOUT = 5.0  # Async operation timeout for protocol probe (seconds)

# Play mode constants
PLAY_MODE_NORMAL = "normal"
PLAY_MODE_REPEAT_ALL = "repeat_all"
PLAY_MODE_REPEAT_ONE = "repeat_one"
PLAY_MODE_SHUFFLE = "shuffle"
PLAY_MODE_SHUFFLE_REPEAT_ALL = "shuffle_repeat_all"

# API endpoint paths
# All endpoints use the /httpapi.asp base path with command parameter
API_ENDPOINT_STATUS = "/httpapi.asp?command=getStatusEx"
API_ENDPOINT_PLAYER_STATUS = "/httpapi.asp?command=getPlayerStatusEx"
API_ENDPOINT_METADATA = "/httpapi.asp?command=getMetaInfo"

# Player control endpoints
API_ENDPOINT_PLAY = "/httpapi.asp?command=setPlayerCmd:play"
API_ENDPOINT_PAUSE = "/httpapi.asp?command=setPlayerCmd:pause"
API_ENDPOINT_STOP = "/httpapi.asp?command=setPlayerCmd:stop"
API_ENDPOINT_NEXT = "/httpapi.asp?command=setPlayerCmd:next"
API_ENDPOINT_PREV = "/httpapi.asp?command=setPlayerCmd:prev"
API_ENDPOINT_VOLUME = "/httpapi.asp?command=setPlayerCmd:vol:"
API_ENDPOINT_MUTE = "/httpapi.asp?command=setPlayerCmd:mute:"
API_ENDPOINT_SEEK = "/httpapi.asp?command=setPlayerCmd:seek:"
API_ENDPOINT_LOOPMODE = "/httpapi.asp?command=setPlayerCmd:loopmode:"
API_ENDPOINT_SOURCE = "/httpapi.asp?command=setPlayerCmd:switchmode:"

# Device info endpoints
API_ENDPOINT_DEVICE_INFO = "/httpapi.asp?command=getDeviceInfo"
API_ENDPOINT_FIRMWARE = "/httpapi.asp?command=getFirmwareVersion"
API_ENDPOINT_DEBUG_INFO = "/httpapi.asp?command=getDebugInfo"

# Multiroom endpoints
API_ENDPOINT_GROUP_SLAVES = "/httpapi.asp?command=multiroom:getSlaveList"
API_ENDPOINT_GROUP_EXIT = "/httpapi.asp?command=multiroom:Ungroup"
API_ENDPOINT_GROUP_KICK = "/httpapi.asp?command=multiroom:SlaveKickout:"
API_ENDPOINT_GROUP_SLAVE_MUTE = "/httpapi.asp?command=multiroom:SlaveMute:"
API_ENDPOINT_GROUP_SLAVE_VOLUME = "/httpapi.asp?command=multiroom:SlaveVolume:"
API_ENDPOINT_GROUP_SLAVE_CHANNEL = "/httpapi.asp?command=multiroom:SlaveChannel:"

# EQ endpoints
API_ENDPOINT_EQ_GET = "/httpapi.asp?command=EQGetBand"
API_ENDPOINT_EQ_STATUS = "/httpapi.asp?command=EQGetStat"
API_ENDPOINT_EQ_LIST = "/httpapi.asp?command=EQGetList"
API_ENDPOINT_EQ_PRESET = "/httpapi.asp?command=EQLoad:"
API_ENDPOINT_EQ_CUSTOM = "/httpapi.asp?command=EQSetBand:"
API_ENDPOINT_EQ_ON = "/httpapi.asp?command=EQOn"
API_ENDPOINT_EQ_OFF = "/httpapi.asp?command=EQOff"

# Preset endpoints
API_ENDPOINT_PRESET_INFO = "/httpapi.asp?command=getPresetInfo"
API_ENDPOINT_PRESET = "/httpapi.asp?command=MCUKeyShortClick:"

# Device info endpoints
API_ENDPOINT_MAC = "/httpapi.asp?command=getMAC"

# Playback control endpoints
API_ENDPOINT_RESUME = "/httpapi.asp?command=setPlayerCmd:resume"
API_ENDPOINT_CLEAR_PLAYLIST = "/httpapi.asp?command=setPlayerCmd:clear_playlist"
API_ENDPOINT_PLAY_URL = "/httpapi.asp?command=setPlayerCmd:play:"
API_ENDPOINT_PLAY_M3U = "/httpapi.asp?command=setPlayerCmd:playlist:"
API_ENDPOINT_PLAY_PROMPT_URL = "/httpapi.asp?command=setPlayerCmd:playPromptUrl:"

# Audio settings endpoints
API_ENDPOINT_GET_SPDIF_SAMPLE_RATE = "/httpapi.asp?command=getSpdifOutSampleRate"
API_ENDPOINT_SET_SPDIF_SWITCH_DELAY = "/httpapi.asp?command=setSpdifOutSwitchDelayMs:"
API_ENDPOINT_GET_CHANNEL_BALANCE = "/httpapi.asp?command=getChannelBalance"
API_ENDPOINT_SET_CHANNEL_BALANCE = "/httpapi.asp?command=setChannelBalance:"
API_ENDPOINT_GET_SOUND_CARD_MODE_SUPPORT_LIST = "/httpapi.asp?command=getSoundCardModeSupportList"
# DAC digital filter (analog line out). Index is 1-based. supportDigitalFilter on the
# sound-card list is not a reliable gate — Pro Plus omits it.
API_ENDPOINT_GET_DIGITAL_FILTER_TYPES = "/httpapi.asp?command=getDigitalFilterTypeSupportList"
API_ENDPOINT_GET_DIGITAL_FILTER_TYPE = "/httpapi.asp?command=getDigitalFilterType"
API_ENDPOINT_SET_DIGITAL_FILTER_TYPE = "/httpapi.asp?command=setDigitalFilterType:"
# Idle time before standby ("Enter standby mode in"). -1 is Never.
# The write sends only idleInterval; the other getPowerModeTime fields stay untouched.
API_ENDPOINT_GET_POWER_MODE_TIME = "/httpapi.asp?command=getPowerModeTime"
API_ENDPOINT_SET_POWER_MODE_TIME = "/httpapi.asp?command=setPowerModeTime:"
STANDBY_TIMEOUTS: dict[int, str] = {
    30: "30 seconds",
    120: "2 mins",
    300: "5 mins",
    900: "15 mins",
    1800: "30 mins",
    3600: "1 hour",
    7200: "2 hours",
    14400: "4 hours",
    -1: "Never",
}
# Group channel (stereo / left / right) is the "ch" field of player status.
API_ENDPOINT_SET_OUTPUT_CHANNEL = "/httpapi.asp?command=setPlayerCmd:slave_channel:"
# Some devices have a separate output mode for standalone playback.
API_ENDPOINT_GET_CHANNEL_MODE = "/httpapi.asp?command=getChannelMode"
API_ENDPOINT_SET_CHANNEL_MODE = "/httpapi.asp?command=setChannelMode:"

# Output channel names and their wire values ("ch" in player status, N in slave_channel:N)
OUTPUT_CHANNEL_STEREO = "stereo"
OUTPUT_CHANNEL_LEFT = "left"
OUTPUT_CHANNEL_RIGHT = "right"
OUTPUT_CHANNEL_MAP: dict[int, str] = {
    0: OUTPUT_CHANNEL_STEREO,
    1: OUTPUT_CHANNEL_LEFT,
    2: OUTPUT_CHANNEL_RIGHT,
}
CHANNEL_MODE_MAP: dict[int, str] = {**OUTPUT_CHANNEL_MAP, 3: "mono"}

# Miscellaneous endpoints
API_ENDPOINT_SET_LED = "/httpapi.asp?command=LED_SWITCH_SET:"
# Read-only status LED state (plain text 0|1 on many WiiM devices; safe at connect — no mutation)
API_ENDPOINT_GET_LED_SWITCH = "/httpapi.asp?command=LED_SWITCH_GET"
# Arylic: query LED state via MCU ASCII (getMCUASCIICmd:LED); may not be on all devices
API_ENDPOINT_GET_LED_MCU = "/httpapi.asp?command=getMCUASCIICmd:LED"
API_ENDPOINT_SET_BUTTONS = "/httpapi.asp?command=Button_Enable_SET:"
# Display/LCD (setLightOperationBrightConfig) - screen on/off and brightness (WiiM Ultra and WiiM Sound)
# Single JSON command (not the same as LED_SWITCH_SET / setLED). Payload always includes
# default_bright; 1 is minimum on-device (see mjcumming/wiim#213).
API_ENDPOINT_DISPLAY_CONFIG = "/httpapi.asp?command=setLightOperationBrightConfig:"
# Read-only LCD config (same fields as the set payload). Does not change the screen.
API_ENDPOINT_GET_DISPLAY_CONFIG = "/httpapi.asp?command=getLightOperationBrightConfig"
DISPLAY_BRIGHTNESS_MIN = 1
DISPLAY_BRIGHTNESS_MAX = 100
DISPLAY_DEFAULT_BRIGHTNESS = 100
API_ENDPOINT_GET_AUDIO_INPUT_ENABLE = "/httpapi.asp?command=getAudioInputEnable"
API_ENDPOINT_GET_AUDIO_INPUT_CAPABILITY = "/httpapi.asp?command=getAudioInputCapbility"
API_ENDPOINT_GET_MODE_RENAME = "/httpapi.asp?command=getModeRename"
API_ENDPOINT_GET_ACOUSTIC_CAPABILITY = "/httpapi.asp?command=GetAcousticCapability"
API_ENDPOINT_GET_ALL_ROUTINES = "/httpapi.asp?command=getAllRoutines"

# Bluetooth endpoints
API_ENDPOINT_START_BT_DISCOVERY = "/httpapi.asp?command=startbtdiscovery:"
API_ENDPOINT_GET_BT_DISCOVERY_RESULT = "/httpapi.asp?command=getbtdiscoveryresult"
API_ENDPOINT_CONNECT_BT_A2DP = "/httpapi.asp?command=connectbta2dpsynk:"
API_ENDPOINT_DISCONNECT_BT_A2DP = "/httpapi.asp?command=disconnectbta2dpsynk"
API_ENDPOINT_GET_BT_PAIR_STATUS = "/httpapi.asp?command=getbtpairstatus"
API_ENDPOINT_GET_BT_HISTORY = "/httpapi.asp?command=getbthistory"
API_ENDPOINT_CLEAR_BT_DISCOVERY = "/httpapi.asp?command=clearbtdiscoveryresult"

# LMS/Squeezelite endpoints
API_ENDPOINT_SQUEEZELITE_STATE = "/httpapi.asp?command=Squeezelite:getState"
API_ENDPOINT_SQUEEZELITE_DISCOVER = "/httpapi.asp?command=Squeezelite:discover"
API_ENDPOINT_SQUEEZELITE_AUTO_CONNECT = "/httpapi.asp?command=Squeezelite:autoConnectEnable:"
API_ENDPOINT_SQUEEZELITE_CONNECT_SERVER = "/httpapi.asp?command=Squeezelite:connectServer:"

# Audio output endpoints
API_ENDPOINT_AUDIO_OUTPUT_STATUS = "/httpapi.asp?command=getNewAudioOutputHardwareMode"
API_ENDPOINT_AUDIO_OUTPUT_SET = "/httpapi.asp?command=setAudioOutputHardwareMode:"

# Timer and alarm endpoints (WiiM devices only)
API_ENDPOINT_SET_ALARM = "/httpapi.asp?command=setAlarmClock:"
API_ENDPOINT_GET_ALARM = "/httpapi.asp?command=getAlarmClock:"
API_ENDPOINT_ALARM_STOP = "/httpapi.asp?command=alarmStop"
API_ENDPOINT_TIME_SYNC = "/httpapi.asp?command=timeSync:"
API_ENDPOINT_SET_SHUTDOWN = "/httpapi.asp?command=setShutdown:"
API_ENDPOINT_GET_SHUTDOWN = "/httpapi.asp?command=getShutdown"

# Subwoofer control endpoints (WiiM Ultra, firmware 5.2+)
# Undocumented API - discovered via reverse engineering (Issue #2)
API_ENDPOINT_SUBWOOFER_STATUS = "/httpapi.asp?command=getSubLPF"
API_ENDPOINT_SUBWOOFER_SET = "/httpapi.asp?command=setSubLPF:"

# 12V trigger control endpoints (WiiM Ultra / Pro / Pro Plus)
# getTriggeroutStatus → {"status":0|1}, setTriggeroutStatus:0|1 → {"status":"OK"}
# See: https://github.com/mjcumming/pywiim/issues/13
API_ENDPOINT_TRIGGER_OUT_STATUS = "/httpapi.asp?command=getTriggeroutStatus"
API_ENDPOINT_TRIGGER_OUT_SET = "/httpapi.asp?command=setTriggeroutStatus:"

# WiiM Voice Remote (Bluetooth LE). Read endpoints plus the volume step setting only.
# getblehidstatus → {"status":"connected|notconnect|scanning","name":..,"mac":..,..}
# get_remote_volume_step → {"status":"OK","remote_volume_step":1-5}; set_remote_volume_step:N → {"status":"OK"}
# Pairing, removal and firmware-update commands are deliberately not modelled (ADR 025).
API_ENDPOINT_BLE_REMOTE_STATUS = "/httpapi.asp?command=getblehidstatus"
API_ENDPOINT_REMOTE_VOLUME_STEP_GET = "/httpapi.asp?command=get_remote_volume_step"
API_ENDPOINT_REMOTE_VOLUME_STEP_SET = "/httpapi.asp?command=set_remote_volume_step:"

# DLNA Out (audio cast to DLNA renderers). Every command needs the ``audio_cast:`` prefix.
# get_speaker_list → {"outputs":[{"id","name","type","selected",...}]}; plain "Failed" while the
# "Enable DLNA Out" toggle of the WiiM Home app is off (and for ~2 s after it is turned on)
# speaker_enable:<id> / speaker_disable:<id> → {"code":0}; plain "Failed" while the toggle is off
# streamServicesCapability → {"streamServices":[...,{"id":"AudioCast","active":true|false},...]}:
#   "active" is the app's "Enable DLNA Out" toggle.
# SetStreamServicesCapability:Active:AudioCast / :Deactive:AudioCast → plain "OK": sets that toggle.
# The speaker scan and the transcode settings are deliberately not modelled (ADR 026, ADR 023).
API_ENDPOINT_STREAM_SERVICES_CAPABILITY = "/httpapi.asp?command=streamServicesCapability"
API_ENDPOINT_AUDIO_CAST_SERVICE_ON = "/httpapi.asp?command=SetStreamServicesCapability:Active:AudioCast"
API_ENDPOINT_AUDIO_CAST_SERVICE_OFF = "/httpapi.asp?command=SetStreamServicesCapability:Deactive:AudioCast"
# Name of the current output while the speaker casts ("audiocast": 1 in the output status). It is
# not a hardware mode: the speaker keeps reporting its hardware output and has no mode number for it.
AUDIO_OUTPUT_NAME_DLNA_OUT = "DLNA Out"
API_ENDPOINT_AUDIO_CAST_SPEAKER_LIST = "/httpapi.asp?command=audio_cast:get_speaker_list"
API_ENDPOINT_AUDIO_CAST_SPEAKER_ENABLE = "/httpapi.asp?command=audio_cast:speaker_enable:"
API_ENDPOINT_AUDIO_CAST_SPEAKER_DISABLE = "/httpapi.asp?command=audio_cast:speaker_disable:"

# PEQ / GEQ endpoints - official WiiM LV2 EQ API
# pluginURI (implemented in pywiim): http://moddevices.com/plugins/caps/EqNp
# graphic 10-band pluginURI: http://moddevices.com/plugins/caps/Eq10HP
API_ENDPOINT_PEQ_GET_BAND = "/httpapi.asp?command=EQGetLV2BandEx:"
API_ENDPOINT_PEQ_GET_SOURCE_BAND = "/httpapi.asp?command=EQGetLV2SourceBandEx:"
API_ENDPOINT_PEQ_SET_BAND = "/httpapi.asp?command=EQSetLV2Band:"
API_ENDPOINT_PEQ_SET_SOURCE_BAND = "/httpapi.asp?command=EQSetLV2SourceBand:"
API_ENDPOINT_PEQ_CHANGE_FX = "/httpapi.asp?command=EQChangeFX:"
API_ENDPOINT_PEQ_CHANGE_SOURCE_FX = "/httpapi.asp?command=EQChangeSourceFX:"
API_ENDPOINT_PEQ_SOURCE_OFF = "/httpapi.asp?command=EQSourceOff:"
API_ENDPOINT_PEQ_GET_LIST = "/httpapi.asp?command=EQv2GetList:"
API_ENDPOINT_PEQ_GET_NEW_LIST = "/httpapi.asp?command=EQv2GetNewList:"
API_ENDPOINT_PEQ_SAVE = "/httpapi.asp?command=EQSave:"
API_ENDPOINT_PEQ_SOURCE_SAVE = "/httpapi.asp?command=EQSourceSave:"
API_ENDPOINT_PEQ_LOAD = "/httpapi.asp?command=EQv2Load:"
API_ENDPOINT_PEQ_SOURCE_LOAD = "/httpapi.asp?command=EQv2SourceLoad:"
API_ENDPOINT_PEQ_DELETE = "/httpapi.asp?command=EQv2Delete:"
API_ENDPOINT_PEQ_RENAME = "/httpapi.asp?command=EQv2Rename:"
API_ENDPOINT_PEQ_SET_CHANNEL_MODE = "/httpapi.asp?command=EQSetChannelMode:"

# PEQ plugin URI (Parametric Equalizer)
PEQ_PLUGIN_URI = "http://moddevices.com/plugins/caps/EqNp"

# GEQ plugin URI (Graphic 10-band Equalizer)
GEQ_PLUGIN_URI = "http://moddevices.com/plugins/caps/Eq10HP"

# RoomFit (room correction) is the EqNp plugin at EQLevel 2, not the user PEQ
# at EQLevel 1. RoomCorrGet reports EQStat Off while RoomFit is on.
ROOM_CORRECTION_EQ_LEVEL = 2

# PEQ band letters (10 active bands: a-j; k-l exist but default to Off)
PEQ_BAND_LETTERS = ("a", "b", "c", "d", "e", "f", "g", "h", "i", "j")

# PEQ default frequencies by band letter (1-octave spacing)
PEQ_DEFAULT_FREQUENCIES: dict[str, float] = {
    "a": 31.25,
    "b": 62.5,
    "c": 125.0,
    "d": 250.0,
    "e": 500.0,
    "f": 1000.0,
    "g": 2000.0,
    "h": 4000.0,
    "i": 8000.0,
    "j": 16000.0,
}

# PEQ filter mode values
PEQ_MODE_OFF = -1
PEQ_MODE_LOW_SHELF = 0
PEQ_MODE_PEAK = 1
PEQ_MODE_HIGH_SHELF = 2

# PEQ parameter ranges
PEQ_FREQ_MIN = 10.0
PEQ_FREQ_MAX = 22000.0
PEQ_Q_MIN = 0.01
PEQ_Q_MAX = 24.0
PEQ_GAIN_MIN = -12.0
PEQ_GAIN_MAX = 12.0

# PEQ parameter defaults
PEQ_DEFAULT_MODE = PEQ_MODE_PEAK
PEQ_DEFAULT_Q = 0.25
PEQ_DEFAULT_GAIN = 0.0

# PEQ channel mode values
PEQ_CHANNEL_MODE_STEREO = "Stereo"
PEQ_CHANNEL_MODE_LR = "L/R"

# Subwoofer setting constants
SUBWOOFER_CROSSOVER_MIN = 30
SUBWOOFER_CROSSOVER_MAX = 250
SUBWOOFER_LEVEL_MIN = -15
SUBWOOFER_LEVEL_MAX = 15
SUBWOOFER_DELAY_MIN = -200
SUBWOOFER_DELAY_MAX = 200
SUBWOOFER_PHASE_0 = 0
SUBWOOFER_PHASE_180 = 180

# MCU tone controls over the UART passthrough (see api/mcu_eq.py)
MCU_EQ_LEVEL_MIN = -5
MCU_EQ_LEVEL_MAX = 5

# Audio output mode constants
# Based on real-world device testing (Issue #160) and official WiiM API documentation:
# hardware field values: 1=SPDIF, 2=AUX, 3=COAX, 4=varies by device, 7=varies, 8=USB
# source field: 0=BT disabled, 1=BT active (Bluetooth output uses source field)
# audiocast field: 0=DLNA disabled, 1=DLNA active
# NOTE: Mode 0 exists in practice but not documented in official API
# NOTE: WiiM Ultra mode 4: source=0 = Headphone Out, source=1 = Bluetooth Out (Issue #86)
# NOTE: Mode 7 is overloaded: Amp Ultra HDMI ARC (Issue #122); Sound / Sound Lite
#        Speaker Out (AUDIO_OUTPUT_SPEAKER_MODE, hardware=7, source=0; BT is source=1)
#        (wiim #270). The static MAP defaults to HDMI Out; Player.audio_output_mode
#        uses the hardware catalog for Speaker Out.
# NOTE: USB Out is mode 8 (confirmed on WiiM Ultra, Issue #160). Mode 6 was incorrectly
#        documented in the WiiM API spec; modes 5-7 all revert to mode 4 on Ultra.
AUDIO_OUTPUT_MODE_LINE_OUT = 0  # Undocumented but works on WiiM devices
AUDIO_OUTPUT_MODE_SPDIF_OUT = 1  # AUDIO_OUTPUT_SPDIF_MODE (Optical/TOSLINK)
AUDIO_OUTPUT_MODE_AUX_OUT = 2  # AUDIO_OUTPUT_AUX_MODE (Line Out/Auxiliary/RCA)
AUDIO_OUTPUT_MODE_COAX_OUT = 3  # AUDIO_OUTPUT_COAX_MODE (Coaxial)
AUDIO_OUTPUT_MODE_BLUETOOTH_OUT = 4  # Bluetooth Out (or Headphone Out on Ultra with source=0)
AUDIO_OUTPUT_MODE_HDMI_OUT = 7  # HDMI ARC output (WiiM Amp Ultra)
AUDIO_OUTPUT_MODE_SPEAKER_OUT = 7  # Speaker Out (WiiM Sound / Sound Lite); same int as HDMI
AUDIO_OUTPUT_MODE_USB_OUT = 8  # USB Out (confirmed on WiiM Ultra, Issue #160)

# getSoundCardModeSupportList ``mode`` string → (friendly name, setAudioOutputHardwareMode integer).
# Mode 7 is Speaker Out only when the row says SPEAKER. HDMI has no captured mode string.
# Index in that list is a row number, not this integer.
_SOUND_CARD_MODE_ROWS: tuple[tuple[str, str, int], ...] = (
    ("AUDIO_OUTPUT_SPDIF_MODE", "Optical Out", AUDIO_OUTPUT_MODE_SPDIF_OUT),
    ("AUDIO_OUTPUT_AUX_MODE", "Line Out", AUDIO_OUTPUT_MODE_AUX_OUT),
    ("AUDIO_OUTPUT_COAX_MODE", "Coax Out", AUDIO_OUTPUT_MODE_COAX_OUT),
    ("AUDIO_OUTPUT_PHONE_JACK_MODE", "Headphone Out", AUDIO_OUTPUT_MODE_BLUETOOTH_OUT),
    ("AUDIO_OUTPUT_SPEAKER_MODE", "Speaker Out", AUDIO_OUTPUT_MODE_SPEAKER_OUT),
    ("AUDIO_OUTPUT_UAC_CARD_MODE", "USB Out", AUDIO_OUTPUT_MODE_USB_OUT),
)
SOUND_CARD_MODE_TO_NAME: dict[str, str] = {mode: name for mode, name, _number in _SOUND_CARD_MODE_ROWS}

# Legacy aliases for backward compatibility
AUDIO_OUTPUT_MODE_OPTICAL_OUT = AUDIO_OUTPUT_MODE_SPDIF_OUT
AUDIO_OUTPUT_MODE_LINE_OUT_2 = AUDIO_OUTPUT_MODE_AUX_OUT

# Audio output mode mapping (mode integer -> friendly name)
# Note: Mode 4 defaults to "Bluetooth Out" but is context-dependent on Ultra devices
# (see audio_output_mode property for special Ultra handling)
# Note: Mode 7 defaults to "HDMI Out" but is Speaker Out on Sound / Sound Lite
AUDIO_OUTPUT_MODE_MAP: dict[int, str] = {
    AUDIO_OUTPUT_MODE_LINE_OUT: "Line Out",  # Mode 0 - undocumented
    AUDIO_OUTPUT_MODE_SPDIF_OUT: "Optical Out",  # Mode 1 - SPDIF
    AUDIO_OUTPUT_MODE_AUX_OUT: "Line Out",  # Mode 2 - AUX (primary line out)
    AUDIO_OUTPUT_MODE_COAX_OUT: "Coax Out",  # Mode 3 - COAX
    AUDIO_OUTPUT_MODE_BLUETOOTH_OUT: "Bluetooth Out",  # Mode 4 - default mapping
    6: "USB Out",  # Mode 6 - legacy/doc mapping (kept for backward compat reading)
    AUDIO_OUTPUT_MODE_HDMI_OUT: "HDMI Out",  # Mode 7 - HDMI ARC (WiiM Amp Ultra)
    AUDIO_OUTPUT_MODE_USB_OUT: "USB Out",  # Mode 8 - USB (confirmed on WiiM Ultra, Issue #160)
}

# Reverse mapping (friendly name -> mode integer)
# Maps to mode 2 (AUX) as primary line out per API docs
AUDIO_OUTPUT_MODE_NAME_TO_INT: dict[str, int] = {
    "line out": AUDIO_OUTPUT_MODE_AUX_OUT,  # Map to mode 2 (AUX) per API
    "lineout": AUDIO_OUTPUT_MODE_AUX_OUT,
    "aux": AUDIO_OUTPUT_MODE_AUX_OUT,
    "aux out": AUDIO_OUTPUT_MODE_AUX_OUT,
    "optical out": AUDIO_OUTPUT_MODE_SPDIF_OUT,  # Mode 1 (SPDIF)
    "optical": AUDIO_OUTPUT_MODE_SPDIF_OUT,
    "spdif": AUDIO_OUTPUT_MODE_SPDIF_OUT,
    "spdif out": AUDIO_OUTPUT_MODE_SPDIF_OUT,
    "coax out": AUDIO_OUTPUT_MODE_COAX_OUT,  # Mode 3
    "coax": AUDIO_OUTPUT_MODE_COAX_OUT,
    "coaxial": AUDIO_OUTPUT_MODE_COAX_OUT,
    "headphone out": AUDIO_OUTPUT_MODE_BLUETOOTH_OUT,  # Mode 4 (uses special handling for Ultra)
    "headphone": AUDIO_OUTPUT_MODE_BLUETOOTH_OUT,
    "headphones": AUDIO_OUTPUT_MODE_BLUETOOTH_OUT,
    "bluetooth out": AUDIO_OUTPUT_MODE_BLUETOOTH_OUT,  # Mode 4
    "bluetooth": AUDIO_OUTPUT_MODE_BLUETOOTH_OUT,
    "usb out": AUDIO_OUTPUT_MODE_USB_OUT,  # Mode 8 (confirmed on WiiM Ultra, Issue #160)
    "usb": AUDIO_OUTPUT_MODE_USB_OUT,
    "hdmi out": AUDIO_OUTPUT_MODE_HDMI_OUT,  # Mode 7 (WiiM Amp Ultra)
    "hdmi": AUDIO_OUTPUT_MODE_HDMI_OUT,
    "hdmi arc": AUDIO_OUTPUT_MODE_HDMI_OUT,
    "speaker out": AUDIO_OUTPUT_MODE_SPEAKER_OUT,  # Mode 7 (WiiM Sound / Sound Lite)
    "speaker": AUDIO_OUTPUT_MODE_SPEAKER_OUT,
}


# devName is the option label only when it is one of these. A USB DAC's product
# string is not a stable name, so that row stays "USB Out".
_OUTPUT_LABEL_BY_FOLD: dict[str, str] = {
    "line out": "Line Out",
    "optical out": "Optical Out",
    "coax out": "Coax Out",
    "headphone out": "Headphone Out",
    "speaker out": "Speaker Out",
    "usb out": "USB Out",
    "hdmi out": "HDMI Out",
}


def sound_card_output_options(rows: list[Any]) -> list[tuple[str, int]]:
    """``(label, set integer)`` for known sound-card rows, in device order.

    The integer comes from the ``mode`` string. ``devName`` supplies the label
    when it is a known name, so a WiiM Amp (``WiiM_AMP``, firmware 5.0) shows
    Speaker Out and ``setAudioOutputHardwareMode`` sends 2. A speaker-mode row
    shows Speaker Out and sends 7.
    """
    mode_to_number = {mode: number for mode, _name, number in _SOUND_CARD_MODE_ROWS}
    options: list[tuple[str, int]] = []
    seen: set[str] = set()
    for row in rows:
        mode = getattr(row, "mode", None)
        card = getattr(row, "sound_card", None)
        dev_name = getattr(card, "dev_name", None) if card is not None else None
        number = mode_to_number.get(mode) if isinstance(mode, str) else None
        if number is None or not isinstance(mode, str):
            continue
        label = SOUND_CARD_MODE_TO_NAME[mode]
        if isinstance(dev_name, str):
            known = _OUTPUT_LABEL_BY_FOLD.get(dev_name.strip().casefold())
            if known:
                label = known
        if label in seen:
            continue
        seen.add(label)
        options.append((label, number))
    return options


def output_mode_int_for_probed_name(name: str, rows: list[Any]) -> int | None:
    """Set integer for a probed option label, or None when the list has no such row."""
    key = name.strip().casefold()
    for label, number in sound_card_output_options(rows):
        if label.casefold() == key:
            return number
    return None


def hardware_name_from_sound_card_rows(mode_int: int, rows: list[Any]) -> str | None:
    """Label for the current hardware integer from the rows this device reported."""
    for label, number in sound_card_output_options(rows):
        if number == mode_int:
            return label
    return None


# Alarm trigger types (WiiM devices only)
ALARM_TRIGGER_CANCEL = 0
ALARM_TRIGGER_ONCE = 1
ALARM_TRIGGER_DAILY = 2
ALARM_TRIGGER_WEEKLY = 3
ALARM_TRIGGER_WEEKLY_BITMASK = 4
ALARM_TRIGGER_MONTHLY = 5

# Alarm operations (WiiM devices only)
ALARM_OP_SHELL = 0
ALARM_OP_PLAYBACK = 1
ALARM_OP_STOP = 2

# LED Control endpoints
API_ENDPOINT_LED = "/httpapi.asp?command=setLED:"
API_ENDPOINT_LED_BRIGHTNESS = "/httpapi.asp?command=setLEDBrightness:"

# Arylic-specific LED commands (experimental - based on user research)
# Arylic devices use different LED command format: MCU+PAS+RAKOIT:LED:
# Documentation: https://github.com/mjcumming/wiim/issues/55
API_ENDPOINT_ARYLIC_LED = "/httpapi.asp?command=MCU+PAS+RAKOIT:LED:"
API_ENDPOINT_ARYLIC_LED_BRIGHTNESS = "/httpapi.asp?command=MCU+PAS+RAKOIT:LEDBRIGHTNESS:"

__all__ = [
    "AUDIO_OUTPUT_MODE_LINE_OUT",
    "AUDIO_OUTPUT_MODE_SPDIF_OUT",
    "AUDIO_OUTPUT_MODE_AUX_OUT",
    "AUDIO_OUTPUT_MODE_OPTICAL_OUT",  # Legacy alias
    "AUDIO_OUTPUT_MODE_LINE_OUT_2",  # Legacy alias
    "AUDIO_OUTPUT_MODE_COAX_OUT",
    "AUDIO_OUTPUT_MODE_BLUETOOTH_OUT",
    "AUDIO_OUTPUT_MODE_USB_OUT",
    "AUDIO_OUTPUT_MODE_HDMI_OUT",
    "AUDIO_OUTPUT_MODE_SPEAKER_OUT",
    "AUDIO_OUTPUT_MODE_MAP",
    "AUDIO_OUTPUT_MODE_NAME_TO_INT",
    "WIIM_CA_CERT",
    "AUDIO_PRO_CLIENT_CERT",
    "VENDOR_WIIM",
    "VENDOR_ARYLIC",
    "VENDOR_AUDIO_PRO",
    "VENDOR_LINKPLAY_GENERIC",
    "STATUS_MAP",
    "MODE_MAP",
    "EQ_NUMERIC_MAP",
    "DEFAULT_PORT",
    "DEFAULT_TIMEOUT",
    "API_ENDPOINT_STATUS",
    "API_ENDPOINT_PLAYER_STATUS",
    "API_ENDPOINT_METADATA",
    "API_ENDPOINT_PLAY",
    "API_ENDPOINT_PAUSE",
    "API_ENDPOINT_STOP",
    "API_ENDPOINT_NEXT",
    "API_ENDPOINT_PREV",
    "API_ENDPOINT_VOLUME",
    "API_ENDPOINT_MUTE",
    "API_ENDPOINT_SEEK",
    "API_ENDPOINT_DEVICE_INFO",
    "API_ENDPOINT_FIRMWARE",
    "API_ENDPOINT_DEBUG_INFO",
    "API_ENDPOINT_GROUP_SLAVES",
    "API_ENDPOINT_GROUP_EXIT",
    "API_ENDPOINT_EQ_GET",
    "API_ENDPOINT_EQ_STATUS",
    "API_ENDPOINT_EQ_LIST",
    "API_ENDPOINT_EQ_PRESET",
    "API_ENDPOINT_EQ_CUSTOM",
    "API_ENDPOINT_EQ_ON",
    "API_ENDPOINT_EQ_OFF",
    "API_ENDPOINT_GROUP_KICK",
    "API_ENDPOINT_GROUP_SLAVE_MUTE",
    "API_ENDPOINT_GROUP_SLAVE_VOLUME",
    "API_ENDPOINT_GROUP_SLAVE_CHANNEL",
    "EQ_PRESET_MAP",
    "EQ_NUMERIC_MAP",
    "API_ENDPOINT_PRESET_INFO",
    "API_ENDPOINT_PRESET",
    "API_ENDPOINT_AUDIO_OUTPUT_STATUS",
    "API_ENDPOINT_AUDIO_OUTPUT_SET",
    "API_ENDPOINT_GET_SOUND_CARD_MODE_SUPPORT_LIST",
    "API_ENDPOINT_SET_OUTPUT_CHANNEL",
    "API_ENDPOINT_GET_CHANNEL_MODE",
    "API_ENDPOINT_SET_CHANNEL_MODE",
    "OUTPUT_CHANNEL_STEREO",
    "OUTPUT_CHANNEL_LEFT",
    "OUTPUT_CHANNEL_RIGHT",
    "OUTPUT_CHANNEL_MAP",
    "CHANNEL_MODE_MAP",
    "API_ENDPOINT_LED",
    "API_ENDPOINT_LED_BRIGHTNESS",
    "API_ENDPOINT_ARYLIC_LED",
    "API_ENDPOINT_ARYLIC_LED_BRIGHTNESS",
    "API_ENDPOINT_DISPLAY_CONFIG",
    "API_ENDPOINT_GET_DISPLAY_CONFIG",
    "API_ENDPOINT_GET_AUDIO_INPUT_ENABLE",
    "API_ENDPOINT_GET_MODE_RENAME",
    "API_ENDPOINT_GET_ACOUSTIC_CAPABILITY",
    "API_ENDPOINT_GET_ALL_ROUTINES",
    "DISPLAY_BRIGHTNESS_MIN",
    "DISPLAY_BRIGHTNESS_MAX",
    "DISPLAY_DEFAULT_BRIGHTNESS",
    "API_ENDPOINT_SET_ALARM",
    "API_ENDPOINT_GET_ALARM",
    "API_ENDPOINT_ALARM_STOP",
    "API_ENDPOINT_TIME_SYNC",
    "API_ENDPOINT_SET_SHUTDOWN",
    "API_ENDPOINT_GET_SHUTDOWN",
    "ALARM_TRIGGER_CANCEL",
    "ALARM_TRIGGER_ONCE",
    "ALARM_TRIGGER_DAILY",
    "ALARM_TRIGGER_WEEKLY",
    "ALARM_TRIGGER_WEEKLY_BITMASK",
    "ALARM_TRIGGER_MONTHLY",
    "ALARM_OP_SHELL",
    "ALARM_OP_PLAYBACK",
    "ALARM_OP_STOP",
    "PLAY_MODE_NORMAL",
    "PLAY_MODE_REPEAT_ALL",
    "PLAY_MODE_REPEAT_ONE",
    "PLAY_MODE_SHUFFLE",
    "PLAY_MODE_SHUFFLE_REPEAT_ALL",
    # Subwoofer endpoints and constants
    "API_ENDPOINT_SUBWOOFER_STATUS",
    "API_ENDPOINT_SUBWOOFER_SET",
    "API_ENDPOINT_BLE_REMOTE_STATUS",
    "AUDIO_OUTPUT_NAME_DLNA_OUT",
    "API_ENDPOINT_AUDIO_CAST_SERVICE_ON",
    "API_ENDPOINT_AUDIO_CAST_SERVICE_OFF",
    "API_ENDPOINT_AUDIO_CAST_SPEAKER_LIST",
    "API_ENDPOINT_STREAM_SERVICES_CAPABILITY",
    "API_ENDPOINT_AUDIO_CAST_SPEAKER_ENABLE",
    "API_ENDPOINT_AUDIO_CAST_SPEAKER_DISABLE",
    "API_ENDPOINT_REMOTE_VOLUME_STEP_GET",
    "API_ENDPOINT_REMOTE_VOLUME_STEP_SET",
    "SUBWOOFER_CROSSOVER_MIN",
    "SUBWOOFER_CROSSOVER_MAX",
    "SUBWOOFER_LEVEL_MIN",
    "SUBWOOFER_LEVEL_MAX",
    "SUBWOOFER_DELAY_MIN",
    "SUBWOOFER_DELAY_MAX",
    "SUBWOOFER_PHASE_0",
    "SUBWOOFER_PHASE_180",
    "MCU_EQ_LEVEL_MIN",
    "MCU_EQ_LEVEL_MAX",
    # PEQ (Parametric EQ) endpoints and constants
    "API_ENDPOINT_PEQ_GET_BAND",
    "API_ENDPOINT_PEQ_GET_SOURCE_BAND",
    "API_ENDPOINT_PEQ_SET_BAND",
    "API_ENDPOINT_PEQ_SET_SOURCE_BAND",
    "API_ENDPOINT_PEQ_CHANGE_FX",
    "API_ENDPOINT_PEQ_CHANGE_SOURCE_FX",
    "API_ENDPOINT_PEQ_SOURCE_OFF",
    "API_ENDPOINT_PEQ_GET_LIST",
    "API_ENDPOINT_PEQ_GET_NEW_LIST",
    "API_ENDPOINT_PEQ_SAVE",
    "API_ENDPOINT_PEQ_SOURCE_SAVE",
    "API_ENDPOINT_PEQ_LOAD",
    "API_ENDPOINT_PEQ_SOURCE_LOAD",
    "API_ENDPOINT_PEQ_DELETE",
    "API_ENDPOINT_PEQ_RENAME",
    "API_ENDPOINT_PEQ_SET_CHANNEL_MODE",
    "PEQ_PLUGIN_URI",
    "PEQ_BAND_LETTERS",
    "PEQ_DEFAULT_FREQUENCIES",
    "PEQ_MODE_OFF",
    "PEQ_MODE_LOW_SHELF",
    "PEQ_MODE_PEAK",
    "PEQ_MODE_HIGH_SHELF",
    "PEQ_FREQ_MIN",
    "PEQ_FREQ_MAX",
    "PEQ_Q_MIN",
    "PEQ_Q_MAX",
    "PEQ_GAIN_MIN",
    "PEQ_GAIN_MAX",
    "PEQ_DEFAULT_MODE",
    "PEQ_DEFAULT_Q",
    "PEQ_DEFAULT_GAIN",
    "PEQ_CHANNEL_MODE_STEREO",
    "PEQ_CHANNEL_MODE_LR",
]
