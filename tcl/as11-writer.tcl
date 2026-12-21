# STM32H753 flash writer. DTCM holds the code, exception vectors, one
# complete 64 KiB input buffer and a private stack.
namespace eval as11_writer {

variable program [file join [file dirname [info script]] .. build as11-flash-sram-writer.bin]
# DTCM layout shared with Makefile.as11, patches/stubs/as11-flash-sram-writer.c
# and the return breakpoint filter in run-ocd.sh.
variable entry   0x20000000
variable vectors 0x20000800
variable buffer  0x20001000
variable stack   0x20020000
variable chunk   0x10000

# Reflected CRC32 over little-endian 32-bit words.
proc _crc32 {words} {
	set crc 0xffffffff
	foreach word $words {
		set crc [expr {$crc ^ $word}]
		for {set bit 0} {$bit < 32} {incr bit} {
			set crc [expr {($crc >> 1) ^ (($crc & 1) ? 0xedb88320 : 0)}]
		}
	}
	return [expr {$crc ^ 0xffffffff}]
}

# Keep the checked code in memory across the erase.
proc read_program {} {
	variable program
	variable entry
	variable vectors
	variable code
	set code {}
	set rebuild "Run 'make -B as11-flash-sram-writer'."
	if {![file isfile $program]} {error "Missing SRAM writer. $rebuild"}
	set size [file size $program]
	set code_size [expr {$size - 4}]
	if {$code_size <= 16 || $code_size > $vectors - $entry || ($size & 3)} {
		error "Invalid SRAM writer size: $size. $rebuild"
	}
	binary scan [read_image_part $program 0 $size] iu* words
	# Two BKPT / branch pairs and the AFW1 signature at offsets 4..15.
	if {[llength $words] * 4 != $size || [lindex $words 1] != 0xe7febe42 ||
	    [lindex $words 2] != 0xe7febe43 || [lindex $words 3] != 0x31574641} {
		error "Incompatible SRAM writer. $rebuild"
	}
	set payload [lrange $words 0 end-1]
	if {[_crc32 $payload] != [lindex $words end]} {
		error "SRAM writer CRC32 mismatch. $rebuild"
	}
	set code $payload
	return
}

proc check_target {{retry_halt 0}} {
	variable xpsr
	if {[bp] ne "" || [wp] ne ""} {
		error "Remove all breakpoints and watchpoints before flashing. Use 'bp' and 'wp' to list them."
	}
	set xpsr [::as11_sram::xpsr_name]
	set retries 3
	for {set retry 1} {1} {incr retry} {
		set ipsr [expr {[dict get [get_reg -force [list $xpsr]] $xpsr] & 0x1ff}]
		if {$ipsr == 0} {break}
		# Only retry PendSV, SysTick and external interrupts.
		if {!$retry_halt || $ipsr < 14 || $retry > $retries} {
			error "CPU stopped in an exception (IPSR=$ipsr). Retry in Thread mode."
		}
		echo "CPU stopped in an interrupt (IPSR=$ipsr). Retrying halt ($retry/$retries)..."
		resume
		sleep 1
		halt
		as11_freeze_iwdg_and_check_halt
	}
	if {!([mrw 0xe000ef94] & 1)} {error "DTCM is disabled"}
	if {([mrw 0x58004810] & 0xfff) != 0xfff || [mrw 0x5800480c] != 0} {
		error "Cannot refresh IWDG1 safely with a watchdog window or pending update"
	}
}

proc _write_checked {addr words} {
	write_memory $addr 32 $words
	set actual [read_memory $addr 32 [llength $words]]
	if {[llength $actual] != [llength $words]} {error "Short SRAM read"}
	foreach a $actual b $words {
		if {$a != $b} {error [format "SRAM mismatch at 0x%08X" $addr]}
		incr addr 4
	}
}

proc load {} {
	variable entry
	variable vectors
	variable code
	if {![info exists code] || ![llength $code]} {error "SRAM writer has not been prepared"}
	_write_checked $entry $code
	# PRIMASK leaves NMI and HardFault enabled. Both must stop in RAM.
	_write_checked $vectors [lrepeat 256 [expr {$entry + 9}]]
	mww 0xe000ed08 $vectors
	if {[mrw 0xe000ed08] != $vectors} {error "Cannot set SRAM vectors"}
	::as11_sram::disable_mpu
}

proc _write_chunk {image offset} {
	variable xpsr
	variable entry
	variable buffer
	variable chunk
	variable stack
	set address [expr {0x08000000 + $offset}]
	set part [image_part $image $offset $chunk]
	try {
		load_image $part $buffer bin
	} finally {
		file delete -force $part
	}
	as11_check_halt
	iwdg_feed
	set pc [::as11_sram::run $xpsr $entry $stack [expr {$entry + 4}] r0 $address r1 $chunk r2 $buffer]
	set result [get_reg -force {r0 r1}]
	set next [dict get $result r0]
	set status [dict get $result r1]
	if {$status != 0 || $next != $address + $chunk} {
		error [format "SRAM writer stopped at 0x%08X with status 0x%08X (PC=0x%08X)" $next $status $pc]
	}
	as11_check_halt
}

# Bank 0 has already been erased as part of removing FGBL protection.
proc program_image {image banks} {
	variable chunk
	foreach bank $banks {
		lassign $bank index offset length
		as11_check_halt
		if {$index == 1} {
			echo [format "Erasing bank %d at 0x%08X..." $index [expr {0x08000000 + $offset}]]
			set erase_start [clock milliseconds]
			if {[catch {flash erase_sector 1 0 last} detail options]} {
				return -code error -errorcode [dict get $options -errorcode] "Bank 1 erase failed: $detail"
			}
			as11_check_halt
			echo [format "Erased bank 1 in %.1f s." \
				[expr {([clock milliseconds] - $erase_start) / 1000.0}]]
		}
		set start [clock milliseconds]
		set end [expr {$offset + $length}]
		for {set pos $offset} {$pos < $end} {incr pos $chunk} {
			if {[catch {_write_chunk $image $pos} detail options]} {
				return -code error -errorcode [dict get $options -errorcode] \
					[format "Bank %d write failed at 0x%08X: %s" $index [expr {0x08000000 + $pos}] $detail]
			}
			set done [expr {$pos + $chunk}]
			as11_flash_progress $index [expr {$done - $offset}] $length written $start
		}
	}
}

}
