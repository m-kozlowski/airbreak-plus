#!/usr/bin/env python3

# This work was not produced in affiliation with any of the device manufactures and is,
# and is intended to be, an independent, third-party research project.
#
# This work is presented for research and educational purposes only. Any use or reproduction
# of this work is at your sole risk. The work is provided "as is" and "as available", and without
# warranties of any kind, whether express or implied, including, but not limited to, implied
# warranties of merchantability, non-infringement of third party rights, or fitness for a
# particular purpose.
#
# See LICENSE in main repository for distribution license and additional restrictions.

import argparse
import datetime
import fnmatch
import json
import os
import re
import struct
import subprocess
import sys

from lib.as11_conf_discovery import discover_rpc_json_permission_count
from lib.as11_firmware import S11Firmware, openfgbl_version
from lib.as11_patch_versions import AS11_FGBL_PATCH_VERSIONS, AS11_PATCH_VERSIONS
from lib.compiled_payload import CompiledPayloadMixin, CompiledPayloadOccupied, CompiledPayloadUnavailable
from lib.patch_runner import (
    PatchOutcome, PatchVersionUnavailable, apply_patch_phases, apply_reported_patch, exit_with,
    run_main, run_unreported_step)
from lib import patch_options
from lib.as11_patch_options import RPC_DATAITEM_PERMISSION_FLAGS


