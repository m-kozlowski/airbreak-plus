# AirSense/AirCurve 11 SecurityData key reader for OpenOCD.
#
# Uses mrw and mmw from the STM32H7 target configuration.
#   - halt the running application before touching SPI NOR
#   - configure only SPI5 pins/peripheral known from firmware:
#       SCK=PH6 MISO=PH7 MOSI=PF9 CS=PH5
#   - read a 32-byte slot from the second half of SecurityData
#   - print the raw key as 64 hex characters
#   - reset-run after the read attempt
#

namespace eval as11_keys {
    # Slot 0 is the OTA key. APPL exposes slots 4..7 together to Steehl;
    # the roles of slots 1..3 are not identified.
    variable OTA_PAGE 0x100
    variable KEY_SIZE 0x20
    variable KEY_SLOTS 8
    variable OTA_INDEX 0

    proc _wait {mask name} {
        set sr 0
        for {set i 0} {$i < 3000} {incr i} {
            set sr [::mrw [::as11_nor_spi5::register 0x14]]
            if {($sr & $mask) != 0} {
                return
            }
        }
        error [format "SPI5 timeout waiting for %s; SR=0x%08X" $name $sr]
    }

    proc _read32 {addr} {
        set len 32
        set frames [expr {$len + 4}]
        set words [expr {$frames / 4}]
        set cmd [expr {0x03 | ((($addr >> 16) & 0xff) << 8) | ((($addr >> 8) & 0xff) << 16) | (($addr & 0xff) << 24)}]
        set out {}

        ::as11_nor_spi5::cs_low
        set status [catch {
            mww [::as11_nor_spi5::register 0x00] 0x00001000
            mww [::as11_nor_spi5::register 0x18] 0xFFFFFFFF
            mww [::as11_nor_spi5::register 0x04] $frames
            mww [::as11_nor_spi5::register 0x00] 0x00001001

            for {set wi 0} {$wi < $words} {incr wi} {
                if {$wi == 0} {
                    set tx $cmd
                } else {
                    set tx 0
                }
                _wait 0x00000002 "TXP"
                mww [::as11_nor_spi5::register 0x20] $tx
                if {$wi == 0} {
                    mww [::as11_nor_spi5::register 0x00] 0x00001201
                }
                _wait 0x00000001 "RXP"
                set rx [::mrw [::as11_nor_spi5::register 0x30]]
                if {$wi != 0} {
                    for {set j 0} {$j < 4} {incr j} {
                        lappend out [expr {($rx >> ($j * 8)) & 0xff}]
                    }
                }
            }
            _wait 0x00000008 "EOT"
            mww [::as11_nor_spi5::register 0x18] 0xFFFFFFFF
            mww [::as11_nor_spi5::register 0x00] 0x00001000
        } err]
        ::as11_nor_spi5::cs_high
        if {$status != 0} {
            error $err
        }
        return $out
    }

    proc _all_same {bytes value} {
        foreach b $bytes {
            if {($b & 0xff) != $value} {
                return 0
            }
        }
        return 1
    }

    proc _hex {bytes} {
        set hex ""
        foreach b $bytes {
            append hex [format "%02X" [expr {$b & 0xff}]]
        }
        return $hex
    }

    proc _resolve_key_index {index} {
        variable KEY_SLOTS
        variable OTA_INDEX

        set name [string toupper $index]
        if {$name eq "OTA"} {
            return $OTA_INDEX
        }

        if {[catch {expr {int($index)}} idx] != 0} {
            error "invalid SecurityData slot: $index"
        }
        if {$idx < 0 || $idx >= $KEY_SLOTS} {
            error [format "SecurityData slot out of range: %d (valid 0..%d)" $idx [expr {$KEY_SLOTS - 1}]]
        }
        return $idx
    }

    proc _key_offset {idx} {
        variable OTA_PAGE
        variable KEY_SIZE
        return [expr {$OTA_PAGE + ($idx * $KEY_SIZE)}]
    }

    proc key {{index OTA}} {
        set idx [_resolve_key_index $index]
        set addr [_key_offset $idx]

        set status [catch {
            halt
            ::as11_freeze_iwdg_and_check_halt
            ::as11_nor_spi5::setup

            set key [_read32 $addr]
            if {[llength $key] != 32} {
                error "short SecurityData slot read"
            }
            if {[_all_same $key 0] || [_all_same $key 0xff]} {
                error "refusing suspicious all-00/all-ff SecurityData slot read"
            }

            set hex [_hex $key]
            echo $hex
            set hex
        } result opts]

        # Secure boot removes SWD access during reset. Batch mode exits next;
        # interactive sessions need polling restored for subsequent commands.
        set interactive [expr {![info exists ::run_ocd_batch]}]
        catch {poll off}
        catch {reset run}
        if {$interactive} {catch {poll on}}
        if {$status != 0} {
            error $result
        }
        return ""
    }

    proc help {} {
        echo {AS11 SecurityData key reader (::as11_keys)}
        echo {============================================}
        echo ""
        echo {  as11_keys::key          read OTA key slot, print hex, reset run}
        echo {  as11_keys::key OTA      same as above}
        echo {  as11_keys::key <index>  read raw SecurityData slot 0..7}
        echo {                            roles of slots 1..7 are unidentified}
    }
}

if {![info exists ::run_ocd_batch]} {
    if {[info level] == 0} {
        as11_keys::help
    } else {
        echo "[info script] loaded."
        echo {    as11_keys::key to fetch OTA key}
        echo {    as11_keys::help for instructions}
    }
}
