// STM32H753, one 64 KiB chunk in DTCM. The host supplies the whole
// buffer before starting the core. No flash fetches or SWD handshakes.
// DTCM layout and return BKPT: Makefile.as11, tcl/as11-writer.tcl and run-ocd.sh.
#include <stdint.h>

#define REG32(addr) (*(volatile uint32_t *)(addr))
#define IWDG_KR     REG32(0x58004800u)
#define FLASH_OPTSR REG32(0x5200201cu)
#define SCB_CCR     REG32(0xe000ed14u)
#define CCR_DC      (1u << 16)
#define CHUNK       0x10000u

#define CR_LOCK     1u
#define CR_PG       2u
#define CR_PSIZE    0x30u
#define SR_BUSY     0x0fu  // BSY, WBNE, QW, CRC_BUSY
#define SR_ERRORS   0x17ee0000u

// r0 = destination, r1 = size, r2 = buffer. Return the next flash
// address in r0 and zero or an error in r1. Exceptions have a separate
// stop address, even if the transfer failed on its very last word.
__attribute__((naked)) void _start(void)
{
    __asm volatile (
        "bl write_chunk\n"
        "bkpt #0x42\n"
        "b .\n"
        "bkpt #0x43\n"
        "b .\n"
        ".ascii \"AFW1\"\n"
    );
}

__attribute__((used)) static uint64_t write_chunk(uint32_t addr, uint32_t size,
                                                  const uint32_t *data)
{
    // The host erases the banks. This writer only programs unprotected flash.
    if (addr < 0x08000000u || addr > 0x08200000u - CHUNK || (addr & (CHUNK - 1)) ||
        size != CHUNK || (uintptr_t)data != 0x20001000u ||
        (FLASH_OPTSR & 0xc020ff01u) != 0xaa00u)
        return (1ull << 32) | addr;

    uint32_t bank = addr < 0x08100000u ? 0x52002000u : 0x52002100u;
    volatile uint32_t *key = &REG32(bank + 0x04u);
    volatile uint32_t *cr = &REG32(bank + 0x0cu);
    volatile uint32_t *sr = &REG32(bank + 0x10u);
    if ((*cr & 0xcfu) != CR_LOCK || (*sr & (SR_BUSY | SR_ERRORS)))
        return (2ull << 32) | addr;

    // DTCM is uncached. Keep writes to the flash array off the D-cache
    // even when we took over from an application with caching enabled.
    __asm volatile ("dsb" ::: "memory");
    SCB_CCR &= ~CCR_DC;
    __asm volatile ("dsb\nisb" ::: "memory");
    uint32_t primask;
    __asm volatile ("mrs %0, primask" : "=r"(primask));
    if (!primask || (SCB_CCR & CCR_DC))
        return (5ull << 32) | addr;

    *key = 0x45670123u;
    *key = 0xcdef89abu;
    if (*cr & CR_LOCK)
        return (3ull << 32) | addr;

    uint32_t error = 0;
    uint32_t end = addr + CHUNK;
    while (addr < end) {
        IWDG_KR = 0xaaaau;
        *cr = CR_PSIZE | CR_PG;
        __asm volatile ("dsb" ::: "memory");
        volatile uint32_t *dst = (volatile uint32_t *)addr;
        for (unsigned i = 0; i < 8; i++)
            dst[i] = *data++;
        __asm volatile ("dsb" ::: "memory");

        // Keep feeding the watchdog on a slow controller. On timeout
        // stop without writing any more flash registers while busy.
        unsigned polls = 1000000u;
        uint32_t status;
        while ((status = *sr) & SR_BUSY) {
            if (!--polls)
                return ((uint64_t)status << 32) | addr;
            if (!(polls & 0xfffu))
                IWDG_KR = 0xaaaau;
        }
        if (status & SR_ERRORS) {
            error = status;
            break;
        }
        addr += 32;
    }
    *cr = CR_LOCK;
    if (!(*cr & CR_LOCK) && !error)
        error = 4;
    __asm volatile ("dsb" ::: "memory");
    return ((uint64_t)error << 32) | addr;
}
