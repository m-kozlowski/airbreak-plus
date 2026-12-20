# Image file operations shared by the AirSense OpenOCD configurations.

proc read_image_part {source offset length} {
	set input [::open $source rb]
	try {
		fconfigure $input -translation binary
		::seek $input $offset
		::read $input $length
	} finally {
		::close $input
	}
}

# Copy part of an image file to a temporary file, for commands that take a
# whole file. The caller deletes the copy.
proc image_part {source offset length} {
	set data [read_image_part $source $offset $length]
	# Verification can split a temporary image into bank-sized parts.
	# OpenOCD verifies only the bytes actually present in each file.
	set part [file tempfile]
	if {[catch {
		set output [::open $part wb]
		try {
			fconfigure $output -translation binary
			::puts -nonewline $output $data
			::flush $output
		} finally {
			::close $output
		}
		if {[file size $part] != $length} {error "short image copy from $source"}
	} detail]} {
		file delete -force $part
		error $detail
	}
	return $part
}

# The flash banks the first length bytes of an image cover from the start of
# the first bank, as {bank offset length} for each.
proc image_banks {source length} {
	set banks {}
	set offset 0
	set count [llength [flash list]]
	for {set index 0} {$index < $count && $offset < $length} {incr index} {
		flash probe $index
		set bank [lindex [flash list] $index]
		if {$index == 0} {
			set start [dict get $bank base]
		} elseif {[dict get $bank base] != $start + $offset} {
			break
		}
		set part [expr {$length - $offset}]
		if {$part > [dict get $bank size]} {
			set part [dict get $bank size]
		}
		lappend banks [list $index $offset $part]
		incr offset $part
	}
	if {$offset < $length} {
		error "$source is larger than the flash memory"
	}
	return $banks
}

proc verify_bank_part {source bank offset length} {
	if {$offset == 0 && $length == [file size $source]} {
		flash verify_bank $bank $source 0
		return
	}
	set part [image_part $source $offset $length]
	set failed [catch {flash verify_bank $bank $part 0} result]
	file delete -force $part
	if {$failed} {
		error $result
	}
}

# Evaluate resume_if in the caller after the operation, including on error.
# A target that was already halted stays halted.
proc with_halted_target {resume_if body} {
	set target [target current]
	set state [$target curstate]
	try {
		if {$state ne "halted"} {halt}
		uplevel 1 $body
	} finally {
		if {$state eq "running" && [uplevel 1 [list expr $resume_if]] && [$target curstate] eq "halted"} {
			resume
		}
	}
}

# Compare flash memory from the start of the first flash bank with an image
# file, or with its first length bytes. The image may span banks.
proc verify {path {length ""}} {
	verify_from_bank_start $path $length
}

proc verify_from_bank_start {path length} {
	set source [find $path]
	set size [file size $source]
	if {$size == 0} {
		error "$source is empty"
	}
	if {$length eq ""} {
		set length $size
	} elseif {$length > $size} {
		error "$source is shorter than $length bytes"
	}
	set length [expr {$length}]
	set banks [image_banks $source $length]
	with_halted_target 1 {
		echo "Comparing $length bytes of flash memory with $path..."
		foreach bank $banks {
			verify_bank_part $source {*}$bank
		}
	}
	echo "Flash memory matches."
}
