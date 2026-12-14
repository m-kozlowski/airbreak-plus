"""OpenFGBL policy byte shared by the image manifest and CAN SECURITY_INFO."""

from enum import IntFlag


class OpenFgblPolicy(IntFlag):
    REQUIRE_OTA0006_SIGNATURE = 1 << 0
    REQUIRE_APCX_SIGNATURES = 1 << 1
    DISALLOW_OTA0005_FGBL = 1 << 2
    DISALLOW_OTA0006_FGBL = 1 << 3

    @classmethod
    def decode(cls, value):
        if value & 0xf0:
            raise ValueError(f"unknown OpenFGBL policy bits in 0x{value:02x}")
        return cls(value)
