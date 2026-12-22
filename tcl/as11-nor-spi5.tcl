# Shared AirSense/AirCurve 11 external SPI NOR hardware setup.

namespace eval as11_nor_spi5 {

variable GPIOF_BASE   0x58021400
variable GPIOH_BASE   0x58021C00
variable RCC_AHB4ENR  0x580244E0
variable RCC_APB2ENR  0x580244F0
variable RCC_APB2RSTR 0x58024498
variable SPI5_BASE    0x40015000

variable GPIO_MODER   0x00
variable GPIO_OTYPER  0x04
variable GPIO_OSPEEDR 0x08
variable GPIO_PUPDR   0x0C
variable GPIO_BSRR    0x18
variable GPIO_AFRL    0x20
variable GPIO_AFRH    0x24

variable SPI_CR1  0x00
variable SPI_CR2  0x04
variable SPI_CFG1 0x08
variable SPI_CFG2 0x0C
variable SPI_SR   0x14
variable SPI_IFCR 0x18

proc register {offset} {
    variable SPI5_BASE
    return [expr {$SPI5_BASE + $offset}]
}

proc cs_high {} {
    variable GPIOH_BASE
    variable GPIO_BSRR
    mww [expr {$GPIOH_BASE + $GPIO_BSRR}] 0x00000020
}

proc cs_low {} {
    variable GPIOH_BASE
    variable GPIO_BSRR
    mww [expr {$GPIOH_BASE + $GPIO_BSRR}] 0x00200000
}

proc _require_halted {} {
    set target [target current]
    if {[$target curstate] ne "halted"} {error "target is not halted"}
}

proc _enable_clocks {} {
    variable RCC_AHB4ENR
    variable RCC_APB2ENR

    # GPIOFEN bit 5, GPIOHEN bit 7, SPI5EN bit 20.
    ::mmw $RCC_AHB4ENR 0x000000A0 0
    ::mmw $RCC_APB2ENR 0x00100000 0

    # Read back to let the clock enables settle before peripheral accesses.
    ::mrw $RCC_AHB4ENR
    ::mrw $RCC_APB2ENR
}

proc _reset_spi5 {} {
    variable RCC_APB2RSTR

    set reset_bit 0x00100000
    set value [::mrw $RCC_APB2RSTR]
    mww $RCC_APB2RSTR [expr {$value | $reset_bit}]
    mww $RCC_APB2RSTR [expr {$value & ~$reset_bit}]
}

proc _config_gpio {} {
    variable GPIOF_BASE
    variable GPIOH_BASE
    variable GPIO_MODER
    variable GPIO_OTYPER
    variable GPIO_OSPEEDR
    variable GPIO_PUPDR
    variable GPIO_AFRL
    variable GPIO_AFRH

    # PF9 -> SPI5 MOSI, AF5.
    ::mmw [expr {$GPIOF_BASE + $GPIO_MODER}]   0x00080000 0x000C0000
    ::mmw [expr {$GPIOF_BASE + $GPIO_OTYPER}]  0x00000000 0x00000200
    ::mmw [expr {$GPIOF_BASE + $GPIO_OSPEEDR}] 0x00040000 0x000C0000
    ::mmw [expr {$GPIOF_BASE + $GPIO_PUPDR}]   0x00080000 0x000C0000
    ::mmw [expr {$GPIOF_BASE + $GPIO_AFRH}]    0x00000050 0x000000F0

    # PH6/PH7 -> SPI5 SCK/MISO, AF5.
    ::mmw [expr {$GPIOH_BASE + $GPIO_MODER}]   0x0000A000 0x0000F000
    ::mmw [expr {$GPIOH_BASE + $GPIO_OTYPER}]  0x00000000 0x000000C0
    ::mmw [expr {$GPIOH_BASE + $GPIO_OSPEEDR}] 0x00005000 0x0000F000
    ::mmw [expr {$GPIOH_BASE + $GPIO_PUPDR}]   0x0000A000 0x0000F000
    ::mmw [expr {$GPIOH_BASE + $GPIO_AFRL}]    0x55000000 0xFF000000

    # PH5 -> push-pull GPIO output for active-low chip select. Set it high
    # before switching the pin to output mode.
    cs_high
    ::mmw [expr {$GPIOH_BASE + $GPIO_MODER}]   0x00000400 0x00000C00
    ::mmw [expr {$GPIOH_BASE + $GPIO_OTYPER}]  0x00000000 0x00000020
    ::mmw [expr {$GPIOH_BASE + $GPIO_OSPEEDR}] 0x00000C00 0x00000C00
    ::mmw [expr {$GPIOH_BASE + $GPIO_PUPDR}]   0x00000000 0x00000C00
}

proc _config_spi5 {} {
    variable SPI_CR1
    variable SPI_CR2
    variable SPI_CFG1
    variable SPI_CFG2
    variable SPI_SR
    variable SPI_IFCR

    # STM32H7 SPI v3: 8-bit frames, four-frame FIFO threshold, fPCLK/4,
    # software NSS, mode 0, full duplex.
    mww [register $SPI_CR1]  0x00000000
    mww [register $SPI_IFCR] 0xFFFFFFFF
    mww [register $SPI_CR1]  0x00001000
    mww [register $SPI_CFG1] 0x10000067
    mww [register $SPI_CFG2] 0x04400000
    mww [register $SPI_CR2]  0x00000000

    set cfg2 [::mrw [register $SPI_CFG2]]
    if {($cfg2 & 0x00400000) == 0} {
        set cr1 [::mrw [register $SPI_CR1]]
        set sr [::mrw [register $SPI_SR]]
        error [format "SPI5 MASTER did not stick: CR1=0x%08X CFG2=0x%08X SR=0x%08X" $cr1 $cfg2 $sr]
    }
}

proc setup {} {
    _require_halted
    _enable_clocks
    _config_gpio
    _reset_spi5
    _config_spi5
}

}
