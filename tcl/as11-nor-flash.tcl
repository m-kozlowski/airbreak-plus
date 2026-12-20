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
#   > source tcl/as11-nor-flash.tcl
#   > as11_nor_dump as11-nor.bin

source [file join [file dirname [info script]] binary.tcl]

namespace eval as11_nor {

variable AS11_NOR_GPIOF_BASE   0x58021400
variable AS11_NOR_GPIOH_BASE   0x58021C00
variable AS11_NOR_RCC_AHB4ENR  0x580244E0
variable AS11_NOR_RCC_APB2ENR  0x580244F0
variable AS11_NOR_RCC_APB2RSTR 0x58024498
variable AS11_NOR_DBGMCU_CR    0x5C001004
variable AS11_NOR_MPU_CTRL     0xE000ED94
variable AS11_NOR_SPI5_BASE    0x40015000

variable AS11_NOR_SIZE         0x01000000
variable AS11_NOR_STUB_ADDR    0x24000000
variable AS11_NOR_STUB_BUFFER  0x24001000
variable AS11_NOR_STUB_BUFSIZE 0x0007D000
variable AS11_NOR_STUB_STACK   0x24080000
variable AS11_NOR_STUB_DONE_PC -1

variable AS11_NOR_MODER   0x00
variable AS11_NOR_OTYPER  0x04
variable AS11_NOR_OSPEEDR 0x08
variable AS11_NOR_PUPDR   0x0C
variable AS11_NOR_BSRR    0x18
variable AS11_NOR_AFRL    0x20
variable AS11_NOR_AFRH    0x24

variable AS11_SPI_CR1  0x00
variable AS11_SPI_CR2  0x04
variable AS11_SPI_CFG1 0x08
variable AS11_SPI_CFG2 0x0C
variable AS11_SPI_SR   0x14
variable AS11_SPI_IFCR 0x18

variable AS11_NOR_STUB_PATH [file join \
    [file normalize [file join [file dirname [info script]] ..]] \
    build as11-nor-sram-reader.bin]

proc _mrw {addr} {
    return [lindex [read_memory $addr 32 1] 0]
}

proc _rmw {addr clear_mask set_bits} {
    set value [_mrw $addr]
    mww $addr [expr {($value & ~$clear_mask) | $set_bits}]
}

proc _enable_clocks {} {
    variable AS11_NOR_RCC_AHB4ENR
    variable AS11_NOR_RCC_APB2ENR

    # GPIOFEN bit 5, GPIOHEN bit 7, SPI5EN bit 20.
    _rmw $AS11_NOR_RCC_AHB4ENR 0 0x000000A0
    _rmw $AS11_NOR_RCC_APB2ENR 0 0x00100000

    # Read back to let the clock enables settle before peripheral accesses.
    _mrw $AS11_NOR_RCC_AHB4ENR
    _mrw $AS11_NOR_RCC_APB2ENR
}

proc _reset_spi5 {} {
    variable AS11_NOR_RCC_APB2RSTR

    set reset_bit 0x00100000
    set value [_mrw $AS11_NOR_RCC_APB2RSTR]
    mww $AS11_NOR_RCC_APB2RSTR [expr {$value | $reset_bit}]
    mww $AS11_NOR_RCC_APB2RSTR [expr {$value & ~$reset_bit}]
}

proc _config_gpio {} {
    variable AS11_NOR_GPIOF_BASE
    variable AS11_NOR_GPIOH_BASE
    variable AS11_NOR_MODER
    variable AS11_NOR_OTYPER
    variable AS11_NOR_OSPEEDR
    variable AS11_NOR_PUPDR
    variable AS11_NOR_BSRR
    variable AS11_NOR_AFRL
    variable AS11_NOR_AFRH

    # PF9 -> SPI5 MOSI, AF5.
    _rmw [expr {$AS11_NOR_GPIOF_BASE + $AS11_NOR_MODER}]   0x000C0000 0x00080000
    _rmw [expr {$AS11_NOR_GPIOF_BASE + $AS11_NOR_OTYPER}]  0x00000200 0x00000000
    _rmw [expr {$AS11_NOR_GPIOF_BASE + $AS11_NOR_OSPEEDR}] 0x000C0000 0x00040000
    _rmw [expr {$AS11_NOR_GPIOF_BASE + $AS11_NOR_PUPDR}]   0x000C0000 0x00080000
    _rmw [expr {$AS11_NOR_GPIOF_BASE + $AS11_NOR_AFRH}]    0x000000F0 0x00000050

    # PH6/PH7 -> SPI5 SCK/MISO, AF5.
    _rmw [expr {$AS11_NOR_GPIOH_BASE + $AS11_NOR_MODER}]   0x0000F000 0x0000A000
    _rmw [expr {$AS11_NOR_GPIOH_BASE + $AS11_NOR_OTYPER}]  0x000000C0 0x00000000
    _rmw [expr {$AS11_NOR_GPIOH_BASE + $AS11_NOR_OSPEEDR}] 0x0000F000 0x00005000
    _rmw [expr {$AS11_NOR_GPIOH_BASE + $AS11_NOR_PUPDR}]   0x0000F000 0x0000A000
    _rmw [expr {$AS11_NOR_GPIOH_BASE + $AS11_NOR_AFRL}]    0xFF000000 0x55000000

    # PH5 -> push-pull GPIO output for active-low chip select. Set it high
    # before switching the pin to output mode.
    mww [expr {$AS11_NOR_GPIOH_BASE + $AS11_NOR_BSRR}] 0x00000020
    _rmw [expr {$AS11_NOR_GPIOH_BASE + $AS11_NOR_MODER}]   0x00000C00 0x00000400
    _rmw [expr {$AS11_NOR_GPIOH_BASE + $AS11_NOR_OTYPER}]  0x00000020 0x00000000
    _rmw [expr {$AS11_NOR_GPIOH_BASE + $AS11_NOR_OSPEEDR}] 0x00000C00 0x00000C00
    _rmw [expr {$AS11_NOR_GPIOH_BASE + $AS11_NOR_PUPDR}]   0x00000C00 0x00000000
}

proc _config_spi5 {} {
    variable AS11_NOR_SPI5_BASE
    variable AS11_SPI_CR1
    variable AS11_SPI_CR2
    variable AS11_SPI_CFG1
    variable AS11_SPI_CFG2
    variable AS11_SPI_SR
    variable AS11_SPI_IFCR

    # STM32H7 SPI v3: 8-bit frames, four-frame FIFO threshold, fPCLK/4,
    # software NSS, mode 0, full duplex.
    mww [expr {$AS11_NOR_SPI5_BASE + $AS11_SPI_CR1}]  0x00000000
    mww [expr {$AS11_NOR_SPI5_BASE + $AS11_SPI_IFCR}] 0xFFFFFFFF
    mww [expr {$AS11_NOR_SPI5_BASE + $AS11_SPI_CR1}]  0x00001000
    mww [expr {$AS11_NOR_SPI5_BASE + $AS11_SPI_CFG1}] 0x10000067
    mww [expr {$AS11_NOR_SPI5_BASE + $AS11_SPI_CFG2}] 0x04400000
    mww [expr {$AS11_NOR_SPI5_BASE + $AS11_SPI_CR2}]  0x00000000

    set cfg2 [_mrw [expr {$AS11_NOR_SPI5_BASE + $AS11_SPI_CFG2}]]
    if {($cfg2 & 0x00400000) == 0} {
        set cr1 [_mrw [expr {$AS11_NOR_SPI5_BASE + $AS11_SPI_CR1}]]
        set sr [_mrw [expr {$AS11_NOR_SPI5_BASE + $AS11_SPI_SR}]]
        error [format "SPI5 MASTER did not stick: CR1=0x%08X CFG2=0x%08X SR=0x%08X" $cr1 $cfg2 $sr]
    }
}

proc _prepare_hardware {} {
    variable AS11_NOR_DBGMCU_CR
    variable AS11_NOR_MPU_CTRL
    variable AS11_NOR_XPSR

    halt
    # OpenOCD renamed xPSR to xpsr after 0.12.0.
    set AS11_NOR_XPSR [expr {[catch {get_reg {xPSR}}] ? "xpsr" : "xPSR"}]

    # Freeze IWDG1 while the core is halted between SRAM-reader chunks.
    _rmw $AS11_NOR_DBGMCU_CR 0 0x00000010
    # The reader executes from AXI SRAM. Disable any firmware MPU setup that
    # could leave that SRAM region marked non-executable; reset restores state.
    mww $AS11_NOR_MPU_CTRL 0
    _enable_clocks
    _config_gpio
    _reset_spi5
    _config_spi5
    echo "Air11 NOR SPI5 ready: SCK=PH6 MISO=PH7 MOSI=PF9 CS=PH5"
}

proc _read_binary {path} {
    set fh [open $path rb]
    try {
        fconfigure $fh -translation binary
        read $fh
    } finally {
        close $fh
    }
}

proc _load_stub {} {
    variable AS11_NOR_STUB_ADDR
    variable AS11_NOR_STUB_BUFFER
    variable AS11_NOR_STUB_DONE_PC
    variable AS11_NOR_STUB_PATH

    if {![file exists $AS11_NOR_STUB_PATH]} {
        error "SRAM reader stub not found: $AS11_NOR_STUB_PATH; run: make as11-nor-sram-reader"
    }

    set data [_read_binary $AS11_NOR_STUB_PATH]
    set stub_size [string bytelength $data]
    set stub_limit [expr {$AS11_NOR_STUB_BUFFER - $AS11_NOR_STUB_ADDR}]
    if {$stub_size <= 0 || $stub_size > $stub_limit} {
        error [format "invalid SRAM reader size: %d bytes, maximum %d" $stub_size $stub_limit]
    }

    set bkpt [binary format H* "abbe"]
    set bkpt_off [string first $bkpt $data]
    if {$bkpt_off < 0} {
        error "SRAM reader stub has no BKPT #0xAB marker: $AS11_NOR_STUB_PATH"
    }
    if {[string first $bkpt $data [expr {$bkpt_off + 1}]] >= 0} {
        error "SRAM reader stub has multiple BKPT #0xAB markers: $AS11_NOR_STUB_PATH"
    }

    set AS11_NOR_STUB_DONE_PC [expr {$AS11_NOR_STUB_ADDR + $bkpt_off}]
    load_image $AS11_NOR_STUB_PATH $AS11_NOR_STUB_ADDR bin
}

proc _reader_pc {} {
    return [dict get [get_reg -force {pc}] pc]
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

    # Start in Thread mode with an MSP-backed stack. This avoids carrying a
    # Handler-mode IPSR into the blob when the firmware was halted in an ISR.
    set_reg [list $AS11_NOR_XPSR 0x01000000 control 0 faultmask 0 basepri 0 \
        msp $AS11_NOR_STUB_STACK psp $AS11_NOR_STUB_STACK sp $AS11_NOR_STUB_STACK \
        primask 1 r0 $addr r1 $len r2 $AS11_NOR_STUB_BUFFER]
    resume [expr {$AS11_NOR_STUB_ADDR | 1}]
    wait_halt 10000

    set pc [_reader_pc]
    if {$pc != $AS11_NOR_STUB_DONE_PC && $pc != [expr {$AS11_NOR_STUB_DONE_PC + 2}]} {
        error [format "SRAM reader stopped unexpectedly at pc=0x%08X, expected BKPT at 0x%08X" $pc $AS11_NOR_STUB_DONE_PC]
    }
    return $pc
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
            if {[catch {
                set target [target current]
                $target arp_poll
                set state [$target curstate]
                if {$state eq "halted"} {set current [_reader_pc]}
            } detail]} {
                set failure [_with_detail "$context: target check failed" $detail]
                continue
            }
            if {$state ne "halted"} {
                error "$context: target is $state, expected halted"
            }
            if {$current != $pc} {
                error [format "%s: reader PC changed from 0x%08X to 0x%08X" $context $pc $current]
            }
        }

