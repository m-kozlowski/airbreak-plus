# Air 10 EEPROM service. The running firmware transfers files to/from its SD card.
namespace eval eeprom {
    # Command             ETR  Confirmation    Operation
    variable actions {
        sd-backup-raw       {3 {}               {Back up 256 KiB to EEPROM/EEPROM.dat}}
        sd-restore-raw      {4 {--yes}          {Overwrite EEPROM from EEPROM/EEPROM.dat}}
        sd-export-tree      {5 {}               {Copy the EEPROM root and one directory level to SD}}
        sd-import-tree      {6 {--yes}          {Import the root, DATALOG, ERRORLOG and SETTINGS from SD}}
        erase-logical-pages {1 {--yes --really} {Zero EEPROM pages 0..501}}
        format-eep-fat      {2 {--yes --really} {Reformat the EEPROM filesystem}}
    }

    proc help {} {
        variable actions
        echo "Air 10 EEPROM commands (Standby, device SD card):"
        dict for {name spec} $actions {
            lassign $spec request flags description
            echo [format "  %-44s %s" "eeprom::$name $flags" $description]
        }
        echo "Erase and format can destroy serial numbers and calibration data."
    }

    proc _layout {} {
        set bid [patch::read_string 0x3f80 10]
        switch -- $bid {
            SX577-0200 { set cdx [patch::read_string 0x40000 10] }
            SX585-0200 { set cdx [patch::read_string 0x20000 10] }
            default { error "eeprom: unsupported bootloader $bid" }
        }

        # g[8] value bytes: ROP, ZRM, CAL, ETR.
        switch -- $cdx {
            SX567-0302 - SX567-0305 { return {0x2001073a 0x2001073e 0x20010832 0x2001090e} }
            SX567-0306 - SX567-0401 { return {0x200104a6 0x200104aa 0x2001059e 0x2001067e} }
            SX567-0402              { return {0x200104b2 0x200104b6 0x200105aa 0x2001068a} }
            SX584-0204 - SX584-0205 { return {0x2000ccce 0x2000ccd2 0x2000cdf6 0x2000cefa} }
            default { error "eeprom: unsupported CDX version $cdx" }
        }
    }

    proc _byte {addr} {
        lindex [read_memory $addr 8 1] 0
    }

    proc _wait {name addr value seconds} {
        set deadline [expr {[clock milliseconds] + 1000 * $seconds}]
        while {[_byte $addr] != $value} {
            if {[clock milliseconds] >= $deadline} {
                error "eeprom: timed out waiting for $name=$value"
            }
            sleep 100
        }
    }

    proc _run {name flags} {
        variable actions
        lassign [dict get $actions $name] request required description
        if {$flags ne $required} {
            error "$description. Usage: eeprom::$name $required"
        }
        if {[[target current] curstate] ne "running"} {
            error "eeprom: firmware must be running"
        }
        lassign [_layout] rop zrm cal etr
        if {[_byte $zrm] != 1 || [_byte $rop] != 0} {
            error "eeprom: device must be in Standby"
        }
        if {[_byte $cal] != 0 || [_byte $etr] != 0} {
            error "eeprom: CAL and ETR must be idle"
        }

        echo "$description..."
        try {
            write_memory $rop 8 4
            _wait ZRM $zrm 6 10
            write_memory $cal 8 0x0b
            write_memory $etr 8 $request
            _wait ETR $etr 0 300
            # Leaving the service also clears ETR.
            if {[_byte $zrm] != 6 || [_byte $cal] != 0x0b} {
                error "eeprom: device left the EEPROM service; $name result unknown"
            }
        } finally {
            # Do not interrupt a transfer that outlasted the host timeout.
            if {[_byte $etr] != 0} {
                echo "ETR still active; leaving the device in Calibration."
            } elseif {[_byte $rop] == 4} {
                write_memory $cal 8 0
                write_memory $rop 8 0
                _wait ZRM $zrm 1 10
            }
        }
        return "eeprom: $name finished."
    }

    proc sd-backup-raw {}           { _run sd-backup-raw {} }
    proc sd-restore-raw {args}      { _run sd-restore-raw $args }
    proc sd-export-tree {}          { _run sd-export-tree {} }
    proc sd-import-tree {args}      { _run sd-import-tree $args }
    proc erase-logical-pages {args} { _run erase-logical-pages $args }
    proc format-eep-fat {args}      { _run format-eep-fat $args }
}

if {[info level] == 0} {
    eeprom::help
} else {
    echo "[info script] loaded."
    echo {    eeprom::help for instructions}
}
