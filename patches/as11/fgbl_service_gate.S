/*
 * Early FGBL service selector.
 *
 * FGBL 1.1 calls this at its boot selector. FGBL 2.1 calls it while reading
 * BKP0R and BKP3R, allowing service entry before the boot-attempt limit.
 * Active-low PF13 or a CAN burst on PA11 selects service mode.
 */

.syntax unified
.cpu cortex-m7
.thumb

.extern fgbl_copy_sram_updater_and_jump
.extern fgbl_jump_to_application
.extern fgbl_stock_request_magic
.extern fgbl_service_cookie
.extern fgbl_service_active
#ifdef FGBL_VER_2_1_0
.extern fgbl_read_backup_register
#endif

.equ RCC_AHB4ENR, 0x580244E0
.equ RCC_GPIOAEN, 0x01
.equ RCC_GPIOFEN, 0x20
.equ GPIOA_BASE, 0x58020000
.equ GPIOF_BASE, 0x58021400
.equ GPIO_MODER, 0x00
.equ GPIO_PUPDR, 0x0C
.equ GPIO_IDR, 0x10
.equ PF13_MODE_MASK, 0x0C000000
.equ PF13_PULL_UP, 0x04000000
.equ PF13_PIN, 0x00002000
.equ PA11_MODE_MASK, 0x00C00000
.equ PA11_PIN, 0x00000800
.equ CAN_FALLING_EDGE_COUNT, 8
.equ SERVICE_COOKIE, 0x43565253

.section .text.0.main, "ax", %progbits
.align 2
.global start
.type start, %function
.thumb_func
start:
    push    {r0-r3, r5-r7, lr}
#ifdef FGBL_VER_2_1_0
    /* At BKP0R, detect service before the boot-attempt limit is checked. */
    bl      fgbl_read_backup_register
    str     r0, [sp]
    ldr     r5, [sp, #4]
    cmp     r5, #3
    beq     .Lcheck_service_cookie
    cmp     r5, #0
    bne     .Lstock_selector
#endif

    ldr     r0, =fgbl_service_cookie
    movs    r1, #0
    str     r1, [r0]
    ldr     r0, =fgbl_service_active
    str     r1, [r0]

#ifdef FGBL_VER_2_1_0
    b       .Lsample_service_request
.Lcheck_service_cookie:
    ldr     r0, =fgbl_service_cookie
    ldr     r0, [r0]
    ldr     r1, =SERVICE_COOKIE
    cmp     r0, r1
    beq     .Lservice
    b       .Lstock_selector
.Lsample_service_request:
#endif

    ldr     r5, =RCC_AHB4ENR
    ldr     r6, [r5]
    orr     r0, r6, #RCC_GPIOFEN
    str     r0, [r5]
    dsb

    ldr     r5, =GPIOF_BASE
    ldr     r7, [r5, #GPIO_MODER]
    ldr     r3, [r5, #GPIO_PUPDR]
    ldr     r2, =PF13_MODE_MASK
    bic     r0, r7, r2
    str     r0, [r5, #GPIO_MODER]
    bic     r0, r3, r2
    ldr     r1, =PF13_PULL_UP
    orr     r0, r0, r1
    str     r0, [r5, #GPIO_PUPDR]
    dsb
    movs    r1, #0xFF
.Lsettle_pull:
    subs    r1, r1, #1
    bne     .Lsettle_pull
    ldr     r0, [r5, #GPIO_IDR]
    ldr     r1, [r5, #GPIO_IDR]
    orr     r0, r0, r1
    ldr     r2, =PF13_PIN
    tst     r0, r2

    str     r3, [r5, #GPIO_PUPDR]
    str     r7, [r5, #GPIO_MODER]
    dsb
    ldr     r5, =RCC_AHB4ENR
    str     r6, [r5]
    dsb
    beq     .Lservice

    /* Detect a sustained CAN burst without initializing FDCAN. */
    ldr     r5, =RCC_AHB4ENR
    ldr     r6, [r5]
    orr     r0, r6, #RCC_GPIOAEN
    str     r0, [r5]
    dsb

    ldr     r5, =GPIOA_BASE
    ldr     r7, [r5, #GPIO_MODER]
    ldr     r3, [r5, #GPIO_PUPDR]
    ldr     r2, =PA11_MODE_MASK
    bic     r0, r7, r2
    str     r0, [r5, #GPIO_MODER]
    bic     r0, r3, r2
    str     r0, [r5, #GPIO_PUPDR]
    dsb

    push    {r3, r7}
    ldr     r7, =PA11_PIN
    ldr     r0, [r5, #GPIO_IDR]
    ands    r0, r0, r7
    movw    r2, #0xFFFF
    movs    r1, #0
.Lsample_can:
    ldr     r3, [r5, #GPIO_IDR]
    ands    r3, r3, r7
    cmp     r3, r0
    beq     .Lnext_can_sample
    mov     r0, r3
    cmp     r3, #0
    bne     .Lnext_can_sample
    adds    r1, r1, #1
    cmp     r1, #CAN_FALLING_EDGE_COUNT
    bhs     .Lcan_active
.Lnext_can_sample:
    subs    r2, r2, #1
    bne     .Lsample_can

.Lcan_active:
    pop     {r3, r7}
    str     r3, [r5, #GPIO_PUPDR]
    str     r7, [r5, #GPIO_MODER]
    dsb
    ldr     r5, =RCC_AHB4ENR
    str     r6, [r5]
    dsb
    cmp     r1, #CAN_FALLING_EDGE_COUNT
    blo     .Lstock_selector

.Lservice:
    ldr     r0, =fgbl_service_cookie
    ldr     r1, =SERVICE_COOKIE
    str     r1, [r0]
    dsb
#ifdef FGBL_VER_2_1_0
    movs    r0, #0
    str     r0, [sp]
    pop     {r0-r3, r5-r7, pc}
#else
    pop     {r0-r3, r5-r7, lr}
    mov     r0, sp
    b.w     fgbl_copy_sram_updater_and_jump
#endif

.Lstock_selector:
#ifdef FGBL_VER_2_1_0
    pop     {r0-r3, r5-r7, pc}
#else
    /* PF13 released: preserve the stock APP-vs-updater decision. */
    pop     {r0-r3, r5-r7, lr}
    ldr     r0, =fgbl_stock_request_magic
    ldr     r0, [r0]
    cmp     r4, r0
    bne     .Lstock_updater
    b.w     fgbl_jump_to_application

.Lstock_updater:
    mov     r0, sp
    b.w     fgbl_copy_sram_updater_and_jump
#endif

.size start, . - start