        set tmp [file tempfile]
        try {
            if {[catch {dump_image $tmp $AS11_NOR_STUB_BUFFER $len} detail]} {
                set failure [_with_detail "$context: dump_image failed" $detail]
                continue
            }
            return [_read_binary $tmp]
        } finally {
            file delete $tmp
        }
    }
    error $failure
}

proc _read_chunk {addr len} {
    set chunk [format "NOR chunk at 0x%06X" $addr]
    if {[catch {_run_stub $addr $len} pc]} {
        error [_with_detail "$chunk: SRAM reader failed" $pc]
    }

    set data [_read_sram $chunk $len $pc]
    set size [string bytelength $data]
    if {$size != $len} {
        error [format "%s: got %d bytes, expected %d" $chunk $size $len]
    }
    return $data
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
}

proc dump {outfile} {
    variable AS11_NOR_SIZE

    if {$outfile eq ""} {
        error "output filename must not be empty"
    }

    set t0 [clock milliseconds]
    set failed [catch {
        set operation "NOR hardware setup"
        _prepare_hardware
        set operation "Loading SRAM reader"
        _load_stub
        set operation "Writing NOR dump to $outfile"
        _write_dump $outfile $t0
    } failure]

    # AXI SRAM now contains the reader and NOR data. Never resume the saved
    # firmware context; restart the device from reset on every exit path.
    echo "Resetting target after NOR dump..."
    set reset_failed [catch {reset run} reset_failure]

    if {$failed} {
        if {[string trim $failure] eq ""} {set failure "$operation failed"}
        if {$reset_failed} {
            error [_with_detail "$failure; target reset also failed" $reset_failure]
        }
        error $failure
    }
    if {$reset_failed} {
        error [_with_detail "NOR dump completed, but target reset failed" $reset_failure]
    }

    set elapsed [expr {([clock milliseconds] - $t0) / 1000.0}]
    echo [format "NOR dump complete: %d bytes in %.0fs -> %s" $AS11_NOR_SIZE $elapsed $outfile]
}

}

proc ::as11_nor_dump {outfile} {
    ::as11_nor::dump $outfile
}

if {![info exists ::run_ocd_batch]} {
    echo "Loaded Air11 SPI5 NOR dumper. Run: as11_nor_dump <outfile>"
}
