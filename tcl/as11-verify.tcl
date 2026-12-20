namespace eval as11_verify {

proc _check_target {{address ""}} {
	as11_check_halt 0
	if {$address ne "" && $address < 0x08020000 && $address < [::as11_security::readable_flash_base]} {
		error "Cannot verify FGBL while it is protected"
	}
}

# Retry a failed SWD transfer only while the CPU remains halted.
proc _read_flash {address length} {
	for {set attempt 1} {$attempt <= 2} {incr attempt} {
		_check_target $address
		if {![catch {as11_read_target_bytes $address $length} detail options]} {
			return $detail
		}
		if {[dict get $options -errorcode] ne "AS11 TRANSPORT"} {error $detail}

		set failure [format "Flash read failed at 0x%08X (%d bytes)" $address $length]
		if {$detail ne ""} {append failure ": $detail"}
		if {$attempt == 2} {return -code error -errorcode {AS11 TRANSPORT} $failure}
		echo "$failure. Checking the target before retrying..."
		sleep 500
	}
}

proc compare_bank {image index offset length} {
	set base [expr {0x08000000 + $offset}]
	echo [format "Verifying bank %d at 0x%08X..." $index $base]
	set started [clock milliseconds]
	for {set pos 0} {$pos < $length} {incr pos $size} {
		set size [expr {$length - $pos}]
		if {$size > 0x20000} {set size 0x20000}
		set address [expr {$base + $pos}]
		set expected [read_image_part $image [expr {$offset + $pos}] $size]
		if {[string bytelength $expected] != $size} {error "Short read from image $image"}
		set actual [_read_flash $address $size]
		if {$actual ne $expected} {
			binary scan $expected cu* wanted
			binary scan $actual cu* got
			foreach a $wanted b $got {
				if {$a != $b} {break}
				incr address
			}
			return -code error -errorcode {AS11 MISMATCH} \
				[format "Flash mismatch at 0x%08X (expected 0x%02X, read 0x%02X)" $address $a $b]
		}
		set done [expr {$pos + $size}]
		if {$done == $length} {_check_target}
		as11_flash_progress $index $done $length verified $started
	}
}

proc compare_image {path bank} {
	if {$bank ne "" && $bank ne "0" && $bank ne "1"} {
		error "usage: verify_halted path \[0|1\]"
	}
	set image [image_part [as11_find_full_image $path] 0 0x200000]
	try {
		_check_target
		set banks [as11_full_image_banks $image]
		if {$bank ne ""} {set banks [list [lindex $banks $bank]]}
		foreach part $banks {
			compare_bank $image {*}$part
		}
	} on error {detail options} {
		set code [dict get $options -errorcode]
		if {$code eq "AS11 TRANSPORT"} {
			catch {poll off}
			set retry [list verify_halted $path]
			if {$bank ne ""} {lappend retry $bank}
			append detail "\nKeep power connected. Do not reset. Once SWD is stable, run '$retry' with the original image."
		} elseif {$code eq "AS11 MISMATCH"} {
			append detail "\nDo not reset. Check that the image is the one used for programming."
		}
		return -level 0 -code error -errorcode $code $detail
	} finally {
		file delete -force $image
	}
}

}
