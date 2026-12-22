# Air11 external SPI NOR dumper for OpenOCD
#
# SPI5_SCK  = PH6  AF5
# SPI5_MISO = PH7  AF5
# SPI5_MOSI = PF9  AF5
# NOR_CS    = PH5  GPIO output, active low
#
# The script configures SPI5, loads build/as11-nor-sram-reader.bin into AXI
# SRAM, and uses the target-resident reader to copy the 16 MiB NOR into SRAM
# chunks. OpenOCD then writes each chunk to the output file.
#
# Typical use:
#   make as11-nor-sram-reader
#   ./run-ocd.sh as11
#   > as11_nor_dump as11-nor.bin

namespace eval as11_nor {

variable AS11_NOR_SIZE         0x01000000
variable AS11_NOR_STUB_ADDR    0x24000000
variable AS11_NOR_STUB_BUFFER  0x24001000
variable AS11_NOR_STUB_BUFSIZE 0x0007D000
variable AS11_NOR_STUB_STACK   0x24080000
variable AS11_NOR_STUB_DONE_PC -1

variable AS11_NOR_STUB_PATH [file join \
    [file normalize [file join [file dirname [info script]] ..]] \
    build as11-nor-sram-reader.bin]

proc _prepare_hardware {} {
    variable AS11_NOR_XPSR

    halt
    ::as11_freeze_iwdg_and_check_halt
    set AS11_NOR_XPSR [::as11_sram::xpsr_name]
    ::as11_sram::disable_mpu
    ::as11_nor_spi5::setup
    echo "Air11 NOR SPI5 ready: SCK=PH6 MISO=PH7 MOSI=PF9 CS=PH5"
}

proc _check_stub {} {
    variable AS11_NOR_STUB_ADDR
    variable AS11_NOR_STUB_BUFFER
    variable AS11_NOR_STUB_DONE_PC
    variable AS11_NOR_STUB_PATH

    if {![file isfile $AS11_NOR_STUB_PATH]} {
        error "SRAM reader stub not found: $AS11_NOR_STUB_PATH; run: make as11-nor-sram-reader"
    }

    set stub_size [file size $AS11_NOR_STUB_PATH]
    set stub_limit [expr {$AS11_NOR_STUB_BUFFER - $AS11_NOR_STUB_ADDR}]
    if {$stub_size <= 0 || $stub_size > $stub_limit} {
        error [format "invalid SRAM reader size: %d bytes, maximum %d" $stub_size $stub_limit]
    }

    set data [::read_image_part $AS11_NOR_STUB_PATH 0 $stub_size]
    if {[string bytelength $data] != $stub_size} {error "Short read from $AS11_NOR_STUB_PATH"}
    set bkpt [binary format H* "abbe"]
    set bkpt_off [string first $bkpt $data]
    if {$bkpt_off < 0} {
        error "SRAM reader stub has no BKPT #0xAB marker: $AS11_NOR_STUB_PATH"
    }
    if {[string first $bkpt $data [expr {$bkpt_off + 1}]] >= 0} {
        error "SRAM reader stub has multiple BKPT #0xAB markers: $AS11_NOR_STUB_PATH"
    }

    set AS11_NOR_STUB_DONE_PC [expr {$AS11_NOR_STUB_ADDR + $bkpt_off}]
}

proc _run_stub {addr len} {
    variable AS11_NOR_XPSR
    variable AS11_NOR_STUB_ADDR
    variable AS11_NOR_STUB_BUFFER
    variable AS11_NOR_STUB_BUFSIZE
    variable AS11_NOR_STUB_DONE_PC
    variable AS11_NOR_STUB_STACK

    if {$len <= 0 || $len > $AS11_NOR_STUB_BUFSIZE} {
        error [format "stub read length out of range: %d, maximum %d" $len $AS11_NOR_STUB_BUFSIZE]
    }

    ::as11_sram::run $AS11_NOR_XPSR $AS11_NOR_STUB_ADDR $AS11_NOR_STUB_STACK $AS11_NOR_STUB_DONE_PC \
        r0 $addr r1 $len r2 $AS11_NOR_STUB_BUFFER
}

proc _with_detail {message detail} {
    set detail [string trim $detail]
    if {$detail ne ""} {append message ": $detail"}
    return $message
}

proc _read_sram {chunk len pc} {
    variable AS11_NOR_STUB_BUFFER

    set attempts 3
    for {set attempt 1} {$attempt <= $attempts} {incr attempt} {
        set context "$chunk (attempt $attempt/$attempts)"
        if {$attempt > 1} {
            # Let OpenOCD poll and reconnect. Only reuse the buffer if the
            # reader is still halted at the same breakpoint.
            echo "$failure. Retrying in 1 s..."
            sleep 1000
            if {[catch {::as11_check_halt 0} detail options]} {
                set failure [_with_detail "$context: target check failed" $detail]
                if {[dict get $options -errorcode] ne "AS11 TRANSPORT"} {error $failure}
                continue
            }
            if {[catch {dict get [get_reg -force {pc}] pc} current]} {
                set failure [_with_detail "$context: reader PC check failed" $current]
                continue
            }
            if {$current != $pc} {
                error [format "%s: reader PC changed from 0x%08X to 0x%08X" $context $pc $current]
            }
        }

        if {![catch {::as11_read_target_bytes $AS11_NOR_STUB_BUFFER $len} detail options]} {
            return $detail
        }
        if {[dict get $options -errorcode] ne "AS11 TRANSPORT"} {error [_with_detail $context $detail]}
        set failure [_with_detail "$context: dump_image failed" $detail]
    }
    error $failure
}

proc _read_chunk {addr len} {
    set chunk [format "NOR chunk at 0x%06X" $addr]
    if {[catch {_run_stub $addr $len} pc]} {
        error [_with_detail "$chunk: SRAM reader failed" $pc]
    }

    _read_sram $chunk $len $pc
}

proc _write_dump {outfile t0} {
    variable AS11_NOR_SIZE
    variable AS11_NOR_STUB_BUFSIZE

    set output [open $outfile wb]
    try {
        fconfigure $output -translation binary
        echo [format "Dumping Air11 NOR: %d bytes to %s (%d-byte SRAM chunks)" $AS11_NOR_SIZE $outfile $AS11_NOR_STUB_BUFSIZE]

        set next_report 0x100000
        for {set addr 0} {$addr < $AS11_NOR_SIZE} {incr addr $AS11_NOR_STUB_BUFSIZE} {
            set len $AS11_NOR_STUB_BUFSIZE
            if {[expr {$addr + $len}] > $AS11_NOR_SIZE} {
                set len [expr {$AS11_NOR_SIZE - $addr}]
            }

            puts -nonewline $output [_read_chunk $addr $len]
            # Jim Tcl can silently discard a buffered write error on close.
            flush $output

            set done [expr {$addr + $len}]
            if {$done < $AS11_NOR_SIZE && ($addr == 0 || $done >= $next_report)} {
                set pct [expr {100.0 * $done / $AS11_NOR_SIZE}]
                set elapsed [expr {([clock milliseconds] - $t0) / 1000.0}]
                echo [format "  0x%06X / 0x%06X  %5.1f%%  %.0fs" $done $AS11_NOR_SIZE $pct $elapsed]
                while {$next_report <= $done} {
                    incr next_report 0x100000
                }
            }
        }
    } finally {
        close $output
    }

    set size [file size $outfile]
    if {$size != $AS11_NOR_SIZE} {
        error [format "NOR dump %s: got %d bytes, expected %d" $outfile $size $AS11_NOR_SIZE]
    }

    set elapsed [expr {([clock milliseconds] - $t0) / 1000.0}]
    echo [format "NOR dump complete: %d bytes in %.0fs -> %s" $size $elapsed $outfile]
}

proc dump {outfile} {
    variable AS11_NOR_STUB_PATH
    variable AS11_NOR_STUB_ADDR

    if {$outfile eq ""} {
        error "output filename must not be empty"
    }
    _check_stub

    set t0 [clock milliseconds]
    set failed [catch {
        set operation "NOR hardware setup"
        _prepare_hardware
        set operation "Loading SRAM reader"
        load_image $AS11_NOR_STUB_PATH $AS11_NOR_STUB_ADDR bin
        set operation "Writing NOR dump to $outfile"
        _write_dump $outfile $t0
    } failure]

    # AXI SRAM now contains the reader and NOR data. Never resume the saved
    # firmware context; restart the device from reset on every exit path.
    echo "Resetting target after NOR dump..."
    set reset_failed [catch {::as11_reset_run} reset_failure]

    if {$failed} {
        if {[string trim $failure] eq ""} {set failure "$operation failed"}
        if {$reset_failed} {append failure "\n$reset_failure"}
        error $failure
    }
    if {$reset_failed} {error $reset_failure}
}

}

proc ::as11_nor_dump {outfile} {
    ::as11_nor::dump $outfile
}

if {![info exists ::run_ocd_batch]} {
    echo "Loaded Air11 SPI5 NOR dumper. Run: as11_nor_dump <outfile>"
}
