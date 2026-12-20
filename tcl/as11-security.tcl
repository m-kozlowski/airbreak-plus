# Air11 flash protection. RM0433 sections 4.3.10 and 4.4.3.
# RM0433 register names number the banks 1 and 2, corresponding to OpenOCD banks 0 and 1.
namespace eval as11_security {

proc enabled {{optsr ""}} {
	if {$optsr eq ""} {set optsr [mrw 0x5200201c]}
	return [expr {($optsr & 0x00200000) != 0}]
}

# SCAR and PRAR bounds are inclusive 256-byte pages.
proc _area_active {bounds} {
	return [expr {($bounds & 0xfff) <= (($bounds >> 16) & 0xfff)}]
}

proc _check_flash_layout {optsr scar1 scar2} {
	if {($optsr & 0x80000000) || ($scar1 & 0x0fff0fff) != 0x01ff0000 ||
	    [_area_active $scar2]} {
		error [format "Unsupported secure flash layout: OPTSR_CUR=0x%08X SCAR_CUR1=0x%08X SCAR_CUR2=0x%08X" $optsr $scar1 $scar2]
	}
}

proc readable_flash_base {} {
	set optsr [mrw 0x5200201C]
	if {![enabled $optsr]} {return 0x08000000}
	_check_flash_layout $optsr [mrw 0x52002030] [mrw 0x52002130]
	echo "WARNING: FGBL is protected. Firmware range limited to CONF+APPL (0x08020000..0x081FFFFF)."
	return 0x08020000
}

# Each PRG register follows its CUR register.
variable option_registers {
	OPTSR 0x5200201c  BOOT  0x52002040
	PRAR1 0x52002028  SCAR1 0x52002030  WPSN1 0x52002038
	PRAR2 0x52002128  SCAR2 0x52002130  WPSN2 0x52002138
}

# Unrelated pending option changes silently turn the protection-removing
# erase into an ordinary erase. Check both the current and staged values.
proc _check_option_bytes {{expected {}} {staged {}}} {
	variable option_registers
	set result {}
	foreach {name addr} $option_registers {
		set current [mrw $addr]
		set pending [mrw [expr {$addr + 4}]]
		if {[dict exists $expected $name] && $current != [dict get $expected $name]} {
			error [format "Unexpected %s: 0x%08X, expected 0x%08X" $name $current [dict get $expected $name]]
		}
		set want $current
		if {[dict exists $staged $name]} {set want [dict get $staged $name]}
		if {$pending != $want} {
			error [format "Unexpected pending %s: 0x%08X, expected 0x%08X" $name $pending $want]
		}
		dict set result $name $current
	}
	return $result
}

proc _read_register_hex {addr} {
	if {[catch {format 0x%08X [mrw $addr]} value]} {return "unavailable"}
	return $value
}

proc diagnostics {} {
	variable option_registers
	set report "Flash registers:"
	foreach {name addr} {
		CR1 0x5200200c SR1 0x52002010 CR2 0x5200210c SR2 0x52002110 OPTCR 0x52002018
	} {
		append report " $name=[_read_register_hex $addr]"
	}
	foreach {name addr} $option_registers {
		append report "\n  $name CUR=[_read_register_hex $addr] PRG=[_read_register_hex [expr {$addr + 4}]]"
	}
	return $report
}

proc _check_flash_status {{initial 0}} {
	set rdserr1 0
	foreach {bank addr} {1 0x52002010 2 0x52002110} {
		set status [mrw $addr]
		if {$initial && $bank == 1 && ($status & 0x17ee000f) == 0x01000000} {
			set rdserr1 1
		} elseif {$status & 0x17ee000f} {
			set detail [format "FLASH_SR%d=0x%08X" $bank $status]
			if {$status & 0x01000000} {append detail " (RDSERR$bank)"}
			error "Flash busy or in error: $detail"
		}
	}
	return $rdserr1
}

proc check_unlock_conditions {{initial 0}} {
	if {([mrw 0x5c001000] & 0xfff) != 0x450 || [mrh 0x1ff1e880] != 2048} {
		error "expected an Air11 with 2 MiB of flash"
	}
	set state [_check_option_bytes]
	set optsr [dict get $state OPTSR]
	set scar1 [dict get $state SCAR1]
	if {($optsr & 0xff00) != 0xaa00 || ![enabled $optsr]} {
		error "expected RDP level 0 and SECURITY enabled"
	}
	_check_flash_layout $optsr $scar1 [dict get $state SCAR2]
	if {!($scar1 & 0x80000000) || ([dict get $state BOOT] & 0xffff) != 0x0800} {
		error "unexpected DMES1 or boot address"
	}
	foreach bank {1 2} {
		if {[_area_active [dict get $state PRAR$bank]] || ([dict get $state WPSN$bank] & 0xff) != 0xff} {
			error "PCROP or write protection active on bank [expr {$bank - 1}]"
		}
	}
	if {($optsr & 0x40000001) || [mrw 0x52002018] != 1 ||
	    ([mrw 0x5200200c] & 0xcf) != 1 || ([mrw 0x5200210c] & 0xcf) != 1} {
		error "flash or option registers busy, unlocked or in error"
	}
	return [dict create options $state rdserr1 [_check_flash_status $initial]]
}

# A read of the protected bootloader can leave RDSERR1 latched (RM0433 4.7.9).
proc clear_latched_rdserr1 {} {
	as11_check_halt
	if {![_check_flash_status 1]} {return}
	echo "Clearing RDSERR1 from the protected flash read..."
	mww 0x52002014 0x01000000
	_check_flash_status
}

proc _wait_for_bank0_erase {} {
	set deadline [expr {[clock milliseconds] + 30000}]
	while {1} {
		set status [mrw 0x52002010]
		if {!($status & 0xf) && !([mrw 0x5200201c] & 1)} {return $status}
		if {[clock milliseconds] >= $deadline} {error "bank 0 erase timed out"}
		sleep 50
	}
}

# CRCEND1 reports completion of a CRC calculation independently of the erase.
variable CRCEND1 0x08000000

# EOP|WRPERR with SCAR1 still active can leave CONF and part of APPL erased.
# A staged BOOT change can cause this. Preflight rejects that case.
# Discard any pending BOOT change before the single retry.
proc _prepare_bank0_erase_retry {state empty} {
	variable CRCEND1
	set boot [dict get $state BOOT]
	set pending [mrw 0x52002044]
	echo [format "EOP|WRPERR: SCAR_CUR1=0x%08X SCAR_PRG1=0x%08X BOOT_CUR=0x%08X BOOT_PRG=0x%08X" \
		[mrw 0x52002030] [mrw 0x52002034] [mrw 0x52002040] $pending]
	# All current values must still match preflight, including SECURITY
	# and the original FGBL area. No other pending changes are safe here.
	_check_option_bytes $state [dict create SCAR1 $empty BOOT $pending]
	if {[mrw 0x52002018] != 0 || [mrw 0x5200200c] != 0x38 || [mrw 0x52002110] & 0x17ee000f} {
		error "unexpected flash state after failed bank 0 erase"
	}
	if {$pending != $boot} {mww 0x52002044 $boot}
	mww 0x52002014 0x30000 ;# Clear EOP and WRPERR.
	mww 0x5200200c 0x30    ;# Clear BER.
	if {([mrw 0x52002010] & ~$CRCEND1) != 0 || [mrw 0x5200200c] != 0x30} {
		error "could not clear bank 0 error state"
	}
}

proc _erase_bank0_and_clear_scar {state} {
	variable CRCEND1
	set empty 0x80000fff
	mww 0x52002034 $empty
	mww 0x5200203c 0xff
	mww 0x52002014 0x10000
	for {set attempt 1} {$attempt <= 2} {incr attempt} {
		as11_check_halt
		_check_option_bytes $state [dict create SCAR1 $empty]
		_check_flash_status
		echo "Erasing bank 0 at 0x08000000 and removing FGBL protection (attempt $attempt)..."
		mww 0x5200200c 0xb8 ;# PSIZE, BER, START
		set status [_wait_for_bank0_erase]
		as11_check_halt
		if {($status & 0x17ef0000) == 0x10000} {break}
		if {$attempt != 1 || ($status & ~$CRCEND1) != 0x30000} {
			error [format "Bank 0 erase failed: FLASH_SR1=0x%08X" $status]
		}
		_prepare_bank0_erase_retry $state $empty
	}
	mww 0x5200200c 0x30
	mww 0x52002014 0x10000
	dict set state SCAR1 $empty
	return [_check_option_bytes $state]
}

# Keep OPTCR and CR1 unlocked through the SCAR1 erase and SECURITY update.
# After a failure the registers may remain unlocked. Writing to a controller
# in an unknown state could make recovery harder.
proc erase_bank0_and_clear_security {state} {
	opt_unlock
	flash_unlock
	if {[mrw 0x52002018] != 0 || ([mrw 0x5200200c] & 1)} {error "flash registers still locked"}

	set state [_erase_bank0_and_clear_scar $state]
	# SECURITY can be cleared only after all SCAR and PCROP areas are empty.
	try {
		set desired [expr {[dict get $state OPTSR] & ~0x00200000}]
		mww 0x52002020 $desired
		_check_option_bytes $state [dict create OPTSR $desired]
		mww 0x52002018 2
		opt_wait
		dict set state OPTSR $desired
		_check_option_bytes $state
	} on error {detail options} {
		return -code error -errorcode [dict get $options -errorcode] "Bank 0 erased. Failed to clear SECURITY: $detail"
	}

	try {
		mww 0x52002018 1
		mww 0x5200200c 0x31
		if {!([mrw 0x52002018] & 1)} {error "OPTCR is still unlocked"}
		if {!([mrw 0x5200200c] & 1)} {error "CR1 is still unlocked"}
	} on error {detail options} {
		return -code error -errorcode [dict get $options -errorcode] "SECURITY cleared. Could not confirm flash register locks: $detail"
	}
}

}