def airbreak_version():
    """Return the release label embedded in AirbreakInfo."""
    override = os.environ.get("AIRBREAK_VERSION")
    if override:
        return override

    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        return subprocess.check_output(["git", "-C", repo, "describe", "--tags", "--always", "--dirty"], stderr=subprocess.DEVNULL, universal_newlines=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def airbreak_build_timestamp():
    """Return the UTC time embedded in the patched image manifest."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch is None:
        stamp = datetime.datetime.now(datetime.timezone.utc)
    else:
        stamp = datetime.datetime.fromtimestamp(
            int(epoch), datetime.timezone.utc
        )
    return stamp.isoformat(timespec="seconds").replace("+00:00", "Z")


def airbreak_patch_name(name):
    """Return a patch name without the CLI switch prefix."""
    return name[6:] if name.startswith("patch-") else name


# Mode bit, APPL setting prefix, RPC profile node, supported-by-patcher flag.
THERAPY_MODES = (
    (0, "Cpap", "CpapProfile", True),
    (1, "AutoSet", "AutoSetProfile", True),
    (2, "HerAuto", "AutoSetForHerProfile", True),
    (3, "Spont", "SpontProfile", True),
    (4, "ST", "STProfile", True),
    (5, "Timed", "TimedProfile", True),
    (6, "VAuto", "VAutoProfile", True),
    (7, "ASV", "ASVProfile", True),
    (8, "ASVAuto", "ASVAutoProfile", True),
    # iVAPS requires HeightDisplayUnit, PHI, HeightFeature and PHT descriptor fix
    (9, "iVAPS", "iVAPSProfile", True),
    (10, "PAC", "PACProfile", True),
)

# Override built-in defaults for selected settings.
DEFAULT_SETTINGS = (
    # Entries may use long names, short names, or numeric var IDs. The
    # default writer handles g2 numeric and g5 enum records.
    ("RampEnablePatientAccess", 1),
    ("EprEnablePatientAccess", 1),
    ("Language", 0),
    ("TemperatureUnit", 0),
    ("MaskType", 0),
    ("TubeType", 0),
    ("PatientView", 1),
    ("ClinicalConfirmation", 0),
    ("EprType", 1),
    ("TSS", 0),  # Treatment screen style: Dots, PressureBar, FlowBar
)

# Standalone enum masks that are useful but not tied to therapy profiles.
UNLOCKED_ENUM_SETTING_NAMES = (
    "AET",  # Respiratory event types: include apnea subtypes, RERA and CSR
    "HeightDisplayUnit",
    "ZRM",  # FGState: include LearnTargets
)

# Some sensitivity settings have separate DataItems for list, percentage, and
# split-screen presentation. Firmware callbacks keep these aliases in sync;
# all aliases need matching option masks when the source setting is unlocked.
ENUM_SETTING_MIRRORS = {
    "Cpap-TriggerSensitivity": ("C12",),
    "Spont-CycleSensitivity": ("Z18", "Z19"),
    "Spont-TriggerSensitivity": ("Z07",),
    "ST-CycleSensitivity": ("XAX", "XAS"),
    "ST-TriggerSensitivity": ("ZU2",),
    "iVAPS-CycleSensitivity": ("VCV", "VCP"),
    "iVAPS-TriggerSensitivity": ("VAQ",),
    "PAC-TriggerSensitivity": ("PAQ",),
}

# Method permissions set by patch-rpc-permissions. The outer key is the method,
# and each nested map assigns the permission state for one or more VCIDs.
DEFAULT_RPC_METHOD_PERMISSIONS = {
    "SetDateTime": {
        0x0396: True,
    },
    "ApplyUpgrade": {
        0x0396: True,
        # 0x0780: False,
        # 0x0788: False,
    },
    # "GetLedStatus": {0x0396: True},
    # "SetNextPowerUpDateTime": {0x0396: True},
    "ResetDevice": {0x0396: True},
    # "StoreSecurityData": {0x0396: True},
    # "VerifySecurityData": {0x0396: True},
    # "ClearAutoConnectList": {0x0396: True},
    # Cellular upgrade blocking is opt-in.
    # "InitiateUpgrade": {0x0780: False, 0x0788: False},
    # "UpgradeDataBlock": {0x0780: False, 0x0788: False},
    # "CheckUpgradeFile": {0x0780: False, 0x0788: False},
    # "ApplyAuthenticatedUpgrade": {0x0780: False, 0x0788: False},
}

# DataItem permissions set by patch-rpc-permissions. Targets may be long names,
# short tags, or numeric var IDs. Unspecified descriptor flags are preserved.
DEFAULT_RPC_DATAITEM_PERMISSIONS = {
    "WUP": {
        "RPC": True,
        "RPW": True,
    },
}

# Known RPC permission selector values
KNOWN_RPC_PERMISSION_VCIDS = (
    0x0380,  # CAN small JSON-RPC lane, 600-byte buffer; paired with host 0x0381
    0x0382,  # CAN large/service JSON-RPC lane, 7650-byte buffer; paired with host 0x0383
    0x0390,  # BLE plaintext small session lane, 600-byte buffer; paired with host 0x0391
    0x0392,  # BLE plaintext large session lane, 7650-byte buffer; paired with host 0x0393
    0x0394,  # BLE encrypted small RPC lane, 632-byte buffer; paired with host 0x0395
    0x0396,  # BLE encrypted large RPC lane, 7682-byte buffer; paired with host 0x0397
    0x0398,  # no endpoint-catalog transport row found
    0x0780,  # Cellular application's internal NCP lane; paired with 0x0781
    0x0788,  # Cellular application's internal JSON-RPC lane; paired with 0x0789
)

# RPC method names known from AS11 firmware dispatch tables. Used only to
# locate the moving method->command-id table; patch defaults live above
KNOWN_RPC_METHODS = (
    "GetVersion",
    "EnterTherapy",
    "EnterStandby",
    "SubscribeEvent",
    "GetDateTime",
    "SetDateTime",
    "EnterMaskFit",
    "Get",
    "Set",
    "GetRtcAndSystemClocks",
    "StartKeyExchange",
    "ConfirmKeyExchange",
    "RequestSession",
    "CheckSessionIntegrity",
    "GenerateAuthCode",
    "ClearAutoConnectList",
    "StartStream",
    "DiscardPairKey",
    "StartSpool",
    "PullSpoolFragments",
    "CheckLcdText",
    "CheckLcdBitmap",
    "CheckLcdWindow",
    "CheckLcdRectFilled",
    "CheckLcdLine",
    "ShowAllMenuListItems",
    "GetBitmapInfo",
    "InsertSdCard",
    "RemoveSdCard",
    "InitiateUpgrade",
    "UpgradeDataBlock",
    "CheckUpgradeFile",
    "ApplyUpgrade",
    "ApplyAuthenticatedUpgrade",
    "EnterTest",
    "EnterTestDrive",
    "EraseData",
    "ResetDevice",
    "StoreSecurityData",
    "VerifySecurityData",
    "GetLedStatus",
    "SetNextPowerUpDateTime",
    "InjectLoggedEvent",
    "EnableSecurity",
)

# GUI/config descriptors that must stay hidden even when activating tables.
BLACKLISTED_SETTING_PATTERNS = (
    # "HeightDisplayUnit",
    # "LearnMode",
    # "LearnTargets*",
    "*RampDown*",
    # "PHI",  # iVAPS-PatientHeight, inches
    # "iVAPS-*",
    # "PAC-*",
    "MaxRampTime",
)

# Non-mode APPL/RPC JSON profile nodes tied to hidden experimental features.
BLACKLISTED_FEATURE_PROFILE_NODE_NAMES = (
    # "HeightFeature",
    "RampDownFeature",
)

# g5 selectors whose option masks gate the available therapy modes.
MODE_SELECTOR_NAMES = (
    "MOP",
    "GOM",
    "TOM",
)

AS11_VID_SPOOF_PAYLOAD = "as11_vid_spoof"

AS11_MOP_CALLBACK_DISPATCHER_PAYLOAD = "as11_mop_callback_dispatcher"

AS11_RPC_DISPATCHER_PAYLOAD = "as11_rpc_dispatcher"

AS11_ASV_BACKUP_RATE_PAYLOAD = "as11_asv_backup_rate"

AS11_CUSTOM_SETTINGS_PAYLOAD = "as11_custom_settings"

AS11_HEADER_CLOCK_PAYLOAD = "as11_header_clock"

AS11_AIRBREAK_INFO_PAYLOAD = "as11_airbreak_info"

AS11_CELLULAR_DOWNLOAD_PAYLOAD = "as11_cellular_download"
AS11_CLOUD_STAGE_PAYLOAD = "as11_cloud_stage"
AS11_SCREEN_KEEP_AWAKE_PAYLOAD = "as11_screen_keep_awake"
AS11_SCROLL_ANIMATION_PAYLOAD = "as11_scroll_animation"
AS11_FLOW_WAVE_PAYLOAD = "as11_flow_wave"
AS11_BLE_OXI_FALLBACK_PAYLOAD = "as11_ble_oxi_fallback"
AS11_THERAPY_SCREEN_STYLE_PAYLOAD = "as11_therapy_screen_style"
TSS_AUTO = 3


class S11FirmwarePatches(CompiledPayloadMixin):
    """Patch methods for S11 firmware."""

    PAYLOAD_LAYOUT_TEMPLATE = "as11_payload_layout_%s.tsv"
    FGBL_PAYLOAD_LAYOUT_TEMPLATE = "as11_fgbl_payload_layout_%s.tsv"
    PAYLOAD_BUILD_COMMAND = "make as11-binaries"
    CUSTOM_MENU_SECTIONS = {
        "therapy": 0,
        "comfort": 1,
        "accessories": 2,
        "options": 3,
        "configuration": 4,
    }
    CUSTOM_SETTING_RECLAIM_POOLS = {
        "reminders": {
            "stock_feature": "Reminders",
            "resources": (
                "RIF", "RIM", "RIT", "RIC",
                "RDF", "RDM", "RDT", "RDH",
                "RTF", "RTM", "RTT", "RTH",
            ),
            "handler": "_custom_settings_reclaim_reminders",
        },
    }
    CUSTOM_MENU_FACTORY_SYMBOLS = {
        "text_value": "custom_menu_text_value_factory",
        "enum": "custom_menu_enum_factory",
    }

    def __init__(self, asf, rpc_method_permissions=None, rpc_dataitem_permissions=None, cloud_firmware_change_mode="metadata",
                 backlight_threshold_low=10, backlight_threshold_high=19,
                 backlight_low=20, backlight_high=100, backlight_delay_ms=3000, header_clock_usage="PPD",
                 startup_logo=4):
        self.asf = asf
        self._init_compiled_payloads()
        self.mop_callback_handlers = []
        self.mop_callback_handler_seen = set()
        self.mop_callback_dispatcher_context = None
        self.mop_callback_dispatcher_outcome = None
        self.rpc_objects = []
        self.rpc_object_seen = set()
        self.rpc_dispatcher_context = None
        self.rpc_dispatcher_outcome = None
        self.custom_settings_enabled = False
        self.enabled_custom_settings_features = set()
        self.custom_setting_claims = {}
        self.custom_setting_bindings = []
        self.custom_reclaim_pools = set()
        self.custom_menu_entries = []
        self.custom_texts = {}
        self.custom_enum_label_requests = {}
        self.storage_member_requests = {}
        self.airbreak_info_enabled = False
        self.patch_outcomes = {}
        self.claimed_dataitems = {}
        self.disabled_stock_features = set()
        self.rpc_method_permission_rules = DEFAULT_RPC_METHOD_PERMISSIONS if rpc_method_permissions is None else rpc_method_permissions
        self.rpc_dataitem_permission_rules = DEFAULT_RPC_DATAITEM_PERMISSIONS if rpc_dataitem_permissions is None else rpc_dataitem_permissions
        self.cloud_firmware_change_mode = cloud_firmware_change_mode
        self.header_clock_usage = header_clock_usage
        self.startup_logo_id = startup_logo
        self.backlight_settings = (backlight_threshold_low, backlight_threshold_high,
                                   backlight_low, backlight_high, backlight_delay_ms)

    def _payload_version_key(self, region=None):
        region = "APPL" if region is None else region
        if region == "APPL":
            return self.asf.appx_version_key()
        if region == "FGBL":
            match = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:\.|$)", self.asf.bid)
            if match is not None:
                return "_".join(match.groups())
        raise ValueError("cannot derive %s payload version" % region)

    def _payload_version_supported(self, region=None):
        if region == "FGBL":
            return self.asf.has_fgbl and any(
                self.asf.bid == version["bid"] for version in AS11_FGBL_PATCH_VERSIONS.values()
            )
        return region in (None, "APPL") and self.asf.appx_version_key() in AS11_PATCH_VERSIONS

    def _payload_layout_template(self, region=None):
        region = "APPL" if region is None else region
        if region == "APPL":
            return self.PAYLOAD_LAYOUT_TEMPLATE
        if region == "FGBL":
            return self.FGBL_PAYLOAD_LAYOUT_TEMPLATE
        raise ValueError("cannot select %s payload layout" % region)

    def _payload_flash_range(self, region=None):
        region = "APPL" if region is None else region
        if region == "APPL":
            start = self.asf.FLASH_BASE + self.asf.APPL_OFF
            return start, start + self.asf.APPL_SIZE
        if region == "FGBL":
            start = self.asf.FLASH_BASE + self.asf.FGBL_OFF
            return start, start + self.asf.FGBL_SIZE
        raise ValueError("cannot select %s payload range" % region)

    def _patch_version_data(self, feature, ver=None):
        """Return version data or report why this patch cannot run."""
        ver = self._payload_version_key() if ver is None else ver
        version = AS11_PATCH_VERSIONS.get(ver)
        if version is None or feature not in version:
            raise PatchVersionUnavailable("%s is not ported to APPX %s" % (feature, ver))
        data = version[feature]
        if data is None:
            raise PatchVersionUnavailable("%s does not apply to APPX %s" % (feature, ver))
        return data

    def record_patch_outcome(self, name, outcome):
        """Record the current status of one enabled patch."""
        self.patch_outcomes[name] = outcome.status

    def patch_integrity_check(self):
        """Allow modified FGBL, CONF, and APPL to boot under FGBL 2.1."""
        if not self.asf.has_fgbl:
            return PatchOutcome.skip("FGBL unavailable in input image")
        if openfgbl_version(self.asf.bid) is not None:
            return PatchOutcome.skip("stock bootloader patch does not apply to OpenFGBL")
        version = self._payload_version_key("FGBL")
        version_data = AS11_FGBL_PATCH_VERSIONS.get(version)
        if (version_data is None or self.asf.bid != version_data["bid"] or
                "integrity_check" not in version_data):
            return PatchOutcome.skip(f"integrity check bypass unavailable for bootloader {self.asf.bid}")
        for address, before, after in version_data["integrity_check"]:
            self.asf.patch_exact(address, before, after)
        self.asf.boot_signatures_disabled = True
        return PatchOutcome.ok()

    def patch_ota_signature_check(self):
        """Allow OTA 0006 without sig on FGBL 2.1."""
        if not self.asf.has_fgbl:
            return PatchOutcome.skip("FGBL unavailable in input image")
        if openfgbl_version(self.asf.bid) is not None:
            return PatchOutcome.skip("stock bootloader patch does not apply to OpenFGBL")
        version = self._payload_version_key("FGBL")
        version_data = AS11_FGBL_PATCH_VERSIONS.get(version)
        if (version_data is None or self.asf.bid != version_data["bid"] or
                "ota_signature_check" not in version_data):
            return PatchOutcome.skip(f"Patch unavailable for bootloader {self.asf.bid}")
        if not self.asf.boot_signatures_disabled:
            raise ValueError("patch-ota-signature-check requires patch-integrity-check")
        self.asf.patch_exact(*version_data["ota_signature_check"])
        return PatchOutcome.ok()

    def patch_fgbl_service(self):
        """Add bootloader support for firmware dump and restore over CAN."""
        if not self.asf.has_fgbl:
            return PatchOutcome.skip("FGBL unavailable in input image")
        if openfgbl_version(self.asf.bid) is not None:
            return PatchOutcome.skip("stock bootloader patch does not apply to OpenFGBL")
        version = self._payload_version_key("FGBL")
        version_data = AS11_FGBL_PATCH_VERSIONS.get(version)
        if version_data is None or self.asf.bid != version_data["bid"]:
            return PatchOutcome.skip(f"FGBL service unavailable for bootloader {self.asf.bid}")
        if "integrity_check" in version_data and not self.asf.boot_signatures_disabled:
            raise ValueError("FGBL 2.1 service requires patch-integrity-check")
        prepared = {}
        for role in ("gate", "extension"):
            name = "as11_fgbl_service_" + role
            data, _, _ = self._load_versioned_payload(name, region="FGBL")
            try:
                prepared[role] = self._validate_payload(name, data, region="FGBL")
            except CompiledPayloadOccupied as exc:
                raise CompiledPayloadOccupied(
                    f"{exc}.\nRestore the stock FGBL ({self.asf.bid}) in a copy of the dump, "
                    "then patch the copy.\n"
                    "  python3 python/resmed_image.py replace device-dump.bin device-original.bin --fgbl reference.bin"
                ) from exc
        for payload in prepared.values():
            self._install_payload(payload)
        for hook in version_data["gate_hooks"]:
            self.asf.write_thumb2_bl_target(
                self.asf.ptr_to_off(hook), prepared["gate"].storage
            )
        self.asf.write_thumb2_bl_target(
            self.asf.ptr_to_off(version_data["dispatch_hook_storage"]),
            prepared["extension"].storage
        )
        return PatchOutcome.ok()

    def mop_callback_dispatcher_available(self):
        """OK, or SKIP with the reason the MOP callback dispatcher cannot be installed."""
        outcome = self._prepare_mop_callback_dispatcher()
        if outcome.status == "OK":
            return outcome
        summary = "MOP callback dispatcher unavailable"
        if outcome.summary:
            summary += ": " + outcome.summary
        return PatchOutcome.skip(summary)

    def mop_callback_register_handler(self, handler, name):
        """Register one feature handler to run after a MOP writeback.

        Raises when the dispatcher is unavailable. A patch that can be skipped
        checks mop_callback_dispatcher_available() before modifying the image.
        """
        if self._prepare_mop_callback_dispatcher().status != "OK":
            raise ValueError("%s: MOP callback dispatcher unavailable" % name)

        handler = int(handler) | 1
        if handler in self.mop_callback_handler_seen:
            return
        self.mop_callback_handler_seen.add(handler)
        self.mop_callback_handlers.append(handler)
        print("  MOP callback handler: %s at 0x%08X" % (name, handler))

    def patch_mop_callback_dispatcher(self):
        """Install the shared EnumDataItem writeback dispatcher."""
        if (self.mop_callback_dispatcher_outcome is not None and
                self.mop_callback_dispatcher_outcome.status != "OK"):
            return self.mop_callback_dispatcher_outcome
        if not self.mop_callback_handlers:
            return PatchOutcome.skip("no callback handlers registered")

        outcome = self._prepare_mop_callback_dispatcher()
        if outcome.status != "OK":
            return outcome

        context = self.mop_callback_dispatcher_context
        if len(self.mop_callback_handlers) > context["handler_capacity"]:
            raise ValueError(
                "mop_callback_dispatcher: too many handlers (%d; capacity %d)" %
                (len(self.mop_callback_handlers), context["handler_capacity"])
            )

        payload = context["payload"]
        handler_table = context["handler_table"]
        original = context["original"]
        start = context["start"]
        ver = context["version"]

        flash, _off = self._install_payload(payload)
        table_off = handler_table - self.asf.FLASH_BASE
        self.asf.write_u32(table_off, original)
        for index, handler in enumerate(self.mop_callback_handlers):
            self.asf.write_u32(table_off + (index + 1) * 4, handler)
        self.asf.write_u32(
            table_off + (len(self.mop_callback_handlers) + 1) * 4, 0xFFFFFFFF
        )
        self.asf.patch_exact(
            context["vtable_slot"], struct.pack("<I", original),
            struct.pack("<I", start | 1),
        )

        print(
            "  MOP callback dispatcher: build/%s_%s.bin (%dB) at 0x%08X" %
            (payload.name, ver, len(payload.data), flash)
        )
        print(
            "  EnumDataItem writeback: 0x%08X -> 0x%08X" %
            (original, start | 1)
        )
        return PatchOutcome.ok()

    def _prepare_mop_callback_dispatcher(self):
        """Resolve and validate the dispatcher without modifying the image."""
        if self.mop_callback_dispatcher_outcome is not None:
            return self.mop_callback_dispatcher_outcome

        ver = self._payload_version_key()
        try:
            anchors = self._patch_version_data("mop_callback_dispatcher", ver)
            data, _, elf_path = self._load_versioned_payload(AS11_MOP_CALLBACK_DISPATCHER_PAYLOAD)
        except (PatchVersionUnavailable, CompiledPayloadUnavailable) as exc:
            self.mop_callback_dispatcher_outcome = PatchOutcome.skip(str(exc))
            return self.mop_callback_dispatcher_outcome

        start = self._elf_symbol_addr(elf_path, "start")
        handler_table = self._elf_symbol_addr(
            elf_path, "mop_callback_handler_table"
        )
        handler_table_size = self._elf_symbol_size(
            elf_path, "mop_callback_handler_table"
        )
        if handler_table_size < 8 or handler_table_size % 4:
            raise ValueError(
                "mop_callback_dispatcher: invalid handler table size %d" %
                handler_table_size
            )

        original = anchors["writeback"] | 1
        vtable_slot = anchors["vtable_slot"]
        vtable_off = self.asf.ptr_to_off(vtable_slot)
        current = self.asf.u32(vtable_off)
        if current not in (original, start | 1):
            raise ValueError(
                "mop_callback_dispatcher: vtable slot contains 0x%08X, "
                "expected 0x%08X" % (current, original)
            )

        self.mop_callback_dispatcher_context = {
            "payload": self._validate_payload(AS11_MOP_CALLBACK_DISPATCHER_PAYLOAD, data),
            "handler_capacity": handler_table_size // 4 - 2,
            "handler_table": handler_table,
            "original": original,
            "start": start,
            "version": ver,
            "vtable_slot": vtable_slot,
        }
        self.mop_callback_dispatcher_outcome = PatchOutcome.ok()
        return self.mop_callback_dispatcher_outcome

    def rpc_dispatcher_available(self):
        """OK, or SKIP with the reason the RPC dispatcher cannot be installed."""
        outcome = self._prepare_rpc_dispatcher()
        if outcome.status == "OK":
            return outcome
        summary = "RPC dispatcher unavailable"
        if outcome.summary:
            summary += ": " + outcome.summary
        return PatchOutcome.skip(summary)

    def rpc_object_register(self, rpc_object, name):
        """Register one rpc_object_t with the shared named-object dispatcher.

        Raises when the dispatcher is unavailable. A provider checks
        rpc_dispatcher_available() before modifying the image.
        """
        if self._prepare_rpc_dispatcher().status != "OK":
            raise ValueError("%s: RPC dispatcher unavailable" % name)

        rpc_object = int(rpc_object)
        if rpc_object in self.rpc_object_seen:
            return
        self.rpc_object_seen.add(rpc_object)
        self.rpc_objects.append(rpc_object)
        print("  RPC object: %s at 0x%08X" % (name, rpc_object))

    @staticmethod
    def _rel32_target(address, value):
        displacement = value
        if displacement & 0x80000000:
            displacement -= 0x100000000
        return (address + displacement) & 0xFFFFFFFF

    def patch_rpc_dispatcher(self):
        """Install the shared JSON RPC named-object dispatcher."""
        if self.rpc_dispatcher_outcome is not None and self.rpc_dispatcher_outcome.status != "OK":
            return self.rpc_dispatcher_outcome
        if not self.rpc_objects:
            return PatchOutcome.skip("no RPC objects registered")

        outcome = self._prepare_rpc_dispatcher()
        if outcome.status != "OK":
            return outcome

        context = self.rpc_dispatcher_context
        payload = context["payload"]
        object_table = context["object_table"]
        object_capacity = context["object_capacity"]
        init_entry = context["init_entry"]
        original_entry = context["original_entry"]
        start = context["start"]
        ver = context["version"]
        if len(self.rpc_objects) > object_capacity:
            raise ValueError(
                "rpc_dispatcher: too many objects (%d; capacity %d)" %
                (len(self.rpc_objects), object_capacity)
            )

        flash, _off = self._install_payload(payload)
        table_off = object_table - self.asf.FLASH_BASE
        for index, rpc_object in enumerate(self.rpc_objects):
            self.asf.write_u32(table_off + index * 4, rpc_object)
        self.asf.write_u32(table_off + len(self.rpc_objects) * 4, 0xFFFFFFFF)

        replacement_entry = ((start | 1) - init_entry) & 0xFFFFFFFF
        self.asf.patch_exact(init_entry, struct.pack("<I", original_entry), struct.pack("<I", replacement_entry))
        print("  RPC dispatcher: build/%s_%s.bin (%dB) at 0x%08X" % (payload.name, ver, len(payload.data), flash))
        return PatchOutcome.ok()

    def _prepare_rpc_dispatcher(self):
        """Resolve and validate the dispatcher without modifying the image."""
        if self.rpc_dispatcher_outcome is not None:
            return self.rpc_dispatcher_outcome

        ver = self._payload_version_key()
        try:
            anchors = self._patch_version_data("rpc_dispatcher", ver)
            data, _, elf_path = self._load_versioned_payload(AS11_RPC_DISPATCHER_PAYLOAD)
        except (PatchVersionUnavailable, CompiledPayloadUnavailable) as exc:
            self.rpc_dispatcher_outcome = PatchOutcome.skip(str(exc))
            return self.rpc_dispatcher_outcome

        start = self._elf_symbol_addr(elf_path, "start")
        registry_ctor = self._elf_symbol_addr(elf_path, "rpc_profile_json_formatter_registry_ctor")
        object_table = self._elf_symbol_addr(elf_path, "rpc_object_table")
        object_table_size = self._elf_symbol_size(elf_path, "rpc_object_table")
        init_entry = anchors["init_entry"]
        init_off = self.asf.ptr_to_off(init_entry)
        original_entry = self.asf.u32(init_off)
        original_target = self._rel32_target(init_entry, original_entry)
        if original_target != (registry_ctor | 1):
            raise ValueError(
                "RPC object initializer names 0x%08X, expected 0x%08X" %
                (original_target, registry_ctor | 1)
            )

        self.rpc_dispatcher_context = {
            "payload": self._validate_payload(AS11_RPC_DISPATCHER_PAYLOAD, data),
            "init_entry": init_entry,
            "object_capacity": object_table_size // 4 - 1,
            "object_table": object_table,
            "original_entry": original_entry,
            "start": start,
            "version": ver,
        }
        self.rpc_dispatcher_outcome = PatchOutcome.ok()
        return self.rpc_dispatcher_outcome

    def enable_custom_settings(self):
        """Enable custom settings requested by payload patches."""
        self.custom_settings_enabled = True
        return PatchOutcome.ok()

    def storage_register_members(self, group, *identifiers):
        """Queue persistent DataItems; each group is rebuilt once at finalization."""
        self.storage_member_requests.setdefault(group.upper(), []).extend(identifiers)

    def finalize_storage(self):
        """Extend storage lists after feature and custom descriptor changes."""
        if not self.storage_member_requests:
            return PatchOutcome.skip("no storage extensions requested")
        for group, identifiers in self.storage_member_requests.items():
            self.asf.extend_storage_group(group, identifiers)
        self.storage_member_requests.clear()
        return PatchOutcome.ok()

    def therapy_mode_mask(self, *names):
        """Build the MOP bitset used to gate a custom menu row."""
        wanted = set(names)
        mask = 0
        for bit, prefix, _profile, _supported in THERAPY_MODES:
            if prefix in wanted:
                mask |= 1 << bit
                wanted.remove(prefix)
        if wanted:
            raise ValueError(
                "unknown therapy mode(s): %s" % ", ".join(sorted(wanted))
            )
        return mask

    @staticmethod
    def _custom_setting_key(name):
        short = name.lstrip("_")
        return short.upper() if len(short) == 3 else name

    def _custom_setting_reclaim_pool(self, setting):
        for pool, definition in self.CUSTOM_SETTING_RECLAIM_POOLS.items():
            if setting in definition["resources"]:
                return pool
        return None

    def custom_setting_claim(self, name, owner, custom_name=None):
        """Reserve one reclaimed DataItem for a feature patch."""
        name = self._custom_setting_key(name)
        pool = self._custom_setting_reclaim_pool(name)
        if pool is None:
            raise ValueError(
                "custom settings: %s is not a reclaimed resource" % name
            )
        if name in self.custom_setting_claims:
            raise ValueError(
                "custom settings: %s already claimed by %s" %
                (name, self.custom_setting_claims[name]["owner"])
            )
        self.custom_setting_claims[name] = {
            "owner": owner,
            "pool": pool,
            "custom_name": custom_name,
            "definition": None,
        }
        self.custom_settings_reclaim(pool)
        return name

    def custom_settings_reclaim(self, pool):
        """Detach a stock feature, also when only its UI resources are needed."""
        if pool not in self.CUSTOM_SETTING_RECLAIM_POOLS:
            raise ValueError("custom settings: unknown reclaim pool %s" % pool)
        self.custom_reclaim_pools.add(pool)

    def custom_setting_define(self, setting, **fields):
        """Define descriptor fields for a claimed DataItem."""
        setting = self._custom_setting_key(setting)
        if setting not in self.custom_setting_claims:
            raise ValueError("custom settings: unclaimed setting %s" % setting)
        claim = self.custom_setting_claims[setting]
        if claim["definition"] is not None:
            raise ValueError("custom settings: %s defined twice" % setting)
        claim["definition"] = dict(fields)

    def custom_setting_bind(self, setting, payload, symbol):
        """Queue a DataItem ID for a named 16-bit payload slot."""
        self.custom_setting_bindings.append((self._custom_setting_key(setting), payload, symbol))

    def custom_menu_add(
            self, section, setting, label_id, mode_mask,
            factory):
        """Append a DataItem to one clinical-menu section."""
        section = section.lower()
        if section not in self.CUSTOM_MENU_SECTIONS:
            raise ValueError("custom settings: unknown section %s" % section)
        setting = self._custom_setting_key(setting)
        if not 0 <= label_id <= 0xFFFF:
            raise ValueError(
                "custom settings: invalid GUI text id 0x%X" % label_id
            )
        if not 0 <= mode_mask <= 0xFFFF:
            raise ValueError(
                "custom settings: invalid mode mask 0x%X" % mode_mask
            )
        self.custom_menu_entries.append({
            "section": section,
            "setting": setting,
            "label_id": label_id,
            "mode_mask": mode_mask,
            "factory": factory,
        })

    def custom_enum_labels(self, setting, labels):
        """Assign GUI text IDs to raw enum values."""
        setting = self._custom_setting_key(setting)
        self.custom_enum_label_requests.setdefault(setting, {}).update(labels)

    def custom_text(self, name, translations):
        """Register a localized label and return its ID for stock widgets."""
        if name in self.custom_texts:
            text_id, existing = self.custom_texts[name]
            if existing != translations:
                raise ValueError("custom text %s has conflicting translations" % name)
            return text_id
        first = self._patch_version_data("custom_settings")["first_custom_text_id"]
        text_id = first + len(self.custom_texts)
        self.custom_texts[name] = (text_id, translations)
        return text_id

    def _install_custom_texts(self, layout, elf_path):
        # Each uint16 offset is relative to the start of this bank in CONF.
        # Missing translations share the English string, also across labels.
        lan = self.asf.find_descriptors("LAN", ("g5",))[0]
        language_ids = {name: raw for raw, name in self.asf.enum_rpc_symbols(lan, layout).items()}
        languages = lan["n_options"]
        count = len(self.custom_texts)
        offsets_size = count * languages * 2
        offsets, strings, pool = [], {}, bytearray()
        for _, translations in self.custom_texts.values():
            rows = {language_ids[name]: text for name, text in translations.items()}
            for lang in range(languages):
                text = rows.get(lang, translations["English"])
                if text not in strings:
                    if "\0" in text:
                        raise ValueError("custom text contains a NUL")
                    strings[text] = offsets_size + len(pool)
                    pool.extend(text.encode("utf-8") + b"\0")
                offsets.append(strings[text])
        if offsets_size + len(pool) > 0x10000 or layout["first_custom_text_id"] + count > 0x8000:
            raise ValueError("custom text bank exceeds its offset or GUI ID range")
        bank = struct.pack("<%dH" % len(offsets), *offsets) + pool
        off = self.asf.allocate_conf(len(bank), alignment=2)
        self.asf.fw[off:off + len(bank)] = bank

        branch = layout["text_lookup_branch"]
        site = self.asf.ptr_to_off(branch)
        decoder = layout["text_decode"]
        params = struct.pack("<IIHHH", decoder | 1, self.asf.off_to_addr(off),
                             layout["first_custom_text_id"], count, languages)
        self.asf.patch(params, addr=self.asf.ptr_to_off(self._elf_symbol_addr(elf_path, "custom_text_bank")), verbose=False)
        handler = self._elf_symbol_addr(elf_path, "custom_text_decode")
        self.asf.patch_exact(branch, self.asf.thumb2_bw_bytes(site, decoder), self.asf.thumb2_bw_bytes(site, handler))

    def finalize_enum_labels(self):
        """Merge registered labels into the native GUI enum table."""
        if not self.custom_settings_enabled or not self.custom_enum_label_requests:
            return PatchOutcome.skip("no enum labels requested")
        layout = self._patch_version_data("custom_settings", self._payload_version_key())
        count_slot = self.asf.ptr_to_off(layout["gui_enum_count_pointer"])
        table_slot = self.asf.ptr_to_off(layout["gui_enum_table_pointer"])
        count = self.asf.u32(self.asf.ptr_to_off(self.asf.u32(count_slot)))
        table = self.asf.ptr_to_off(self.asf.u32(table_slot))
        labels = [
            (self.asf.u32(off), self.asf.u32(off + 4), self.asf.u32(off + 8))
            for off in range(table, table + count * 12, 12)
        ]
        updates = {}
        for setting, values in self.custom_enum_label_requests.items():
            row = self.asf.find_descriptors(setting, ("g5",))[0]
            updates.update({(row["index"], value): text_id for value, text_id in values.items()})
        labels = [(index, value, updates.pop((index, value), label)) for index, value, label in labels]
        labels.extend((index, value, label) for (index, value), label in updates.items())

        # Keep the count beside the relocated table and redirect the resolver's
        # two literals. All native enum formatters then see the same labels.
        data = struct.pack("<I", len(labels))
        data += b"".join(struct.pack("<III", *row) for row in labels)
        if len(labels) == count and data[4:] == bytes(self.asf.fw[table:table + count * 12]):
            self.custom_enum_label_requests.clear()
            return PatchOutcome.ok("enum labels unchanged")
        off = self.asf.allocate_conf(len(data))
        self.asf.fw[off:off + len(data)] = data
        self.asf.write_u32(count_slot, self.asf.off_to_addr(off))
        self.asf.write_u32(table_slot, self.asf.off_to_addr(off + 4))
        print("GUI enum labels: %d -> %d rows" % (count, len(labels)))
        self.custom_enum_label_requests.clear()
        return PatchOutcome.ok()

    def _custom_settings_reclaim_reminders(self, layout):
        """Detach the stock Reminders consumers from its persistent fields."""
        scheduler_call, scheduler_target = layout["scheduler_call"]
        scheduler_off = self.asf.ptr_to_off(scheduler_call)
        if self.asf.read_thumb2_bl_target(scheduler_off) != scheduler_target:
            raise ValueError(
                "custom settings: reminder scheduler call does not match"
            )

        # bl reminder scheduler -> nop; nop
        patches = [(scheduler_off, b"\x00\xBF\x00\xBF")]
        if "row_build_start" in layout:
            row_call, row_ctor = layout["row_call"]
            store_addr, store_hex = layout["row_store"]
            if (self.asf.read_thumb2_bl_target(self.asf.ptr_to_off(row_call)) != row_ctor or
                    bytes(self.asf.fw[self.asf.ptr_to_off(store_addr):self.asf.ptr_to_off(store_addr) + 4]) != bytes.fromhex(store_hex)):
                raise ValueError("custom settings: Reminders navigation row does not match")
            start = self.asf.ptr_to_off(layout["row_build_start"])
            # alloc/construct action + row -> movs r0,#0; str r0,[r11,#row]; b.w end
            replacement = b"\x00\x20" + bytes.fromhex(store_hex)
            replacement += self.asf.thumb2_bw_bytes(start + 6, layout["row_build_end"])
            patches.append((start, replacement))

        return {
            "removed_rows": (layout["row_index"],),
            "patches": patches,
        }

    def custom_patch_settings_collect_features(self):
        """Return active custom-settings feature functions."""
        feature_patches = (
            (AS11_ASV_BACKUP_RATE_PAYLOAD, self.custom_patch_settings_asv_backup_rate),
            ("therapy_screen_style", self.custom_patch_settings_therapy_screen_style),
            ("header_clock", self.custom_patch_settings_header_clock),
            (AS11_FLOW_WAVE_PAYLOAD, self.custom_patch_settings_flow_wave),
        )
        active = self.applied_payloads | self.enabled_custom_settings_features
        return [feature for source, feature in feature_patches if source in active]

    def finalize_custom_settings(self):
        """Register active features, resolve their requests and install shared support."""
        if not self.custom_settings_enabled:
            return PatchOutcome.skip("custom settings disabled")
        features = self.custom_patch_settings_collect_features()
        if not features:
            return PatchOutcome.skip("no active custom-setting features")
        for feature in features:
            feature()

        ver = self._payload_version_key()

        # Resolve each requested DataItem once after all feature patches have
        # declared their storage, menu, and ABI requirements.
        setting_names = set(self.custom_setting_claims)
        setting_names.update(setting for setting, _, _ in self.custom_setting_bindings)
        setting_names.update(
            request["setting"] for request in self.custom_menu_entries
        )
        setting_rows = {}
        for setting in setting_names:
            rows = self.asf.find_descriptors(setting)
            if not rows:
                raise ValueError(
                    "custom settings: descriptor %s not found" % setting
                )
            setting_rows[setting] = rows[0]

        # A reclaim provider detaches the stock consumers for its entire pool.
        # Build each provider's patch plan once, regardless of how many of its
        # DataItems were claimed.
        removed_rows = []
        stock_patches = []
        pools = sorted(self.custom_reclaim_pools)
        layout = (
            self._patch_version_data("custom_settings", ver)
            if pools or self.custom_menu_entries or self.custom_texts else None
        )
        for pool in pools:
            handler_name = self.CUSTOM_SETTING_RECLAIM_POOLS[pool]["handler"]
            handler = getattr(self, handler_name)
            plan = handler(layout["reclaim"][pool])
            removed_rows.extend(plan.get("removed_rows", ()))
            stock_patches.extend(plan.get("patches", ()))

        menu_entries = []
        menu_factories = []
        menu_factory_indexes = {}
        menu_payload = None
        menu_symbols = None
        if self.custom_menu_entries or removed_rows or self.custom_texts:
            data, _payload_ver, elf_path = self._load_versioned_payload(AS11_CUSTOM_SETTINGS_PAYLOAD)
            menu_payload = self._validate_payload(AS11_CUSTOM_SETTINGS_PAYLOAD, data)
        if self.custom_menu_entries or removed_rows:
            factory_symbols = {
                name: self._elf_symbol_addr(elf_path, symbol)
                for name, symbol in self.CUSTOM_MENU_FACTORY_SYMBOLS.items()
            }

            # Menu records store one-byte indexes into a deduplicated factory
            # table instead of repeating Thumb function pointers.
            for request in self.custom_menu_entries:
                factory = request["factory"]
                if isinstance(factory, str):
                    if factory not in factory_symbols:
                        raise ValueError(
                            "custom settings: unknown menu factory %s" %
                            factory
                        )
                    factory = factory_symbols[factory]
                factory = int(factory) | 1
                factory_index = menu_factory_indexes.get(factory)
                if factory_index is None:
                    factory_index = len(menu_factories)
                    if factory_index > 0xFF:
                        raise ValueError(
                            "custom settings: too many menu factories"
                        )
                    menu_factory_indexes[factory] = factory_index
                    menu_factories.append(factory)
                row = setting_rows[request["setting"]]
                menu_entries.append((
                    row["var_id"],
                    request["label_id"],
                    request["mode_mask"],
                    self.CUSTOM_MENU_SECTIONS[request["section"]],
                    factory_index,
                ))

            # These final-link symbols locate the registries to populate after
            # the bridge is copied into its allocated code cave.
            menu_symbols = {
                "start": self._elf_symbol_addr(elf_path, "start"),
                "wrapper": self._elf_symbol_addr(
                    elf_path, "custom_settings_clinical_scroller_ctor"
                ),
                "entries": self._elf_symbol_addr(
                    elf_path, "custom_menu_entries"
                ),
                "entries_size": self._elf_symbol_size(
                    elf_path, "custom_menu_entries"
                ),
                "factories": self._elf_symbol_addr(
                    elf_path, "custom_menu_factories"
                ),
                "factories_size": self._elf_symbol_size(
                    elf_path, "custom_menu_factories"
                ),
                "removed_rows": self._elf_symbol_addr(
                    elf_path, "custom_menu_removed_rows"
                ),
                "removed_rows_size": self._elf_symbol_size(
                    elf_path, "custom_menu_removed_rows"
                ),
            }

            # Registry capacities and the stock scroller call must match before
            # the bridge payload or any CONF descriptors are changed.
            entry_size = struct.calcsize("<HHHBB")
            if len(menu_entries) * entry_size > menu_symbols["entries_size"]:
                raise ValueError("custom settings: menu registry is too small")
            if len(menu_factories) * 4 > menu_symbols["factories_size"]:
                raise ValueError("custom settings: factory registry is too small")
            if len(removed_rows) * 2 > menu_symbols["removed_rows_size"]:
                raise ValueError("custom settings: removal registry is too small")

            call_off = self.asf.ptr_to_off(layout["menu"]["scroller_call"])
            scroller_ctor = self._elf_symbol_addr(
                elf_path, "GuiScroller_ctor"
            )
            if self.asf.read_thumb2_bl_target(call_off) != scroller_ctor:
                raise ValueError(
                    "custom settings: clinical settings scroller does not match"
                )
            menu_symbols["call_off"] = call_off

            if any(
                    request["mode_mask"] != 0xFFFF
                    for request in self.custom_menu_entries):
                outcome = self.mop_callback_dispatcher_available()
                if outcome.status != "OK":
                    return outcome
                self.mop_callback_register_handler(
                    menu_symbols["start"], "custom_settings"
                )

        # Apply the prepared payload, descriptor, ABI, and reclaim changes.
        menu_flash = None
        if menu_payload is not None:
            menu_flash, _off = self._install_payload(menu_payload)
            if self.custom_texts:
                self._install_custom_texts(layout, elf_path)

        # Recast claimed persistent DataItems for their new feature roles.
        menu_metadata = {
            request["setting"]: {
                "section": request["section"],
                "mode_mask": request["mode_mask"],
            }
            for request in self.custom_menu_entries
        }
        for setting, claim in self.custom_setting_claims.items():
            if claim["definition"] is not None:
                self.asf.write_descriptor_fields(
                    setting_rows[setting], claim["definition"]
                )

            stock_row = setting_rows[setting]
            row = self.asf.descriptor(stock_row["array"], stock_row["index"])
            custom_name = claim["custom_name"]
            if custom_name:
                metadata = {
                    "name": custom_name,
                    "owner": airbreak_patch_name(claim["owner"]),
                }
                if stock_row["long_name"]:
                    metadata["stock"] = stock_row["long_name"]
                menu = menu_metadata.get(setting)
                if menu is not None:
                    metadata["menu"] = {
                        "section": menu["section"],
                        "modes": [
                            profile
                            for bit, _prefix, profile, _supported
                            in THERAPY_MODES
                            if menu["mode_mask"] & (1 << bit)
                        ],
                    }
                if row["array"] == "g5":
                    metadata["enum"] = self.asf.enum_rpc_values(row, layout)
                self.claimed_dataitems["_" + row["short_name"]] = metadata

        for pool in pools:
            stock_feature = self.CUSTOM_SETTING_RECLAIM_POOLS[pool].get("stock_feature")
            if stock_feature:
                self.disabled_stock_features.add(stock_feature)

        for off, patch_data in stock_patches:
            self.asf.patch(patch_data, addr=off, verbose=False)

        if menu_symbols is not None:
            # Populate payload-owned registries, then redirect the stock
            # clinical scroller construction through the bridge.
            if menu_entries:
                menu_data = b"".join(
                    struct.pack("<HHHBB", *entry)
                    for entry in menu_entries
                )
                self.asf.patch(
                    menu_data,
                    addr=menu_symbols["entries"] - self.asf.FLASH_BASE,
                    verbose=False,
                )
                self.asf.patch(
                    struct.pack("<%dI" % len(menu_factories),
                                *menu_factories),
                    addr=(
                        menu_symbols["factories"] - self.asf.FLASH_BASE
                    ),
                    verbose=False,
                )
            if removed_rows:
                self.asf.patch(
                    struct.pack("<%dH" % len(removed_rows), *removed_rows),
                    addr=(
                        menu_symbols["removed_rows"] - self.asf.FLASH_BASE
                    ),
                    verbose=False,
                )
            # bl GuiScroller_ctor -> bl custom-settings scroller wrapper
            self.asf.write_thumb2_bl_target(
                menu_symbols["call_off"], menu_symbols["wrapper"]
            )

        for setting, payload, symbol in self.custom_setting_bindings:
            self._write_payload_u16(payload, symbol, setting_rows[setting]["var_id"])

        for request in self.custom_menu_entries:
            row = setting_rows[request["setting"]]
            print(
                "  custom setting %s/%s: label=0x%04X var_id=0x%04X" %
                (request["section"], row["short_name"] or row["long_name"],
                 request["label_id"], row["var_id"])
            )
        if menu_payload is not None:
            print(
                "  custom settings: build/%s_%s.bin (%dB) at 0x%08X" %
                (AS11_CUSTOM_SETTINGS_PAYLOAD, ver,
                 len(menu_payload.data), menu_flash)
            )
        return PatchOutcome.ok()

    def is_blacklisted_setting(self, row):
        long_name = row["long_name"] or ""
        short_name = row["short_name"] or ""
        for pattern in BLACKLISTED_SETTING_PATTERNS:
            if fnmatch.fnmatchcase(long_name, pattern) or fnmatch.fnmatchcase(short_name, pattern):
                return True
        return False

    def hide_blacklisted_settings(self):
        n_act = 0
        n_masks = 0
        for array in ("g1", "g2", "g3", "g5"):
            for row in self.asf.iter_descriptors(array):
                if not self.is_blacklisted_setting(row):
                    continue
                off = row["offset"]
                if self.asf.u16(off) & 1:
                    self.asf.write_u8(off, self.asf.u8(off) & ~1)
                    n_act += 1
                if array == "g5" and self.asf.u32(off + 12):
                    self.asf.write_u32(off + 12, 0)
                    n_masks += 1
        return (n_act, n_masks)

    def activate_table(self, array):
        n = 0
        for row in self.asf.iter_descriptors(array):
            if self.is_blacklisted_setting(row):
                continue
            off = row["offset"]
            flags = row["flags"]
            if flags >= 0x0200 and not (flags & 1):
                self.asf.write_u8(off, self.asf.u8(off) | 1)
                n += 1
        return n

    def is_editable_g5_target(self, row, feature_setting_offsets):
        if self.is_blacklisted_setting(row):
            return None
        long_name = row["long_name"]
        if row["offset"] in feature_setting_offsets:
            return "feature"
        for _bit, prefix, _profile, supported in THERAPY_MODES:
            if supported and long_name.startswith(prefix + "-"):
                return "therapy"
        return None

    def enum_setting_mirrors(self, source):
        """Return validated UI aliases for one named g5 enum setting."""
        tags = ENUM_SETTING_MIRRORS.get(source["long_name"], ())
        if not tags:
            return []

        source_fields = self.asf.read_descriptor_fields(
            source,
            ("default_option", "n_options", "change_event_queue_index"),
        )
        mirrors = []
        for tag in tags:
            rows = self.asf.find_descriptors(tag, ("g5",))
            if not rows:
                continue
            mirror = rows[0]
            mirror_fields = self.asf.read_descriptor_fields(
                mirror,
                (
                    "data_rule_id",
                    "default_option",
                    "n_options",
                    "change_event_queue_index",
                ),
            )
            expected = dict(source_fields, data_rule_id=0)
            if mirror_fields != expected:
                raise ValueError(
                    "enum setting mirror %s does not match %s" %
                    (tag, source["long_name"])
                )
            mirrors.append(mirror)
        return mirrors

    def write_default_value(self, row, value):
        off = row["offset"]
        array = row["array"]
        if array == "g2":
            old = self.asf.u32(off + 8)
            value &= 0xFFFFFFFF
            if old != value:
                self.asf.write_u32(off + 8, value)
                return True
            return False
        if array == "g5":
            n_options = self.asf.u8(off + 9)
            if not 0 <= value < n_options:
                raise ValueError("g5 default outside option range 0..%d" % (n_options - 1))
            old = self.asf.u8(off + 8)
            if old != value:
                self.asf.write_u8(off + 8, value)
                return True
            return False
        raise ValueError("unsupported default array %s" % array)

    def patch_defaults(self):
        """Patch descriptor defaults for firmware, clinical, or patient settings."""
        n_changed = 0
        n_unchanged = 0
        n_missing = 0
        n_invalid = 0
        for target, desired in DEFAULT_SETTINGS:
            rows = self.asf.find_descriptors(target, ("g2", "g5"))
            label = "0x%04X" % target if isinstance(target, int) else str(target)
            if not rows:
                print("  default %s not found" % label)
                n_missing += 1
                continue
            for row in rows:
                try:
                    changed = self.write_default_value(row, desired)
                except ValueError as exc:
                    print("  default %s skipped: %s" % (label, exc))
                    n_invalid += 1
                    continue
                if changed:
                    n_changed += 1
                else:
                    n_unchanged += 1

        n_skipped = n_missing + n_invalid
        print("Patching firmware defaults... %d changed, %d already set, %d skipped" % (
            n_changed, n_unchanged, n_skipped
        ))
        if n_skipped:
            print("  skipped detail: %d not found, %d invalid" % (n_missing, n_invalid))
            return PatchOutcome.warn("%d defaults skipped" % n_skipped)
        return PatchOutcome.ok()

    def unlock_languages(self):
        """Unlock language availability and prevent persisted narrowing."""
        n_changed = 0
        n_unchanged = 0
        n_missing = 0
        default_mask = 0x07FFFFFF
        # editable_mask=0 forces all configured language bits on at boot
        # but prevents overriding mask with as11_config set LanguageConfiguration
        # editable_mask=0x07FFFFFF allows changing LanguageConfiguration but also
        # requires manually changgin LanguageConfiguration for the new languages to appear
        editable_mask = 0x00000000
        lnc_rows = self.asf.find_descriptors("LanguageConfiguration", ("g3",))
        if not lnc_rows:
            print("  language LanguageConfiguration not found")
            n_missing += 1
        for row in lnc_rows:
            off = row["offset"]
            if (self.asf.u32(off + 8) != default_mask
                    or self.asf.u32(off + 12) != editable_mask):
                self.asf.write_u32(off + 8, default_mask)
                self.asf.write_u32(off + 12, editable_mask)
                n_changed += 1
            else:
                n_unchanged += 1

        print("Patching language configuration... %d changed, %d already set, %d missing" % (
            n_changed, n_unchanged, n_missing
        ))
        if n_missing:
            return PatchOutcome.warn("language configuration not found")
        return PatchOutcome.ok()

    def startup_logo(self):
        """Select the startup bitmap through the SCY descriptor default."""
        rows = self.asf.find_descriptors("SCY", ("g5",))
        if not rows:
            return PatchOutcome.skip("SCY descriptor unavailable")
        self.write_default_value(rows[0], self.startup_logo_id)
        print("  Startup logo: %d" % self.startup_logo_id)
        return PatchOutcome.ok()

    def sensitivity_split_screen(self):
        """Show the native graphic beside Trigger/Cycle sensitivity choices."""
        rows = self.asf.find_descriptors("CPS", ("g5",))
        if not rows:
            return PatchOutcome.skip("CPS descriptor unavailable")
        row = rows[0]
        self.write_default_value(row, 1)
        self.asf.write_descriptor_fields(row, {"option_mask": row["option_mask"] | 2})
        return PatchOutcome.ok()

    def therapy_screen_style(self):
        """Enable persistent, RPC-writable therapy-screen selection."""
        rows = self.asf.find_descriptors("TSS", ("g5",))
        if not rows:
            return PatchOutcome.skip("TSS descriptor unavailable")
        row = rows[0]
        menu = AS11_PATCH_VERSIONS.get(self._payload_version_key(), {}).get("therapy_screen_style")
        options = row["n_options"]
        if menu is not None and self._therapy_screen_style_auto(menu):
            options = max(options, TSS_AUTO + 1)
        self.asf.update_descriptor_flags(row, {
            "ACT": True, "VIS": True, "MOD": True, "RPC": True, "RPW": True,
        })
        self.asf.write_descriptor_fields(row, {"n_options": options, "option_mask": (1 << options) - 1})
        self.storage_register_members("HST", "TSS")
        if menu is None:
            return PatchOutcome.warn("storage and RPC enabled; menu labels unavailable for this APPX")
        self.enabled_custom_settings_features.add("therapy_screen_style")
        return PatchOutcome.ok("Auto follows the therapy mode" if options > TSS_AUTO else None)

    def custom_patch_settings_therapy_screen_style(self):
        """Add Therapy View to Configuration with the native option labels."""
        menu = self._patch_version_data("therapy_screen_style")
        options = self.asf.find_descriptors("TSS", ("g5",))[0]["n_options"]
        self.custom_enum_labels("TSS", dict(enumerate(menu["option_labels"][:options])))
        self.custom_menu_add("configuration", "TSS", menu["label_id"], 0xFFFF, "enum")

    def _therapy_screen_style_auto(self, anchors):
        """Add raw TSS 3: Simple in CPAP, AutoSet and AutoSet for Her, otherwise Pressure."""
        if ("pressure_bar_registration_call" not in anchors or
                not self._supports_compiled_payload(AS11_THERAPY_SCREEN_STYLE_PAYLOAD)):
            return False
        data, _, elf_path = self._load_versioned_payload(AS11_THERAPY_SCREEN_STYLE_PAYLOAD)
        register_call = self.asf.ptr_to_off(anchors["pressure_bar_registration_call"])
        read_call = self.asf.ptr_to_off(anchors["pressure_bar_style_read_call"])
        # Native: movs r1,#1; movs r0,r4; bl GuiSwitchAction_add.
        if (self.asf.read_thumb2_bl_target(register_call) != self._elf_symbol_addr(elf_path, "GuiSwitchAction_add") or
                bytes(self.asf.fw[register_call - 4:register_call]) != bytes.fromhex("01212000")):
            raise ValueError("therapy_screen_style: PressureBar registration call does not match")
        # Native: bl DataItem_read_value_by_id; cmp r0,#1.
        if (self.asf.read_thumb2_bl_target(read_call) != self._elf_symbol_addr(elf_path, "DataItem_read_value_by_id") or
                bytes(self.asf.fw[read_call + 4:read_call + 6]) != bytes.fromhex("0128")):
            raise ValueError("therapy_screen_style: PressureBar style read does not match")

        self._inject_payload(AS11_THERAPY_SCREEN_STYLE_PAYLOAD, data)
        # bl PressureBar registration -> bl wrapper that also registers Auto.
        self.asf.write_thumb2_bl_target(register_call, self._elf_symbol_addr(elf_path, "start"))
        # bl TSS read -> bl read that resolves Auto before the PressureBar test.
        self.asf.write_thumb2_bl_target(read_call, self._elf_symbol_addr(elf_path, "therapy_screen_style_read"))
        return True

    def therapy_screen(self):
        """Show respiratory statistics hidden from compatible therapy modes."""
        visibility_plan = {
            "ZLF": (0, 1, 2),  # Leak: CPAP, AutoSet, HerAuto
            "MV5": (0, 1, 2),  # Minute ventilation
            "RRR": (0, 1, 2),  # Respiratory rate
            "ZTD": (0, 1, 2),  # Tidal volume
            "IER": (0, 1, 2),  # I:E ratio
            "IN5": (7, 8),     # Ti: ASV, ASVAuto
        }
        # SPONT CYC (RCR) and SPONT TRIG (RTR) are gated outside g[10].
        g10_base = self.asf.globals_offset(10)
        g10_count = self.asf.globals[11]["value"]
        rows_by_var = {
            self.asf.u16(g10_base + index * self.asf.G10_STRIDE):
                g10_base + index * self.asf.G10_STRIDE
            for index in range(g10_count)
        }

        changed = 0
        already_visible = 0
        for tag, mode_indexes in visibility_plan.items():
            descriptors = self.asf.find_descriptors(tag, ("g2",))
            if not descriptors:
                raise ValueError("therapy screen: %s descriptor not found" % tag)
            row_off = rows_by_var.get(descriptors[0]["var_id"])
            if row_off is None:
                raise ValueError("therapy screen: %s has no mode visibility row" % tag)
            for mode_index in mode_indexes:
                visibility_off = row_off + 2 + mode_index
                if self.asf.u8(visibility_off):
                    already_visible += 1
                else:
                    self.asf.write_u8(visibility_off, 1)
                    changed += 1

        print(
            "Patching therapy screen... %d visibility flags enabled, "
            "%d already enabled" % (changed, already_visible)
        )
        return PatchOutcome.ok()

    def fix_ivaps_patient_height_range(self):
        """Replace the stripped metric-height descriptor with usable bounds."""
        pht_rows = self.asf.find_descriptors("PHT", ("g2",))
        phi_rows = self.asf.find_descriptors("PHI", ("g2",))
        if not pht_rows or not phi_rows:
            raise ValueError("iVAPS height descriptors are missing")

        pht = pht_rows[0]
        phi = phi_rows[0]
        if self.asf.u16(pht["offset"] + 0x16) != 1 or self.asf.u16(phi["offset"] + 0x16) != 1:
            raise ValueError("iVAPS height descriptor scale does not match")

        # Firmware synchronizes the centimeter and inch DataItems with an
        # exact 2.5 conversion. PHI retains its complete range in stripped
        # CONF images, while PHT carries unusable integer-sentinel bounds.
        def inches_to_cm_raw(value):
            scaled = value * 5
            if scaled & 1:
                raise ValueError("iVAPS inch height does not convert to an integer centimeter value")
            return scaled // 2

        phi_off = phi["offset"]
        expected = (
            inches_to_cm_raw(self.asf.u32(phi_off + 0x08)),
            inches_to_cm_raw(self.asf.u32(phi_off + 0x0C)),
            inches_to_cm_raw(self.asf.u32(phi_off + 0x10)),
            inches_to_cm_raw(self.asf.u16(phi_off + 0x18)),
        )
        pht_off = pht["offset"]
        current = (
            self.asf.u32(pht_off + 0x08),
            self.asf.u32(pht_off + 0x0C),
            self.asf.u32(pht_off + 0x10),
            self.asf.u16(pht_off + 0x18),
        )
        placeholder = (0, 0x7FFFFFFF, 0x80000001, expected[3])
        if current == expected:
            print("Patching iVAPS patient height... already patched")
            return 0
        if current != placeholder:
            raise ValueError("iVAPS metric-height descriptor has unexpected bounds")

        self.asf.write_u32(pht_off + 0x08, expected[0])
        self.asf.write_u32(pht_off + 0x0C, expected[1])
        self.asf.write_u32(pht_off + 0x10, expected[2])
        print(
            "Patching iVAPS patient height... default=%d range=%d..%d step=%d" %
            (expected[0], expected[2], expected[1], expected[3])
        )
        return 1

    def fix_unlocked_setting_ranges(self):
        """Restore usable ranges in stripped or malformed descriptors."""
        fixes = {
            "ST-SetRespiratoryRate": {"default": 10, "min": 5, "max": 50, "step": 1},
            "PAC-SetRespiratoryRate": {"default": 10, "min": 5, "max": 50, "step": 1},
            "iVAPS-RiseTime": {"default": 0.3, "min": 0.15, "max": 0.9, "step": 0.05},
            "iVAPS-TargetRespiratoryRate": {"default": 15, "min": 8, "max": 30, "step": 1},
            "iVAPS-TargetAlveolarVentilation": {"default": 5.2, "min": 1.0, "max": 30.0, "step": 0.1},
        }
        changed = 0
        fields = ("default", "min", "max", "step", "scale")
        range_fields = ("default", "min", "max")
        for name, values in fixes.items():
            row = self.asf.find_descriptors(name, ("g2",))[0]
            current = self.asf.read_descriptor_fields(row, fields)
            desired = {
                field: int(round(values[field] * current["scale"]))
                for field in ("default", "min", "max", "step")
            }
            if all(current[field] == desired[field] for field in desired):
                print("Patching %s range... already patched" % name)
                continue
            stripped = current["default"] == 0 and current["min"] == 0
            scaled_twice = all(
                current[field] == desired[field] * current["scale"]
                for field in range_fields
            )
            if current["step"] != desired["step"] or not (stripped or scaled_twice):
                print(
                    "Patching %s range... preserving firmware values" % name
                )
                continue
            self.asf.write_descriptor_fields(
                row,
                {field: desired[field] for field in range_fields},
            )
            print(
                "Patching %s range... default=%s range=%s..%s step=%s" %
                (name, values["default"], values["min"], values["max"],
                 values["step"])
            )
            changed += 1
        return changed

    def unlock_features(self):
        """Unlock therapy modes and related GUI settings at descriptor level."""
        self.fix_unlocked_setting_ranges()
        if any(prefix == "iVAPS" and supported
               for _bit, prefix, _profile, supported in THERAPY_MODES):
            self.fix_ivaps_patient_height_range()

        feature_setting_offsets = set()
        for name in self.asf.find_rpc_feature_setting_names():
            for row in self.asf.find_descriptors(name, ("g5",)):
                if not self.is_blacklisted_setting(row):
                    feature_setting_offsets.add(row["offset"])

        editable_rows = []
        for row in self.asf.iter_descriptors("g5"):
            kind = self.is_editable_g5_target(row, feature_setting_offsets)
            if kind:
                row = dict(row)
                row["edit_kind"] = kind
                editable_rows.append(row)

        mirror_count = 0
        for source in tuple(editable_rows):
            for row in self.enum_setting_mirrors(source):
                row = dict(row)
                row["edit_kind"] = source["edit_kind"] + "-mirror"
                editable_rows.append(row)
                mirror_count += 1

        # ACT flags are the basic "can this menu/data item appear?" gate.
        n_hidden_act, n_hidden_masks = self.hide_blacklisted_settings()
        n_g1 = self.activate_table("g1")
        n_g2 = self.activate_table("g2")
        n_g3 = self.activate_table("g3")
        n_g5 = self.activate_table("g5")

        # globals[5] also holds therapy mode selectors and enum option masks.
        # Patch only selectors resolved by name, because var IDs shift between
        # builds and n_options alone is not identity.
        n_modes = 0
        supported_mask = sum(1 << bit for bit, _prefix, _profile, supported in THERAPY_MODES if supported)
        mode_rows = [
            row
            for name in MODE_SELECTOR_NAMES
            for row in self.asf.find_descriptors(name, ("g5",))
        ]
        for row in mode_rows:
            n_options = row["n_options"]
            mask = self.asf.u32(row["offset"] + 12)
            if n_options != 11:
                print("  mode selector %s skipped: n_options=%d" % (row["short_name"] or row["long_name"], n_options))
                continue
            if mask == 0 or mask == supported_mask:
                continue
            if mask & ~0x07FF:
                print("  mode selector %s skipped: unusual mask 0x%08X" % (row["short_name"] or row["long_name"], mask))
                continue
            self.asf.write_u32(row["offset"] + 12, supported_mask)
            n_modes += 1

        n_enum_options = 0
        n_enum_already = 0
        n_enum_missing = 0
        n_enum_skipped = 0
        for name in UNLOCKED_ENUM_SETTING_NAMES:
            rows = self.asf.find_descriptors(name, ("g5",))
            if not rows:
                print("  enum option mask %s not found" % name)
                n_enum_missing += 1
                continue
            for row in rows:
                n_options = row["n_options"]
                if n_options == 0:
                    n_enum_skipped += 1
                    continue
                desired_mask = (1 << min(n_options, 32)) - 1
                off = row["offset"]
                if self.asf.u32(off + 12) == desired_mask:
                    n_enum_already += 1
                    continue
                self.asf.write_u32(off + 12, desired_mask)
                n_enum_options += 1

        n_editable = 0
        n_already = 0
        n_skipped = 0
        for row in editable_rows:
            # Named feature/therapy enum settings need non-zero option masks
            # before the GUI can edit them. Existing non-zero masks are
            # preserved because variant firmwares may already narrow them.
            n_options = row["n_options"]
            mask = self.asf.u32(row["offset"] + 12)
            if n_options == 0:
                n_skipped += 1
                continue
            if mask != 0:
                n_already += 1
                continue
            self.asf.write_u32(
                row["offset"] + 12,
                (1 << min(n_options, 32)) - 1,
            )
            n_editable += 1

        print("Patching GUI ACT flags... g1=%d g2=%d g3=%d g5=%d" % (n_g1, n_g2, n_g3, n_g5))
        if n_hidden_act or n_hidden_masks:
            print("Hiding blacklisted settings... %d ACT flags, %d masks" % (
                n_hidden_act, n_hidden_masks
            ))
        print("Patching GUI mode gates... %d selectors" % n_modes)
        print("Patching standalone enum options... %d enabled, %d already enabled, %d missing, %d skipped" % (
            n_enum_options, n_enum_already, n_enum_missing, n_enum_skipped
        ))
        print("Patching GUI enum editability... %d/%d masks enabled (%d already enabled, %d skipped, %d mirrors)" % (
            n_editable, len(editable_rows), n_already, n_skipped, mirror_count
        ))
        return PatchOutcome.ok()

    def rpc_json_profile_visibility(self):
        # Each globals[18] record contains independent read-enabled and
        # write-blocked bytes. Profile visibility changes only the former;
        # backing setting descriptors still need their own flags and masks.
        mode_profile_nodes = tuple(
            profile for _bit, _prefix, profile, supported in THERAPY_MODES if supported
        )
        blacklisted_nodes = tuple(
            profile for _bit, _prefix, profile, supported in THERAPY_MODES if not supported
        ) + BLACKLISTED_FEATURE_PROFILE_NODE_NAMES
        blacklisted_nodes = set(blacklisted_nodes)

        rpc_nodes = self.asf.rpc_json_index()[1]
        nodes = {
            name: node_id for name, node_id in rpc_nodes.items()
            if (name in mode_profile_nodes or
                (name.endswith("Feature") and name not in blacklisted_nodes))
        }
        if not nodes:
            raise ValueError("metadata: no RPC JSON profile nodes resolved")

        hidden_nodes = {
            name: node_id for name, node_id in rpc_nodes.items()
            if name in blacklisted_nodes
        }
        permission_count = discover_rpc_json_permission_count(
            self.asf.fw, self.asf.APPL_OFF
        )
        for name, node_id in {**nodes, **hidden_nodes}.items():
            if not 0 <= node_id < permission_count:
                raise ValueError(
                    "metadata: RPC node %s id %d exceeds permission count %d" %
                    (name, node_id, permission_count)
                )

        n = 0
        for name, node_id in sorted(nodes.items(), key=lambda item: (item[1], item[0])):
            off = self.asf.perm_table + node_id * 2
            if self.asf.u8(off) == 0:
                self.asf.write_u8(off, 1)
                n += 1

        n_hidden = 0
        for name, node_id in sorted(hidden_nodes.items(), key=lambda item: (item[1], item[0])):
            off = self.asf.perm_table + node_id * 2
            if self.asf.u8(off) != 0:
                self.asf.write_u8(off, 0)
                n_hidden += 1

        print("Patching RPC JSON profile visibility... %d/%d nodes enabled" % (n, len(nodes)))
        if n_hidden:
            print("Hiding blacklisted RPC JSON profile nodes... %d nodes disabled" % n_hidden)
        return PatchOutcome.ok()

    def asv_pressure_support_range(self):
        """Remove the ASV/ASVAuto 5 cmH2O MinPS/MaxPS separation."""
        pairs = (
            ("ASV-MaxPressureSupport", "ASV-MinPressureSupport"),
            ("ASVAuto-MaxPressureSupport", "ASVAuto-MinPressureSupport"),
        )
        max_rows = []
        rows = []
        n_static_bounds = 0
        n_max_floor = 0
        static_bounds_slot = (
            0x3D if self.asf.data_version >= 16 else 0x3E
        )

        for max_name, min_name in pairs:
            found = self.asf.find_descriptors(max_name, ("g2",))
            if len(found) != 1:
                raise ValueError("asv_pressure_support_range: expected one %s descriptor, found %d" %
                                 (max_name, len(found)))
            max_row = found[0]
            found = self.asf.find_descriptors(min_name, ("g2",))
            if len(found) != 1:
                raise ValueError("asv_pressure_support_range: expected one %s descriptor, found %d" %
                                 (min_name, len(found)))
            min_row = found[0]
            max_rows.append(max_row)
            rows.extend((max_row, min_row))

            # MaxPS has a static 5 cmH2O floor. Match it to MinPS, then force
            # both descriptors off the runtime dynamic-bounds slots that also
            # encode the stock 5 cmH2O separation during setting application.
            max_min_off = max_row["offset"] + 0x10
            min_min = self.asf.u32(min_row["offset"] + 0x10)
            if self.asf.u32(max_min_off) != min_min:
                self.asf.write_u32(max_min_off, min_min)
                n_max_floor += 1

        for row in rows:
            bounds_off = row["offset"] + 0x1A
            if self.asf.u8(bounds_off) != static_bounds_slot:
                self.asf.write_u8(bounds_off, static_bounds_slot)
                n_static_bounds += 1

        # PairedNumericRangeSelector PS helper takes ASV-MaxPressureSupport and
        # ASVAuto-MaxPressureSupport, multiplies raw scale by 5 and adds MinPS.
        # Descriptor indexes drift between releases, so include resolved indexes
        # in the signature and patch only the nearby "movs r0, #5".
        pattern = (
            0x32, 0xB5, 0x98, 0xB0, 0x04, 0x00, 0x20, 0x00,
            0x00, 0xB2, max_rows[0]["index"], 0x28, 0x03, 0xD0,
            0x20, 0x00, 0x00, 0xB2, max_rows[1]["index"], 0x28, 0x23, 0xD1,
        )
        helper_off = self.asf.find_bytes(bytes(pattern), self.asf.APPL_OFF)
        mul_off = None
        for off in range(helper_off, min(helper_off + 0x60, len(self.asf.fw) - 4)):
            if bytes(self.asf.fw[off + 1:off + 4]) == bytes.fromhex("204543"):
                if self.asf.u8(off) in (0, 5):
                    mul_off = off
                    break
        if mul_off is None:
            raise ValueError("asv_pressure_support_range: multiplier not found near helper")

        n_code = 0
        if self.asf.u8(mul_off) == 5:
            # movs r0, #5 -> movs r0, #0
            self.asf.write_u8(mul_off, 0)
            n_code = 1

        print("Patching ASV pressure support range... %d max floors, %d static bounds, %d code constants" %
              (n_max_floor, n_static_bounds, n_code))
        return PatchOutcome.ok()

    def asv_backup_rate(self):
        """Install an ASV/ASVAuto update wrapper that inhibits backup breaths."""
        ver = self._payload_version_key()
        version = self._patch_version_data("asv_backup_rate", ver)
        data, _, elf_path = self._load_versioned_payload(AS11_ASV_BACKUP_RATE_PAYLOAD)
        start = self._elf_symbol_addr(elf_path, "start")
        original_update = self._elf_symbol_addr(elf_path, "AsvFeature_update")
        original_ptr = original_update | 1
        vtable_update_off = self.asf.ptr_to_off(version["vtable_slot"])
        if self.asf.u32(vtable_update_off) != original_ptr:
            raise ValueError(
                "asv_backup_rate: ASV update vtable slot does not match"
            )

        flash, _off = self._inject_payload(AS11_ASV_BACKUP_RATE_PAYLOAD, data)
        # Replace the ASV update vtable entry; the payload calls the original
        # implementation through its versioned stub after applying the gate.
        self.asf.write_u32(vtable_update_off, start | 1)

        print(
            "Patching ASV backup rate... build/%s_%s.bin (%dB) at 0x%08X" %
            (AS11_ASV_BACKUP_RATE_PAYLOAD, ver, len(data), flash)
        )
        return PatchOutcome.ok()

    def custom_patch_settings_asv_backup_rate(self):
        """Add the ASV/ASVAuto backup-rate switch to Therapy."""
        # Without this function, the untouched 0xFFFF slot keeps backup-rate
        # suppression active unconditionally.
        version = self._patch_version_data("asv_backup_rate")
        backup_rate_setting = self.custom_setting_claim("RIF", "patch-asv-backup-rate", custom_name="ASVBackupRateEnable")
        self.custom_setting_define(
            backup_rate_setting,
            default_option=1,
        )
        self.custom_menu_add(
            section="therapy",
            setting=backup_rate_setting,
            label_id=version["label_id"],
            mode_mask=self.therapy_mode_mask("ASV", "ASVAuto"),
            factory="text_value",
        )
        self.custom_setting_bind(
            backup_rate_setting, AS11_ASV_BACKUP_RATE_PAYLOAD, "as11_asv_backup_rate_var_id"
        )

    def airplane_reminder(self):
        # BL standby_reminder -> NOP; NOP
        # The helper checks QFC and a one-shot latch, then requests the dialog via ZUI.
        site = self._patch_version_data("airplane_reminder")
        changed = self.asf.patch_exact(site["address"], site["before"], site["after"])
        return PatchOutcome.ok("standby airplane-mode reminder disabled" if changed else "already disabled")

    def motor_nagscreen(self):
        try:
            offset = self.asf.find_bytes(bytes.fromhex("C000B304"))
            print("Patching \"Motor life exceeded\" threshold...")
            self.asf.patch(b"\xFF\xFF\xFF\x7F", addr=offset, verbose=False)
            print("ok")
            return PatchOutcome.ok()
        except ValueError:
            print("motor_nagscreen: threshold not found!")
            return PatchOutcome.warn("threshold not found")

    def timezone_write(self):
        """Keep time-zone writes available after summary history exists."""
        version = self._patch_version_data("timezone_write")

        # r4 >> 31 is the firmware's (FTS == 0) boolean. At metadata_gate:
        #   e10f       lsrs  r1, r4, #31  ->  0121      movs r1, #1
        # At data_rule_gate, r6/r7 holds TZG. Replace:
        #   17ead47f   tst.w r7, r4, lsr #31  ->  002f00bf  cmp r7, #0; nop
        #   16ead47f   tst.w r6, r4, lsr #31  ->  002e00bf  cmp r6, #0; nop
        # This preserves the TZG test while removing only the FTS == 0 term.
        # menu_warning_action replaces its version-specific BL with two NOPs.
        changed = []
        for name in ("metadata_gate", "data_rule_gate", "menu_warning_action"):
            site = version[name]
            if self.asf.patch_exact(
                    site["address"], site["before"], site["after"]):
                changed.append(name)

        if changed:
            return PatchOutcome.ok("enabled: %s" % ", ".join(changed))
        return PatchOutcome.ok("already enabled")

    def cloud_firmware_change(self):
        """Retain a cloud FirmwareChange without applying it."""
        version = self._patch_version_data("cloud_firmware_change")

        if self.cloud_firmware_change_mode == "metadata":
            site = version["suppress_download"]
            changed = self.asf.patch_exact(site["address"], site["before"], site["after"])
            return PatchOutcome.ok("metadata stored; download disabled" if changed else "already configured")

        # ApplyFile owns both the transition from CheckFile and the callback
        # that normally sends a successful download to the upgrade checker.
        data, ver, elf_path = self._load_versioned_payload(AS11_CLOUD_STAGE_PAYLOAD)
        payload = self._validate_payload(AS11_CLOUD_STAGE_PAYLOAD, data)
        original = struct.pack(
            "<II",
            self._elf_symbol_addr(elf_path, "upgrade_state_apply_file_reported") | 1,
            self._elf_symbol_addr(elf_path, "upgrade_state_apply_file_enter") | 1,
        )
        staged = struct.pack(
            "<II",
            self._elf_symbol_addr(elf_path, "cloud_stage_reported") | 1,
            self._elf_symbol_addr(elf_path, "start") | 1,
        )
        changed = self.asf.patch_exact(version["apply_file_vtable_slot"], original, staged)
        flash, _ = self._install_payload(payload)
        print("  Cloud staging: build/%s_%s.bin (%dB) at 0x%08X" % (
            AS11_CLOUD_STAGE_PAYLOAD, ver, len(data), flash))
        return PatchOutcome.ok("download enabled; apply disabled" if changed else "already configured")

    def cellular_download(self):
        """Expose native cellular HTTP downloads through AirbreakDownload."""
        version = self._patch_version_data("cellular_download")
        outcome = self.rpc_dispatcher_available()
        if outcome.status != "OK":
            return outcome
        data, ver, elf_path = self._load_versioned_payload(AS11_CELLULAR_DOWNLOAD_PAYLOAD)

        rpc_object = self._elf_symbol_addr(
            elf_path, "cellular_download_rpc_object"
        )
        task_slot_param = self._elf_symbol_addr(
            elf_path, "cellular_download_task_pointer_slot"
        )
        can_start = self._elf_symbol_addr(
            elf_path, "gfile_fetcher_control_can_start"
        )
        can_start_wrapper = self._elf_symbol_addr(
            elf_path, "cellular_download_can_start"
        )
        set_state = self._elf_symbol_addr(
            elf_path, "upgrade_command_executor_set_state"
        )
        set_state_wrapper = self._elf_symbol_addr(
            elf_path, "cellular_download_set_state"
        )

        can_start_slot = version["can_start_vtable_slot"]
        set_state_off = self.asf.ptr_to_off(set_state)
        set_state_branch = self.asf.thumb2_bw_bytes(
            set_state_off, set_state_wrapper
        )

        if self.asf.u32(self.asf.ptr_to_off(can_start_slot)) != (can_start | 1):
            raise ValueError("cellular download: can-start vtable slot does not match")
        if bytes(self.asf.fw[set_state_off:set_state_off + 4]) != bytes.fromhex(
                version["set_state_prologue"]):
            raise ValueError("cellular download: state-machine hook does not match")

        flash, _off = self._inject_payload(
            AS11_CELLULAR_DOWNLOAD_PAYLOAD, data
        )
        self.rpc_object_register(rpc_object, "AirbreakDownload")
        self.asf.write_u32(
            task_slot_param - self.asf.FLASH_BASE,
            version["task_pointer_slot"],
        )
        self.asf.write_u32(
            self.asf.ptr_to_off(can_start_slot), can_start_wrapper | 1
        )
        # push/mov stock prologue -> B.W state transition gate
        self.asf.patch_exact(
            set_state,
            version["set_state_prologue"],
            set_state_branch,
        )

        print(
            "  AirbreakDownload: build/%s_%s.bin (%dB) at 0x%08X" %
            (AS11_CELLULAR_DOWNLOAD_PAYLOAD, ver, len(data), flash)
        )
        return PatchOutcome.ok("Get/Set AirbreakDownload")

    def rpc_permission_record_flags_are_bits(self, off, stride):
        if off + stride > len(self.asf.fw) or stride < 2:
            return False
        for idx in range(1, stride):
            flag = self.asf.u8(off + idx)
            if flag not in (0, 1):
                return False
        return True

    def find_rpc_permission_table(self):
        # Level 3 command permission table:
        # 8.3/8.4: [cmd_id] [flag0..flag7]
        # 8.5:     [cmd_id] [flag0..flag8]
        #
        # Anchor: cmd_id 4 (GetDateTime) with all flags = 1, APPL region only.
        # Walk the table bounds because command 3 is absent and table length
        # shifts between firmware builds.
        for stride in (10, 9):
            anchor = bytes([4] + [1] * (stride - 1))
            try:
                anchor_off = self.asf.find_bytes(anchor, self.asf.APPL_OFF)
                break
            except ValueError:
                continue
        else:
            raise ValueError("RPC permission table anchor not found")
        base = anchor_off
        cmd = self.asf.u8(base)
        while base - stride >= self.asf.APPL_OFF:
            prev_off = base - stride
            if not self.rpc_permission_record_flags_are_bits(prev_off, stride):
                break
            prev_cmd = self.asf.u8(prev_off)
            if prev_cmd >= cmd:
                break
            base = prev_off
            cmd = prev_cmd
        return base, stride

    def find_rpc_permission_vcid_table(self, flag_count):
        # The permission flag columns are named by a nearby u16 VCID table.
        # Its order is firmware-specific, so resolve the VCID before patching.
        known = set(KNOWN_RPC_PERMISSION_VCIDS)
        appl_end = self.asf.APPL_OFF + self.asf.APPL_SIZE
        image = bytes(self.asf.fw)

        # Every valid table starts with a known VCID. Let bytes.find() locate
        # those sparse candidates before decoding the complete table row.
        candidate_offsets = set()
        for vcid in known:
            needle = struct.pack("<H", vcid)
            off = image.find(needle, self.asf.APPL_OFF, appl_end)
            while off >= 0:
                if off % 2 == 0:
                    candidate_offsets.add(off)
                off = image.find(needle, off + 1, appl_end)

        candidates = []
        row_format = "<%dH" % flag_count
        for off in sorted(candidate_offsets):
            if off + flag_count * 2 > appl_end:
                continue
            vcids = struct.unpack_from(row_format, image, off)
            if len(set(vcids)) != flag_count:
                continue
            if any(vcid not in known for vcid in vcids):
                continue
            after = image[off + flag_count * 2:off + flag_count * 2 + 64]
            score = 0
            for marker in (b"UnsupportedCommand", b"StorageFailure", b"InvalidObject"):
                if marker in after:
                    score += 1
            candidates.append((score, off, vcids))
        if not candidates:
            raise ValueError("RPC permission VCID table not found")
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        best_score, best_off, best_vcids = candidates[0]
        if len(candidates) > 1 and candidates[1][0] == best_score:
            raise ValueError("RPC permission VCID table is ambiguous")
        return best_off, best_vcids

    def rpc_permission_rows(self, base, stride):
        rows = {}
        prev_cmd = -1
        off = base
        scanned = 0
        while self.rpc_permission_record_flags_are_bits(off, stride):
            cmd = self.asf.u8(off)
            if cmd <= prev_cmd:
                break
            rows[cmd] = off
            prev_cmd = cmd
            off += stride
            scanned += 1
        return rows, scanned

    def find_rpc_dispatch_table(self):
        # APPL method table: [char *method_name, u32 command_id] records.
        # The table moves between versions, so score candidates by known RPC
        # method names instead of relying on absolute addresses.
        known = set(KNOWN_RPC_METHODS)
        appl_end = self.asf.APPL_OFF + self.asf.APPL_SIZE
        best = None
        for start in range(self.asf.APPL_OFF, appl_end - 8, 4):
            seq = []
            off = start
            while off + 8 <= appl_end:
                name = self.asf.string_at_ptr(self.asf.u32(off))
                cmd = self.asf.u32(off + 4)
                if not name or cmd > 0x200:
                    break
                seq.append((name, cmd, off))
                off += 8
            if len(seq) < 10:
                continue
            score = sum(1 for name, _cmd, _off in seq if name in known)
            if score >= 8 and (best is None or (score, len(seq)) > (best[0], len(best[2]))):
                best = (score, start, seq)
        if best is None:
            raise ValueError("RPC dispatch table not found")
        return best[1], best[2]

    def rpc_permissions(self):
        if (not self.rpc_method_permission_rules and
                not self.rpc_dataitem_permission_rules):
            return PatchOutcome.skip("no permission rules configured")

        # Resolve both permission layers before modifying the image.
        method_plan = []
        method_rows_missing = []
        scanned = 0
        vcids = ()
        vcid_table_off = None
        if self.rpc_method_permission_rules:
            dispatch_rows = self.find_rpc_dispatch_table()[1]
            method_cmds = {name: cmd for name, cmd, _off in dispatch_rows}
            base, stride = self.find_rpc_permission_table()
            rows, scanned = self.rpc_permission_rows(base, stride)
            vcid_table_off, vcids = self.find_rpc_permission_vcid_table(stride - 1)
            vcid_columns = {vcid: idx + 1 for idx, vcid in enumerate(vcids)}

            for method, vcid_permissions in self.rpc_method_permission_rules.items():
                if method not in method_cmds:
                    raise ValueError("rpc_permissions: RPC method %r not found" % method)
                cmd = method_cmds[method]
                off = rows.get(cmd)
                if off is None:
                    method_rows_missing.append((method, cmd))
                    continue
                for vcid, allowed in vcid_permissions.items():
                    if vcid not in vcid_columns:
                        raise ValueError("rpc_permissions: VCID 0x%04X not present in permission table" % vcid)
                    method_plan.append((method, cmd, vcid, off + vcid_columns[vcid], allowed))

        dataitem_plan = []
        for target, flag_permissions in self.rpc_dataitem_permission_rules.items():
            rows = self.asf.find_descriptors(target)
            if not rows:
                raise ValueError("rpc_permissions: DataItem %r not found" % target)
            row = rows[0]
            for flag, allowed in flag_permissions.items():
                if flag.upper() not in RPC_DATAITEM_PERMISSION_FLAGS:
                    raise ValueError("rpc_permissions: DataItem permission must be RPC or RPW")
            dataitem_plan.append((target, row, flag_permissions))

        enabled = 0
        blocked = 0
        already = 0
        if self.rpc_method_permission_rules:
            print("Patching RPC method permissions... table 0x%05X, VCIDs %s" % (
                vcid_table_off,
                ", ".join("0x%04X" % vcid for vcid in vcids),
            ))
            for method, cmd in method_rows_missing:
                print("  %s -> id %d: permission row missing" % (method, cmd))
            for method, cmd, vcid, flag_off, allowed in method_plan:
                value = int(allowed)
                action = "enabled" if allowed else "blocked"
                if self.asf.u8(flag_off) != value:
                    self.asf.write_u8(flag_off, value)
                    print("  %s -> id %d VCID 0x%04X: %s" %
                          (method, cmd, vcid, action))
                    if allowed:
                        enabled += 1
                    else:
                        blocked += 1
                else:
                    print("  %s -> id %d VCID 0x%04X: already %s" %
                          (method, cmd, vcid, action))
                    already += 1
            print("Patching RPC method permissions... %d enabled, %d blocked, "
                  "%d already set, %d missing (%d entries scanned)" %
                  (enabled, blocked, already, len(method_rows_missing), scanned))

        dataitems_changed = 0
        dataitems_already = 0
        if dataitem_plan:
            print("Patching RPC DataItem permissions...")
            for target, row, flag_permissions in dataitem_plan:
                old_flags, new_flags = self.asf.update_descriptor_flags(row, flag_permissions)
                values = ", ".join(
                    "%s=%d" % (flag.upper(), allowed)
                    for flag, allowed in flag_permissions.items()
                )
                print("  %s -> %s var 0x%04X: %s, flags 0x%04X -> 0x%04X" % (
                    target, row["array"], row["var_id"], values,
                    old_flags, new_flags,
                ))
                if old_flags == new_flags:
                    dataitems_already += 1
                else:
                    dataitems_changed += 1
            print("Patching RPC DataItem permissions... %d changed, %d already set" %
                  (dataitems_changed, dataitems_already))

        if method_rows_missing:
            return PatchOutcome.warn("%d permission rows missing" % len(method_rows_missing))
        return PatchOutcome.ok()

    def header_clock(self):
        """Show local time and therapy usage in the title bar."""
        ver = self._payload_version_key()
        anchors = self._patch_version_data("header_clock", ver)
        data, _, elf_path = self._load_versioned_payload(AS11_HEADER_CLOCK_PAYLOAD)
        draw_wrapper = self._elf_symbol_addr(elf_path, "start")
        ctor_wrapper = self._elf_symbol_addr(
            elf_path, "header_clock_root_widget_ctor"
        )
        timer_callback = self._elf_symbol_addr(
            elf_path, "header_clock_timer_callback"
        )
        text_ids = self._elf_symbol_addr(
            elf_path, "header_clock_text_ids"
        )
        usage_slot = self._elf_symbol_addr(elf_path, "header_clock_usage_var_id")
        usage = self.asf.find_descriptors(self.header_clock_usage, ("g2",))[0]
        page_ids = self._elf_symbol_addr(elf_path, "header_clock_page_ids")
        stock_draw = self._elf_symbol_addr(
            elf_path, "GuiPaint_DrawLocalizedTextById"
        )
        stock_ctor = self._elf_symbol_addr(
            elf_path, "user_interface_root_widget_ctor"
        )
        stock_timer_callback = self._elf_symbol_addr(
            elf_path,
            "user_interface_root_widget_status_blink_timer_callback_adjustor",
        )

        draw_call = self.asf.ptr_to_off(anchors["draw_call"])
        ctor_call = self.asf.ptr_to_off(anchors["root_ctor_call"])
        timer_slot = self.asf.ptr_to_off(anchors["timer_callback_slot"])
        if self.asf.read_thumb2_bl_target(draw_call) != stock_draw:
            raise ValueError("header_clock: title-bar draw call does not match")
        if self.asf.read_thumb2_bl_target(ctor_call) != stock_ctor:
            raise ValueError("header_clock: root-widget constructor call does not match")
        if self.asf.u32(timer_slot) != (stock_timer_callback | 1):
            raise ValueError("header_clock: root-widget timer callback does not match")

        flash, _off = self._inject_payload(AS11_HEADER_CLOCK_PAYLOAD, data)
        self.asf.write_u16(usage_slot - self.asf.FLASH_BASE, usage["var_id"])
        text_ids_off = text_ids - self.asf.FLASH_BASE
        for index, page in enumerate(anchors["page_ids"]):
            self.asf.write_u16(page_ids - self.asf.FLASH_BASE + 2 * index, page)
        self.asf.write_u16(text_ids_off, anchors["home_text_id"])
        self.asf.write_u16(text_ids_off + 2, anchors["empty_text_id"])
        # bl stock title draw -> bl clock-aware title draw
        self.asf.write_thumb2_bl_target(draw_call, draw_wrapper)
        # bl stock root constructor -> bl clock timer constructor wrapper
        self.asf.write_thumb2_bl_target(ctor_call, ctor_wrapper)
        self.asf.write_u32(timer_slot, timer_callback | 1)

        if AS11_PATCH_VERSIONS[ver].get("custom_settings"):
            self.enabled_custom_settings_features.add("header_clock")

        print(
            "Patching header clock... build/%s_%s.bin (%dB) at 0x%08X; usage: %s" %
            (AS11_HEADER_CLOCK_PAYLOAD, ver, len(data), flash, self.header_clock_usage)
        )
        return PatchOutcome.ok()

    def custom_patch_settings_header_clock(self):
        """Add the Clock switch to Configuration."""
        setting = self.custom_setting_claim("RIM", "patch-header-clock", custom_name="HeaderClockEnable")
        self.custom_setting_define(setting, default_option=0)
        label = self.custom_text("Clock", {"English": "Clock", "French": "Horloge", "German": "Uhr", "Polish": "Zegar"})
        self.custom_menu_add("configuration", setting, label, 0xFFFF, "text_value")
        self.custom_setting_bind(setting, AS11_HEADER_CLOCK_PAYLOAD, "header_clock_var_id")

    def backlight(self):
        """Set ambient thresholds, LCD levels, and transition delay."""
        anchors = self._patch_version_data("backlight")
        threshold_low, threshold_high, low, high, delay_ms = self.backlight_settings
        if not 0 <= threshold_low <= threshold_high <= 255:
            raise ValueError("backlight thresholds must satisfy 0 <= low <= high <= 255")
        if not 0 <= low <= high <= 100:
            raise ValueError("backlight levels must satisfy 0 <= low <= high <= 100")
        if not 0 <= delay_ms <= 65534:
            raise ValueError("backlight delay must be 0..65534 ms")

        # The native comparison is elapsed > delay; MOVW loads delay + 1.
        immediate = delay_ms + 1
        delay_instruction = struct.pack("<HH",
            0xF240 | ((immediate >> 12) & 0xF) | (((immediate >> 11) & 1) << 10),
            0x0100 | (((immediate >> 8) & 7) << 12) | (immediate & 0xFF))

        self.asf.patch_exact(anchors["threshold_low"], "0a28", struct.pack("<H", 0x2800 | threshold_low))
        self.asf.patch_exact(anchors["threshold_high"], "1328", struct.pack("<H", 0x2800 | threshold_high))
        # Constructor arguments for channel 3 (LCD): r3 = low, stack = high.
        self.asf.patch_exact(anchors["low"], "1423", struct.pack("<H", 0x2300 | low))
        self.asf.patch_exact(anchors["high"], "6421", struct.pack("<H", 0x2100 | high))
        self.asf.patch_exact(anchors["delay_ms"], "40f6b931", delay_instruction)
        print("Patching backlight... ambient thresholds=%d/%d, LCD=%d/%d%%, delay=%d ms" %
              (threshold_low, threshold_high, low, high, delay_ms))
        return PatchOutcome.ok()

    def scroll_animation(self):
        """Increase the native scroll step by 50%, retaining its timer interval."""
        ver = self._payload_version_key()
        anchors = self._patch_version_data("scroll_animation", ver)
        data, _, elf_path = self._load_versioned_payload(AS11_SCROLL_ANIMATION_PAYLOAD)
        entry = self._elf_symbol_addr(elf_path, "start")
        resume = self._elf_symbol_addr(elf_path, "scroll_animation_resume")
        displaced = self._elf_symbol_addr(elf_path, "scroll_animation_displaced")
        site = self.asf.ptr_to_off(anchors["step_init"])
        before = bytes.fromhex(anchors["before"])
        if len(before) != self._elf_symbol_size(elf_path, "scroll_animation_displaced"):
            raise ValueError("scroll_animation: displaced instruction size does not match")
        if site is None or self.asf.fw[site:site + len(before)] != before:
            raise ValueError("scroll_animation: step initialization does not match")
        branch = self.asf.thumb2_bw_bytes(site, entry) + bytes.fromhex("00bf")

        self._inject_payload(AS11_SCROLL_ANIMATION_PAYLOAD, data)
        self.asf.patch(before, addr=self.asf.ptr_to_off(displaced))
        self.asf.write_u32(self.asf.ptr_to_off(resume), (anchors["step_init"] + len(before)) | 1)
        self.asf.patch(branch, addr=site)
        return PatchOutcome.ok("1.5x scroll step; native timer interval")

    def flow_wave(self):
        """Draw flow and mask pressure on the reclaimed Reminders page."""
        ver = self._payload_version_key()
        anchors = AS11_PATCH_VERSIONS.get(ver, {}).get("flow_wave")
        if anchors is None:
            return PatchOutcome.skip("Flow view payload not ported to this APPX")
        data, _, elf_path = self._load_versioned_payload(AS11_FLOW_WAVE_PAYLOAD)
        ctor = self._elf_symbol_addr(elf_path, "start")
        layout_addr = self._elf_symbol_addr(elf_path, "flow_layout")
        gui_call = self.asf.ptr_to_off(anchors["gui_update_call"])
        stock_update = self._elf_symbol_addr(elf_path, "user_interface_update_gui_state_and_cache")
        gui_wrapper = self._elf_symbol_addr(elf_path, "flow_wave_update_gui")
        therapy_predicate = self._elf_symbol_addr(elf_path, "GuiMenuCentre_is_therapy_page")
        therapy_wrapper = self._elf_symbol_addr(elf_path, "flow_wave_is_therapy_page")
        therapy_calls = [self.asf.ptr_to_off(anchors[name]) for name in ("therapy_page_state_call", "therapy_page_policy_call")]
        if self.asf.read_thumb2_bl_target(gui_call) != stock_update:
            raise ValueError("flow_wave: GUI update call does not match")
        if any(self.asf.read_thumb2_bl_target(off) != therapy_predicate for off in therapy_calls):
            raise ValueError("flow_wave: therapy-page classification call does not match")

        page_start = self.asf.ptr_to_off(anchors["page_build_start"])
        page_store = self.asf.ptr_to_off(anchors["page_store"])
        # Native block: movs r7,#4; movs r0,#0x50 ... str.w r0,[r9,#offset].
        if (bytes(self.asf.fw[page_start:page_start + 4]) != bytes.fromhex("04275020") or
                bytes(self.asf.fw[page_store:page_store + 2]) != bytes.fromhex("c9f8")):
            raise ValueError("flow_wave: Reminders page construction does not match")
        # The final store selects the page slot. MenuCentre's pointer array
        # follows one 32-bit word, hence offset / 4 - 1.
        page_index = self.asf.u16(page_store + 2) // 4 - 1
        # The payload adds Flow (raw TSS=2) to this existing action switch,
        # preserving its native Simple and Pressure destinations.
        tss_switch = self.asf.u32(self.asf.ptr_to_off(anchors["tss_switch_pointer"]))

        self._inject_payload(AS11_FLOW_WAVE_PAYLOAD, data)
        # flow_layout in the C payload: native switch pointer, reclaimed page ID.
        self.asf.patch(struct.pack("<II", tss_switch, page_index), addr=self.asf.ptr_to_off(layout_addr))

        # Reminders construction -> mov r0,r9; mov r1,r4; bl Flow ctor; b.w continuation.
        # r9 is MenuCentre, r4 is the UI root. Skip all Reminders child
        # construction too, so no unused widgets or allocations are left behind.
        self.asf.patch(bytes.fromhex("48462146"), addr=page_start)
        self.asf.write_thumb2_bl_target(page_start + 4, ctor)
        self.asf.patch(self.asf.thumb2_bw_bytes(page_start + 8, anchors["page_build_end"]), addr=page_start + 8)

        # bl stock GUI update -> bl wrapper that also samples before LCD sleep gating.
        # Capture belongs to the outer UI poll, so it continues while asleep
        # and does not depend on paint callbacks or scroll animations.
        self.asf.write_thumb2_bl_target(gui_call, gui_wrapper)
        # bl native therapy-page predicate -> bl predicate including the Flow page.
        # Both state publication and UI policy must treat the reused slot as
        # a therapy screen, rather than as the former Reminders page.
        for off in therapy_calls:
            self.asf.write_thumb2_bl_target(off, therapy_wrapper)

        # Make raw option 2 selectable without changing the user's default style.
        row = self.asf.find_descriptors("TSS", ("g5",))[0]
        self.asf.write_descriptor_fields(row, {"option_mask": row["option_mask"] | 4})
        print("Patching Flow therapy view... native page %d, reclaiming Reminders" % page_index)
        return PatchOutcome.ok()

    def custom_patch_settings_flow_wave(self):
        """Reclaim the Reminders page for the Flow view."""
        # Removes Reminders navigation and its scheduler. Flow reuses the page,
        # not the reminder variables.
        self.custom_settings_reclaim("reminders")

    def screen_keep_awake(self):
        """Toggle LCD inactivity suppression with a three-finger hold."""
        ver = self._payload_version_key()
        anchors = self._patch_version_data("screen_keep_awake", ver)
        data, _, elf_path = self._load_versioned_payload(AS11_SCREEN_KEEP_AWAKE_PAYLOAD)
        report_wrapper = self._elf_symbol_addr(elf_path, "start")
        ui_wrapper = self._elf_symbol_addr(elf_path, "screen_keep_awake_process_touch_events")
        fade_wrapper = self._elf_symbol_addr(elf_path, "screen_keep_awake_schedule_transition")
        intensity_wrapper = self._elf_symbol_addr(elf_path, "screen_keep_awake_select_target_intensity")
        stock_report = self._elf_symbol_addr(elf_path, "touch_screen_controller_process_report")
        stock_ui = self._elf_symbol_addr(elf_path, "user_interface_process_touch_events")
        stock_transition = self._elf_symbol_addr(elf_path, "led_channel_schedule_transition")
        stock_intensity = self._elf_symbol_addr(elf_path, "led_channel_select_target_intensity")

        report_slot = self.asf.ptr_to_off(anchors["touch_report_vtable_slot"])
        ui_call = self.asf.ptr_to_off(anchors["process_touch_events_call"])
        fade_call = self.asf.ptr_to_off(anchors["fade_transition_call"])
        intensity_call = self.asf.ptr_to_off(anchors["target_intensity_call"])
        if self.asf.u32(report_slot) != (stock_report | 1):
            raise ValueError("screen_keep_awake: touch-report vtable slot does not match")
        if self.asf.read_thumb2_bl_target(ui_call) != stock_ui:
            raise ValueError("screen_keep_awake: touch-event consumer call does not match")
        if self.asf.read_thumb2_bl_target(fade_call) != stock_transition:
            raise ValueError("screen_keep_awake: LCD fade transition call does not match")
        if self.asf.read_thumb2_bl_target(intensity_call) != stock_intensity:
            raise ValueError("screen_keep_awake: target intensity call does not match")

        flash, _off = self._inject_payload(AS11_SCREEN_KEEP_AWAKE_PAYLOAD, data)
        # vtable: stock report processor -> three-finger gesture wrapper
        self.asf.write_u32(report_slot, report_wrapper | 1)
        # bl stock touch consumer -> bl post-consumer fade wrapper
        self.asf.write_thumb2_bl_target(ui_call, ui_wrapper)
        # bl stock timeout transition -> bl LCD-aware transition wrapper
        self.asf.write_thumb2_bl_target(fade_call, fade_wrapper)
        # bl stock target selector -> bl LCD inactivity-stage filter
        self.asf.write_thumb2_bl_target(intensity_call, intensity_wrapper)
        state_init = anchors["runtime_state_init"]
        # strb.w r0,[r4,#0x68] -> str.w r0,[r4,#0x68]
        # The wider store initializes the two alignment bytes used for state.
        self.asf.patch_exact(state_init["address"], state_init["before"], state_init["after"])

        print(
            "Patching screen keep-awake gesture... "
            "build/%s_%s.bin (%dB) at 0x%08X" %
            (AS11_SCREEN_KEEP_AWAKE_PAYLOAD, ver, len(data), flash)
        )
        return PatchOutcome.ok("three-finger hold")

    def ble_oxi_fallback(self):
        """Retry unbonded pulse oximeters without security after pairing fails."""
        ver = self._payload_version_key()
        anchors = self._patch_version_data("ble_oxi_fallback", ver)
        data, _, elf_path = self._load_versioned_payload(AS11_BLE_OXI_FALLBACK_PAYLOAD)
        hooks = {
            "ble_oxi_gatt_client_on_stack_event": "start",
            "ble_oxi_gatt_client_queue_connect": "ble_oxi_fallback_queue_connect",
            "ble_oxi_gatt_client_request_disconnect": "ble_oxi_fallback_disconnect",
            "thunk_ble_oxi_gatt_client_queue_connect": "ble_oxi_fallback_queue_connect_adjustor",
            "this_adjustor_ble_oxi_gatt_client_request_disconnect": "ble_oxi_fallback_disconnect_adjustor",
        }

        # Both native interfaces must pass through the request/cancel wrappers
        # so a new request gets one retry and cancellation cannot reopen a link.
        replacements = []
        for stock_name, wrapper_name in hooks.items():
            slot = self.asf.ptr_to_off(anchors[stock_name])
            original = self._elf_symbol_addr(elf_path, stock_name)
            wrapper = self._elf_symbol_addr(elf_path, wrapper_name)
            if slot is None or self.asf.u32(slot) != (original | 1):
                raise ValueError("ble_oxi_fallback: %s vtable slot does not match" % stock_name)
            replacements.append((slot, wrapper | 1))

        flash, _off = self._inject_payload(AS11_BLE_OXI_FALLBACK_PAYLOAD, data)
        for slot, wrapper in replacements:
            self.asf.write_u32(slot, wrapper)
        print("Patching BLE oximeter pairing fallback... build/%s_%s.bin (%dB) at 0x%08X" %
              (AS11_BLE_OXI_FALLBACK_PAYLOAD, ver, len(data), flash))
        return PatchOutcome.ok("one unencrypted retry for unbonded PLX peers")

    def vid_spoof(self):
        """Set VID from MOP after the stock writeback completes."""
        outcome = self.mop_callback_dispatcher_available()
        if outcome.status != "OK":
            return outcome
        data, ver, elf_path = self._load_versioned_payload(AS11_VID_SPOOF_PAYLOAD)
        handler = self._elf_symbol_addr(elf_path, "start")
        flash, _off = self._inject_payload(AS11_VID_SPOOF_PAYLOAD, data)
        self.mop_callback_register_handler(handler, "vid_spoof")
        print(
            "Patching runtime VID spoof... build/%s_%s.bin (%dB) at 0x%08X" %
            (AS11_VID_SPOOF_PAYLOAD, ver, len(data), flash)
        )
        return PatchOutcome.ok()

    def patch_edf_superset(self):
        """Expose the official S11 EDF schema superset."""
        try:
            from as11_edf_superset import patch_edf_superset
        except ImportError:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            sys.path.insert(0, script_dir)
            from as11_edf_superset import patch_edf_superset

        patch_edf_superset(self.asf)
        return PatchOutcome.ok()

    def enable_airbreak_info(self):
        """Request the runtime AirbreakInfo RPC object."""
        self.airbreak_info_enabled = True
        return PatchOutcome.ok()

    def _airbreak_info_manifest(self):
        patch_statuses = {}
        for status in ("OK", "WARN", "SKIP"):
            names = sorted(
                airbreak_patch_name(name)
                for name, outcome in self.patch_outcomes.items()
                if outcome == status
            )
            if names:
                patch_statuses[status.lower()] = names

        return {
            "schema": 4,
            "version": airbreak_version(),
            "builtAt": airbreak_build_timestamp(),
            "patches": patch_statuses,
            "disabledFeatures": sorted(self.disabled_stock_features),
            "dataItems": dict(sorted(self.claimed_dataitems.items())),
        }

    def finalize_airbreak_info(self):
        """Install AirbreakInfo and the OpenFGBL RPC objects."""
        if not self.airbreak_info_enabled:
            return PatchOutcome.skip("AirbreakInfo disabled")

        outcome = self.rpc_dispatcher_available()
        if outcome.status != "OK":
            return outcome
        ver = self._payload_version_key()
        data, _payload_ver, elf_path = self._load_versioned_payload(AS11_AIRBREAK_INFO_PAYLOAD)
        rpc_object = self._elf_symbol_addr(elf_path, "airbreak_info_rpc_object")
        version_object = self._elf_symbol_addr(elf_path, "openfgbl_version_rpc_object")
        policy_object = self._elf_symbol_addr(elf_path, "openfgbl_policy_rpc_object")
        manifest_addr = self._elf_symbol_addr(elf_path, "airbreak_info_json")
        manifest_capacity = self._elf_symbol_size(elf_path, "airbreak_info_json")
        manifest_length_addr = self._elf_symbol_addr(elf_path, "airbreak_info_json_length")

        manifest = json.dumps(
            self._airbreak_info_manifest(),
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        if len(manifest) > manifest_capacity:
            raise ValueError(
                "AirbreakInfo manifest is %d bytes; payload capacity is %d" %
                (len(manifest), manifest_capacity)
            )

        flash, _off = self._inject_payload(AS11_AIRBREAK_INFO_PAYLOAD, data)
        self.rpc_object_register(rpc_object, "AirbreakInfo")
        self.rpc_object_register(version_object, "OpenFgblVersion")
        self.rpc_object_register(policy_object, "OpenFgblPolicy")
        self.asf.patch(manifest, addr=manifest_addr - self.asf.FLASH_BASE, verbose=False)
        self.asf.write_u32(manifest_length_addr - self.asf.FLASH_BASE, len(manifest))

        print("  AirbreakInfo: build/%s_%s.bin (%dB) at 0x%08X; manifest %dB" % (AS11_AIRBREAK_INFO_PAYLOAD, ver, len(data), flash, len(manifest)))
        return PatchOutcome.ok("Get AirbreakInfo")


PATCH_OPTIONS = patch_options.load("air11")


def build_arg_parser():
    parser = argparse.ArgumentParser(description="Patch AirSense/AirCurve 11 firmware.", allow_abbrev=False)
    parser.add_argument("INFILE", help="Full 2 MiB firmware dump or raw 1920 KiB APCX (CONF+APPL)")
    parser.add_argument("OUTFILE", help="Output patched file")
    parser.add_argument("OPERATION", choices=["INFO", "PATCH"], help="Operation to perform")
    PATCH_OPTIONS.add_arguments(parser)
    PATCH_OPTIONS.add_run_arguments(parser)
    return parser


def run_patcher(args, detail_log=None):

    with open(args.INFILE, "rb") as f:
        asf = S11Firmware(f)

    asf.print_info()
    if args.OPERATION == "INFO":
        return 0

    asf.prepare_for_patching()
    fgbl_integrity_required = asf.has_fgbl and any(
        version_data["bid"] == asf.bid and "integrity_check" in version_data
        for version_data in AS11_FGBL_PATCH_VERSIONS.values()
    )
    if fgbl_integrity_required and any(
            PATCH_OPTIONS.selected(args, PATCH_OPTIONS.patch(name))
            for name in ("patch-fgbl-service", "patch-ota-signature-check")):
        if args.patch_integrity_check is False:
            raise ValueError("selected FGBL 2.1 patches require --patch-integrity-check y")
        args.patch_integrity_check = True
    rpc_method_permissions = {
        method: dict(vcid_permissions)
        for method, vcid_permissions in DEFAULT_RPC_METHOD_PERMISSIONS.items()
    }
    rpc_dataitem_permissions = {
        target: dict(flag_permissions)
        for target, flag_permissions in DEFAULT_RPC_DATAITEM_PERMISSIONS.items()
    }
    for kind, target, selector, allowed in args.rpc_permission or ():
        if kind == "method":
            rpc_method_permissions.setdefault(target, {})[selector] = allowed
        else:
            rpc_dataitem_permissions.setdefault(target, {})[selector] = allowed

    patches = S11FirmwarePatches(
        asf,
        rpc_method_permissions=rpc_method_permissions,
        rpc_dataitem_permissions=rpc_dataitem_permissions,
        cloud_firmware_change_mode=args.cloud_firmware_change_mode,
        header_clock_usage=args.header_clock_usage,
        startup_logo=args.startup_logo,
        backlight_threshold_low=args.backlight_threshold_low,
        backlight_threshold_high=args.backlight_threshold_high,
        backlight_low=args.backlight_low,
        backlight_high=args.backlight_high,
        backlight_delay_ms=args.backlight_delay_ms,
    )

    outcomes = apply_patch_phases(PATCH_OPTIONS, patches, args, detail_log, require_explicit=True)
    for option, outcome in outcomes.items():
        patches.record_patch_outcome(option, outcome)


    print("\n=== Finalization")
    custom_settings_outcome = apply_reported_patch(
        "finalize-custom-settings", patches.finalize_custom_settings, args, detail_log, switch="patch-custom-settings")
    if "patch-custom-settings" in patches.patch_outcomes:
        patches.record_patch_outcome("patch-custom-settings", custom_settings_outcome)

    applied = {option for option, status in patches.patch_outcomes.items() if status in ("OK", "WARN")}
    errors = PATCH_OPTIONS.missing_dependencies(applied)
    if errors:
        raise ValueError("; ".join(errors))

    apply_reported_patch("finalize-storage", patches.finalize_storage, args, detail_log)
    if custom_settings_outcome.status == "OK":
        apply_reported_patch("finalize-enum-labels", patches.finalize_enum_labels, args, detail_log)

    mop_dispatcher_outcome = apply_reported_patch(
        "patch-mop-callback-dispatcher",
        patches.patch_mop_callback_dispatcher,
        args,
        detail_log,
    )
    if (patches.mop_callback_dispatcher_outcome is not None or
            patches.mop_callback_handlers):
        patches.record_patch_outcome(
            "patch-mop-callback-dispatcher", mop_dispatcher_outcome
        )

    if patches.airbreak_info_enabled:
        airbreak_info_outcome = apply_reported_patch(
            "finalize-airbreak-info", patches.finalize_airbreak_info, args, detail_log, switch="patch-airbreak-info")
        patches.record_patch_outcome("patch-airbreak-info", airbreak_info_outcome)

    apply_reported_patch("patch-rpc-dispatcher", patches.patch_rpc_dispatcher, args, detail_log)

    def write_image():
        asf.fix_crcs()
        asf.write_output(args.OUTFILE, args.overwrite)

    run_unreported_step(write_image, args, detail_log)
    return 0


def main(argv=None):
    return run_main(build_arg_parser(), PATCH_OPTIONS, run_patcher, argv)


if __name__ == "__main__":
    exit_with(main)
