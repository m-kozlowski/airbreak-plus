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

}
