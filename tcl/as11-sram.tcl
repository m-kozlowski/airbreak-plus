# Run a Thumb stub with a private stack and interrupts masked.
namespace eval as11_sram {

proc xpsr_name {} {
	# OpenOCD renamed xPSR after 0.12.0.
	if {![catch {get_reg {xPSR}}]} {return xPSR}
	get_reg {xpsr}
	return xpsr
}

proc disable_mpu {} {
	mww 0xe000ed94 0
	if {[mrw 0xe000ed94] != 0} {error "Cannot disable the MPU"}
}

proc run {xpsr entry stack breakpoint args} {
	set_reg [list $xpsr 0x01000000 control 0 faultmask 0 basepri 0 \
		msp $stack psp $stack sp $stack primask 1 {*}$args]
	resume [expr {$entry | 1}]
	wait_halt 10000
	set pc [dict get [get_reg -force {pc}] pc]
	# OpenOCD reports either the Thumb BKPT or the following instruction.
	if {$pc != $breakpoint && $pc != $breakpoint + 2} {
		error [format "SRAM stub stopped unexpectedly at PC=0x%08X, expected BKPT at 0x%08X" $pc $breakpoint]
	}
	return $pc
}

}
