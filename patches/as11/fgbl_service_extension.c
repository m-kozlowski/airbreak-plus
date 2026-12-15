/*
 * CAN service adapter for the native SRAM updater. The gate selects the
 * service once. Otherwise the native updater receives its original context.
 */

#include "fgbl/commands.h"
#include "fgbl/crc.h"
#include "fgbl/fdcan.h"
#include "fgbl/memory.h"
#include "lz4.h"

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef void (*nor_chip_select_fn)(int selected);

/* Objects bound by fgbl_stubs_<version>.S. Both native writer wrappers
 * point to the running indicator in their fourth word. */
struct writer_wrapper {
    void *methods;
    void *watchdog;
    void *supply;
    void *indicator;
};

extern volatile u32 fgbl_service_cookie;
extern volatile u32 fgbl_service_active;
extern u8 sram_flash_writer_singleton;
extern struct writer_wrapper sram_writer_wrapper_singleton;
extern LZ4_stream_t sram_service_lz4_state;
/* Diagnostics and compressed transfers are serialized by the session. */
extern union {
    u8 raw[FGBL_SERVICE_BLOCK_MAX];
    struct {
        u32 vectors[256];
        u8 block[2048];
    } scan;
} sram_service_lz4_buffer;
extern FgblService sram_service_session;

/* The updater stack ends below this workspace in both SRAM layouts. */
_Static_assert(sizeof(LZ4_stream_t) <= 0x5000u, "LZ4 state exceeds reserved SRAM");
_Static_assert(sizeof(sram_service_lz4_buffer) <= 0x1000u, "Service scratch exceeds reserved SRAM");
_Static_assert(sizeof(FgblService) <= 0x3000u, "CAN session exceeds reserved SRAM");

extern void sram_updater_run_staged_upgrade_flow(void *context);
extern void sram_status_blinker_service(void *indicator);
extern u32 sram_updater_get_tick(void);

/* Native SPI-NOR job API retained in the copied SRAM updater. */
extern void *sram_nor_read_job_get(int index);
extern int sram_nor_read_job_submit_and_copy(
    void *job, const void *command, u32 command_length,
    void *destination, u32 read_length, nor_chip_select_fn chip_select);
extern int sram_nor_read_job_transmit(
    void *job, const void *data, u32 length,
    nor_chip_select_fn chip_select);
extern int sram_nor_write_status_register(void *reader, u8 status);
extern void sram_nor_delay_ticks(u32 ticks);
extern void sram_nor_set_chip_select(int selected);
extern void sram_nor_set_write_protect(void *unused, int protected_state);
extern void *sram_nor_spi_reader_singleton(void);

/* Native internal-flash writer API retained in the copied SRAM updater. */
extern void *sram_flash_writer_init(void *writer);
extern void sram_flash_writer_queue_overlapping_sectors(
    void *writer, u32 address, u32 length);
extern void sram_flash_writer_unlock(void);
extern void sram_flash_writer_lock(void);
extern int sram_flash_writer_busy(void);
extern void sram_flash_writer_erase_next_sector(void *writer);
extern int sram_flash_writer_erase_queue_done(void *writer);
extern int sram_flash_writer_program_range(
    void *writer, u32 destination, const void *source, u32 length);
extern int sram_flash_writer_flush_partial(void *writer);

#define REG16(address) (*(volatile u16 *)(address))
#define REG32(address) (*(volatile u32 *)(address))

/* Gate-to-extension state passed through fixed SRAM words. */
#define SERVICE_COOKIE 0x43565253u
#define SERVICE_ACTIVE 0x56544341u
#define SERVICE_ERROR  0x45525200u

#define FLASH_WAIT_LIMIT 20000000u
#define NOR_COMMAND_READ 0x03u
#define NOR_COMMAND_READ_ID 0x9Fu
#define NOR_COMMAND_WRITE_ENABLE 0x06u
#define NOR_COMMAND_READ_STATUS 0x05u
#define NOR_COMMAND_PAGE_PROGRAM 0x02u
#define NOR_COMMAND_ERASE_4K 0x20u
#define NOR_COMMAND_ERASE_64K 0xD8u
#define NOR_STATUS_BUSY 0x01u
#define NOR_STATUS_WRITE_ENABLE 0x02u
#define NOR_STATUS_WRITE_PROTECT 0x80u
#define NOR_WAIT_LIMIT 1000000u

#define RCC_CR        0x58024400u
#define RCC_CFGR      0x58024410u
#define RCC_D1CFGR    0x58024418u
#define RCC_PLLCKSELR 0x58024428u
#define RCC_PLLCFGR   0x5802442Cu
#define RCC_PLL1DIVR  0x58024430u
#define RCC_PLL1FRACR 0x58024434u
#define RCC_D2CCIP1R  0x58024450u
#define RCC_APB1HRSTR 0x58024494u
#define RCC_RSR       0x580244D0u
#define RCC_AHB1ENR   0x580244D8u
#define RCC_APB1HENR  0x580244ECu
#define RCC_HSIRDY    (1u << 2)
#define RCC_HSIDIV    (3u << 3)
#define RCC_HSERDY    (1u << 17)
#define RCC_PLL1RDY   (1u << 25)
#define RCC_SWS       (7u << 3)
#define RCC_SWS_HSI   (0u << 3)
#define RCC_SWS_PLL1  (3u << 3)
#define RCC_CPU_DIVIDED (1u << 11)
#define RCC_PLLSRC    3u
#define RCC_PLLSRC_HSE 2u
#define RCC_PLL1FRACEN (1u << 0)
#define RCC_DIVP1EN   (1u << 16)
#define RCC_FRACN1    (0x1FFFu << 3)
#define RCC_ADC12EN   (1u << 5)
#define RCC_FDCANEN   (1u << 8)
#define RCC_FDCANRST  (1u << 8)
#define RCC_FDCANSEL_MASK 0x30000000u

#define ADC2_ISR REG32(0x40022100u)
#define ADC2_CR  REG32(0x40022108u)
#define ADC2_DR  REG32(0x40022140u)
#define ADC_ADRDY (1u << 0)
#define ADC_EOC (1u << 2)
#define ADC_EOS (1u << 3)
#define ADC_OVR (1u << 4)
#define ADC_ADEN (1u << 0)
#define ADC_ADSTART (1u << 2)
#define SUPPLY_STABLE_MS 100u
#define SUPPLY_MIN_SAMPLE 2199u
#define OTA_PENDING 0x78043955u

/* Current STM32H7 flash options. SCAR bounds are inclusive 256-byte pages. */
#define FLASH_OPTSR_CUR 0x5200201Cu
#define FLASH_OPTSR_OPT_BUSY (1u << 0)
#define FLASH_OPTSR_SECURITY (1u << 21)
#define FLASH_SCAR_CUR1 0x52002030u
#define FLASH_SCAR_PAGE_MASK 0xFFFu

#ifdef FGBL_VER_2_1_0
#define FGBL_SELF_SIGNATURE_BRANCH 0x080034F4u
#define FGBL_APP_CONF_SIGNATURE_BRANCH 0x08003550u
#define FGBL_OTA0006_RSA_RESULT_BRANCH 0x0800E338u
#define FGBL_PUBLIC_KEY_SHA256 0x08005B17u
#endif

#define IWDG1_KR REG32(0x58004800u)
#define IWDG_REFRESH 0x0000AAAAu
#define SCB_AIRCR REG32(0xE000ED0Cu)
#define SCB_AIRCR_VECTKEY 0x05FA0000u
#define SCB_AIRCR_PRIGROUP_MASK 0x00000700u
#define SCB_AIRCR_SYSRESETREQ (1u << 2)

struct service_state {
    FgblServiceIo io;
    FgblSecurityInfo security;
#ifdef FGBL_VER_2_1_0
    u8 key_digest[32];
#endif
    u32 last_tick;
    u32 good_since;
    u32 reset_flags;
    u16 supply_adc;
    u8 init_failures;
    u8 first_timeout;
    bool supply_good;
    bool nor_initialized;
    bool nor_status_set;
};

static void barrier(void)
{
    __asm__ volatile ("dsb" ::: "memory");
}

static u32 millis(void *context)
{
    return sram_updater_get_tick();
}

/* The updater already configured ADC2 for the supply
 * divider. Its synchronous HAL reader waits forever on a missing conversion.
 * Bound both waits independently of the updater tick. */
static bool adc_ready(u32 flag)
{
    for (u32 left = 4096u; left; --left) {
        if (ADC2_ISR & flag) return true;
    }
    return false;
}

static u16 supply_sample(void)
{
    if (!(REG32(RCC_AHB1ENR) & RCC_ADC12EN)) return UINT16_MAX;
    if (!(ADC2_CR & ADC_ADEN)) {
        ADC2_ISR = ADC_ADRDY;
        ADC2_CR |= ADC_ADEN;
    }
    if (!adc_ready(ADC_ADRDY) || (ADC2_CR & ADC_ADSTART)) return UINT16_MAX;
    ADC2_ISR = ADC_EOC | ADC_EOS | ADC_OVR;
    ADC2_CR |= ADC_ADSTART;
    return adc_ready(ADC_EOC) ? (u16)ADC2_DR : UINT16_MAX;
}

static void sample_supply(struct service_state *state, u32 now)
{
    state->supply_adc = supply_sample();
    bool good = state->supply_adc != UINT16_MAX && state->supply_adc >= SUPPLY_MIN_SAMPLE;
    if (good && !state->supply_good) state->good_since = now;
    state->supply_good = good;
}

/* Gate only the next physical operation. An active command always reaches
 * readback, even after a dip. The native wrapper can reset on low voltage,
 * so service its indicator directly for the entire session. */
static bool supply_ready(void *context)
{
    struct service_state *state = context;
    u32 now = sram_updater_get_tick();
    sample_supply(state, now);
    return state->supply_good && now - state->good_since >= SUPPLY_STABLE_MS;
}

static void service_housekeeping(void *context)
{
    struct service_state *state = context;
    u32 now = sram_updater_get_tick();

    if (state->last_tick == now) return;
    state->last_tick = now;
    IWDG1_KR = IWDG_REFRESH;
    sram_status_blinker_service(sram_writer_wrapper_singleton.indicator);
    sample_supply(state, now);
}

/* SPI-NOR backend built on the native updater's synchronous job API. */
/* The native initializer also writes the status register. Prepare just
 * the bus for reads and apply status protection before the first mutation. */
static void nor_prepare(struct service_state *state)
{
    if (state->nor_initialized) return;
    sram_nor_set_chip_select(0);
    sram_nor_set_write_protect(0, 1);
    sram_nor_delay_ticks(10);
    state->nor_initialized = true;
}

static int nor_receive(const u8 *command, u32 command_length,
                       u8 *destination, u32 length)
{
    void *job = sram_nor_read_job_get(0);
    return sram_nor_read_job_submit_and_copy(
        job, command, command_length, destination, length,
        sram_nor_set_chip_select
    );
}

static int nor_transmit(const u8 *data, u32 length)
{
    void *job = sram_nor_read_job_get(0);
    return sram_nor_read_job_transmit(
        job, data, length, sram_nor_set_chip_select
    );
}

static int nor_read_status(u8 *status)
{
    u8 command = NOR_COMMAND_READ_STATUS;

    return nor_receive(&command, 1u, status, 1u);
}

static void nor_identify(struct service_state *state, u8 jedec[3])
{
    u8 command = NOR_COMMAND_READ_ID;
    u8 status, id[3];

    nor_prepare(state);
    if (!nor_read_status(&status) || (status & NOR_STATUS_BUSY)) return;
    if (!nor_receive(&command, 1u, id, sizeof(id)) || !id[0] || id[0] == 0xffu) return;
    for (unsigned i = 0; i < sizeof(id); i++) jedec[i] = id[i];
}

static int nor_write_enable(void)
{
    u8 command = NOR_COMMAND_WRITE_ENABLE;
    u8 status;

    if (nor_transmit(&command, 1u) == 0 ||
        nor_read_status(&status) == 0) {
        return 0;
    }
    return (status & NOR_STATUS_WRITE_ENABLE) != 0u;
}

static int nor_wait_ready(void *context)
{
    u32 limit = NOR_WAIT_LIMIT;
    u8 status;

    while (limit-- != 0u) {
        service_housekeeping(context);
        if (nor_read_status(&status) == 0) {
            return 0;
        }
        if ((status & NOR_STATUS_BUSY) == 0u) {
            return 1;
        }
    }
    return 0;
}

static int nor_read_range(u32 offset, u8 *destination, u32 length)
{
    u8 command[4];

    while (length != 0u) {
        u32 chunk = length > FGBL_NOR_PAGE_SIZE ? FGBL_NOR_PAGE_SIZE : length;

        command[0] = NOR_COMMAND_READ;
        command[1] = (u8)(offset >> 16);
        command[2] = (u8)(offset >> 8);
        command[3] = (u8)offset;
        if (nor_receive(command, sizeof(command), destination, chunk) == 0) {
            return 0;
        }
        offset += chunk;
        destination += chunk;
        length -= chunk;
    }
    return 1;
}

/* Internal-flash backend built on the native SRAM flash writer. */
static int flash_erase_sector(void *context, u32 address)
{
    void *writer = &sram_flash_writer_singleton;
    u32 wait_limit;

    sram_flash_writer_init(writer);
    sram_flash_writer_queue_overlapping_sectors(
        writer, address, FGBL_FLASH_SECTOR_SIZE
    );
    sram_flash_writer_unlock();
    while (sram_flash_writer_erase_queue_done(writer) == 0) {
        sram_flash_writer_erase_next_sector(writer);
        wait_limit = FLASH_WAIT_LIMIT;
        while (sram_flash_writer_busy() == 0) {
            service_housekeeping(context);
            if (--wait_limit == 0u) {
                sram_flash_writer_lock();
                return 0;
            }
        }
    }
    sram_flash_writer_lock();
    barrier();
    return 1;
}

static int nor_mutate(void *context, const u8 *command, u32 length)
{
    struct service_state *state = context;
    if (!state->nor_status_set) {
        nor_prepare(state);
        void *reader = sram_nor_spi_reader_singleton();
        if (!supply_ready(state) ||
            !sram_nor_write_status_register(reader, NOR_STATUS_WRITE_PROTECT)) return 0;
        state->nor_status_set = true;
        if (!supply_ready(state)) return 0;
    }

    sram_nor_set_write_protect(0, 0);
    int ok = nor_write_enable() && nor_transmit(command, length) &&
             nor_wait_ready(context);
    sram_nor_set_write_protect(0, 1);
    return ok;
}

/* The core validates erase geometry and splits writes at page boundaries.
 * Every driver returns after the hardware operation, before core readback. */
static int storage_erase(void *context, u8 target, u32 offset, u32 length)
{
    if (target == FGBL_TARGET_FGCB) return flash_erase_sector(context, offset);
    u8 command[] = {
        length == 4096u ? NOR_COMMAND_ERASE_4K : NOR_COMMAND_ERASE_64K,
        (u8)(offset >> 16), (u8)(offset >> 8), (u8)offset
    };
    return nor_mutate(context, command, sizeof(command));
}

static int storage_read(void *context, u8 target, u32 offset, u8 *destination, u16 length)
{
    if (target == FGBL_TARGET_FGCB) {
        for (u32 i = 0; i != length; ++i) {
            destination[i] = *(volatile const u8 *)(offset + i);
        }
        return 1;
    }
    if (target == FGBL_TARGET_SPIN) {
        nor_prepare(context);
        return nor_read_range(offset, destination, length);
    }
    return fgbl_memory_read(target, offset, destination, length);
}

static int storage_write(void *context, u8 target, u32 offset, const u8 *source, u16 length)
{
    if (target != FGBL_TARGET_FGCB && target != FGBL_TARGET_SPIN) {
        /* The complete request and transport state must survive through TX. */
        u32 session = (u32)&sram_service_session;
        if (target == FGBL_TARGET_SRAM && offset < session + sizeof(FgblService) &&
            offset + length > session) return 0;
        return fgbl_memory_write(target, offset, source, length);
    }
    if (target == FGBL_TARGET_FGCB) {
        void *writer = &sram_flash_writer_singleton;
        sram_flash_writer_init(writer);
        sram_flash_writer_unlock();
        int ok = sram_flash_writer_program_range(writer, offset, source, length) &&
                 sram_flash_writer_flush_partial(writer);
        sram_flash_writer_lock();
        barrier();
        return ok;
    }

    u8 command[4u + FGBL_NOR_PAGE_SIZE];
    command[0] = NOR_COMMAND_PAGE_PROGRAM;
    command[1] = (u8)(offset >> 16);
    command[2] = (u8)(offset >> 8);
    command[3] = (u8)offset;
    for (u32 i = 0; i != length; ++i) command[4u + i] = source[i];
    return nor_mutate(context, command, 4u + length);
}

/* Record the running image's policy once. Replacing the image in flash
 * does not change the service currently executing from SRAM. */
#ifdef FGBL_VER_2_1_0
static const u8 build_id[16] = "2.1.0.8046cc2bd";

static u8 signature_state(u16 instruction, u16 required, u16 optional)
{
    if (instruction == required) return 1u;
    if (instruction == optional) return 0u;
    return FGBL_SECURITY_UNKNOWN;
}
#else
static const u8 build_id[16] = "1.1.0.736edbdfd";
#endif

static void snapshot_policy(struct service_state *state)
{
    FgblSecurityInfo *info = &state->security;
    info->legacy = FGBL_LEGACY_STOCK;
#ifdef FGBL_VER_2_1_0
    info->fgbl_signature = signature_state(REG16(FGBL_SELF_SIGNATURE_BRANCH), 0xD101u, 0xE001u);
    info->apcx_signature = signature_state(REG16(FGBL_APP_CONF_SIGNATURE_BRANCH), 0xD108u, 0xE008u);
    info->ota0006_signature = signature_state(REG16(FGBL_OTA0006_RSA_RESULT_BRANCH), 0xD109u, 0xE009u);
    info->allow_fgbl_0005 = 0u;
    info->allow_fgbl_0006 = 1u;
    info->key_count = 1u;
    for (u32 i = 0; i != sizeof(state->key_digest); ++i) {
        state->key_digest[i] = *(const volatile u8 *)(FGBL_PUBLIC_KEY_SHA256 + i);
    }
    info->digests[0] = state->key_digest;
#else
    info->allow_fgbl_0005 = 1u;
    info->allow_fgbl_0006 = FGBL_SECURITY_UNSUPPORTED;
    info->ota0006_signature = FGBL_SECURITY_UNSUPPORTED;
#endif
}

static void security_info(void *context, FgblSecurityInfo *info)
{
    struct service_state *state = context;
    *info = state->security;
    u32 optsr = REG32(FLASH_OPTSR_CUR);
    if (optsr & FLASH_OPTSR_OPT_BUSY) {
        info->security_enabled = FGBL_SECURITY_UNKNOWN;
        info->fgbl_secure = FGBL_SECURITY_UNKNOWN;
        return;
    }
    info->security_enabled = (optsr & FLASH_OPTSR_SECURITY) != 0u;
    if (info->security_enabled) {
        u32 scar = REG32(FLASH_SCAR_CUR1);
        u32 first = scar & FLASH_SCAR_PAGE_MASK;
        u32 last = (scar >> 16) & FLASH_SCAR_PAGE_MASK;
        info->fgbl_secure = first <= last;
    }
}

/* Report a clock profile only when the active source and dividers match. */
static u8 cpu_clock(void)
{
    u32 source = REG32(RCC_CFGR) & RCC_SWS;
    u32 cr = REG32(RCC_CR);
    if (REG32(RCC_D1CFGR) & RCC_CPU_DIVIDED) return 0;
    if (source == RCC_SWS_HSI && (cr & (RCC_HSIRDY | RCC_HSIDIV)) == RCC_HSIRDY)
        return FGBL_DIAG_CPU_HSI;
    if (source != RCC_SWS_PLL1 || (cr & (RCC_HSERDY | RCC_PLL1RDY)) != (RCC_HSERDY | RCC_PLL1RDY))
        return 0;

    u32 select = REG32(RCC_PLLCKSELR);
    u32 config = REG32(RCC_PLLCFGR);
    if ((select & RCC_PLLSRC) != RCC_PLLSRC_HSE || !(config & RCC_DIVP1EN)) return 0;
    if ((config & RCC_PLL1FRACEN) && (REG32(RCC_PLL1FRACR) & RCC_FRACN1)) return 0;

    /* Air11 HSE is 16 MHz. Compare 16 * N / (M * P) without rounding. */
    u32 dividers = REG32(RCC_PLL1DIVR);
    u32 m = (select >> 4) & 0x3fu;
    u32 n = (dividers & 0x1ffu) + 1u;
    u32 p = ((dividers >> 9) & 0x7fu) + 1u;
    return 16u * n == 200u * m * p ? FGBL_DIAG_CPU_PLL1P : 0;
}

/* Both updaters keep their interrupt table at the start of AXI SRAM.
 * Preserve all IRQs, including SysTick, during the scan. */
#define SCB_VTOR  REG32(0xe000ed08u)
#define SCB_CFSR  REG32(0xe000ed28u)
#define SCB_HFSR  REG32(0xe000ed2cu)
#define CFSR_PRECISERR (1u << 9)
#define CFSR_BFARVALID (1u << 15)
#define HFSR_FORCED (1u << 30)
#define FLASH_CR1 0x5200200Cu
#define FLASH_SR1 0x52002010u
#define FLASH_CCR1 0x52002014u
#define FLASH_PRAR_CUR1 0x52002028u
#define FLASH_BANK_STRIDE 0x100u
#define FLASH_OPTSR_SWAP_BANK (1u << 31)
#define FLASH_SR_BUSY_MASK 7u /* BSY, WBNE, QW */
#define FLASH_DBECCERR (1u << 26)

extern const u8 diagnostic_load[], diagnostic_read_failed[];

/* R0 must still point at the failing word when the CPU stacks it.
 * BFAR can be stale on a double-bit ECC error (ES0392, 2.2.6). */
__attribute__((naked, noinline))
static int diagnostic_copy(u32 address, u8 *out, u32 length)
{
    __asm__ volatile (
        ".global diagnostic_load\n"
        "diagnostic_load:\n"
        "ldr r3, [r0]\n"
        "adds r0, #4\n"
        "str r3, [r1], #4\n"
        "subs r2, #4\n"
        "bne diagnostic_load\n"
        "movs r0, #1\n"
        "bx lr\n"
        ".global diagnostic_read_failed\n"
        "diagnostic_read_failed:\n"
        "movs r0, #0\n"
        "bx lr\n"
    );
}

/* Resume only a precise ECC fault at the single guarded load. Forward
 * every other exception to the updater's original handler. */
__attribute__((used, noinline))
static u32 diagnostic_fault(u32 *frame, u32 exception)
{
    u32 address = frame[0];
    u32 flags = SCB_CFSR;
    u32 bank = address < FGBL_FLASH_BASE + FGBL_FLASH_BANK_SIZE ? 0u : FLASH_BANK_STRIDE;
    if (frame[6] != (u32)diagnostic_load || SCB_HFSR != (exception == 3u ? HFSR_FORCED : 0u) ||
        address - FGBL_FLASH_BASE >= 2u * FGBL_FLASH_BANK_SIZE ||
        (flags & ~CFSR_BFARVALID) != CFSR_PRECISERR ||
        !(REG32(FLASH_SR1 + bank) & FLASH_DBECCERR))
        return REG32(FGBL_SRAM_BASE + 4u * exception);

    REG32(FLASH_CCR1 + bank) = FLASH_DBECCERR;
    SCB_CFSR = flags;
    if (exception == 3u) SCB_HFSR = HFSR_FORCED;
    frame[6] = (u32)diagnostic_read_failed;
    barrier();
    return 0;
}

__attribute__((naked))
static void diagnostic_exception(void)
{
    __asm__ volatile (
        "tst lr, #4\n"
        "ite eq\n"
        "mrseq r0, msp\n"
        "mrsne r0, psp\n"
        "mrs r1, ipsr\n"
        "push {r4, lr}\n"
        "bl diagnostic_fault\n"
        "pop {r4, lr}\n"
        "cbz r0, 1f\n"
        "bx r0\n"
        "1: bx lr\n"
    );
}

static bool overlaps_pages(u32 bounds, u32 first, u32 last)
{
    u32 low = bounds & FLASH_SCAR_PAGE_MASK;
    u32 high = (bounds >> 16) & FLASH_SCAR_PAGE_MASK;
    return low == high || (low < high && low <= last && high >= first);
}

static bool region_readable(u32 start, u32 end, u32 options)
{
    for (u32 i = 0; i < 2; i++) {
        u32 base = FGBL_FLASH_BASE + i * FGBL_FLASH_BANK_SIZE;
        u32 limit = base + FGBL_FLASH_BANK_SIZE;
        if (start >= limit || end <= base) continue;
        u32 bank = i * FLASH_BANK_STRIDE;
        u32 first = start > base ? (start - base) / 256u : 0;
        u32 last = ((end < limit ? end : limit) - base - 1u) / 256u;
        if (REG32(FLASH_SR1 + bank) & (FLASH_SR_BUSY_MASK | FLASH_DBECCERR)) return false;
        if (REG32(FLASH_CR1 + bank) & FLASH_DBECCERR) return false;
        if (overlaps_pages(REG32(FLASH_PRAR_CUR1 + bank), first, last)) return false;
        if ((options & FLASH_OPTSR_SECURITY) &&
            overlaps_pages(REG32(FLASH_SCAR_CUR1 + bank), first, last)) return false;
    }
    return true;
}

static u8 region_crc(struct service_state *state, u32 start, u32 end, u32 options)
{
    if (!region_readable(start, end, options)) return FGBL_DIAG_UNCHECKED;
    u16 crc = 0xffffu;
    u8 *block = sram_service_lz4_buffer.scan.block;
    const u32 chunk = sizeof(sram_service_lz4_buffer.scan.block);
    for (u32 address = start; address < end; address += chunk) {
        service_housekeeping(state);
        if (!diagnostic_copy(address, block, chunk)) return FGBL_DIAG_READ_ERROR;
        crc = fgbl_crc16_update(crc, block, chunk);
    }
    /* The big-endian footer gives a zero remainder over the whole region. */
    return crc ? FGBL_DIAG_INVALID : FGBL_DIAG_OK;
}

static void select_vectors(u32 address)
{
    barrier();
    SCB_VTOR = address;
    __asm__ volatile ("dsb\nisb" ::: "memory");
}

static void installed_crc(struct service_state *state, FgblDiagnostics *report)
{
#ifdef FGBL_VER_2_1_0
    report->crc[0] = FGBL_DIAG_NA; /* The signature occupies the end of FGBL. */
#endif
    u32 options = REG32(FLASH_OPTSR_CUR);
    if (options & (FLASH_OPTSR_OPT_BUSY | FLASH_OPTSR_SWAP_BANK)) return;
    if (SCB_VTOR != FGBL_SRAM_BASE || SCB_CFSR || SCB_HFSR) return;

    u32 *vectors = sram_service_lz4_buffer.scan.vectors;
    const u32 count = sizeof(sram_service_lz4_buffer.scan.vectors) / sizeof(*vectors);
    for (u32 i = 0; i < count; i++) vectors[i] = REG32(FGBL_SRAM_BASE + 4u * i);
    vectors[3] = vectors[5] = (u32)diagnostic_exception;
    select_vectors((u32)vectors);
    u32 conf = FGBL_FLASH_BASE + FGBL_FLASH_SECTOR_SIZE;
    u32 appl = conf + FGBL_FLASH_SECTOR_SIZE;
    u32 end = FGBL_FLASH_BASE + 2u * FGBL_FLASH_BANK_SIZE;
#ifndef FGBL_VER_2_1_0
    report->crc[0] = region_crc(state, FGBL_FLASH_BASE, conf, options);
#endif
    report->crc[1] = region_crc(state, conf, appl, options);
    report->crc[2] = region_crc(state, appl, end, options);
    select_vectors(FGBL_SRAM_BASE);
}

static bool diagnostics(void *context, u8 mode, FgblDiagnostics *report)
{
    struct service_state *state = context;
    report->reason = FGBL_DIAG_MANUAL;
    if (mode == FGBL_DIAG_QUICK) return true;
    if (mode == FGBL_DIAG_CONTINUE) return false;

    installed_crc(state, report);
    nor_identify(state, report->jedec);
    report->reset_flags = state->reset_flags;
    report->cpu = cpu_clock();
    report->fdcan = FGBL_DIAG_FDCAN_HSE;
    report->init_failures = state->init_failures;
    report->first_timeout = state->first_timeout;
    report->supply_adc = state->supply_adc;
    if (state->supply_adc == UINT16_MAX) report->write_gate = FGBL_DIAG_WRITE_ADC;
    else if (!state->supply_good) report->write_gate = FGBL_DIAG_WRITE_LOW;
    else if (state->last_tick - state->good_since < SUPPLY_STABLE_MS)
        report->write_gate = FGBL_DIAG_WRITE_WAIT;
    else report->write_gate = FGBL_DIAG_WRITE_READY;

    u32 request;
    if (fgbl_memory_read(FGBL_TARGET_RTCB, 5u * sizeof(u32), (u8 *)&request, sizeof(request)))
        report->pending = request == OTA_PENDING ? FGBL_DIAG_PENDING_YES : FGBL_DIAG_PENDING_NO;
    return true;
}

static int send_frame(void *context, const u8 *frame, u8 length)
{
    struct service_state *state = context;
    int result = fgbl_fdcan_send(&state->io, frame, length);
    if (result == FGBL_FDCAN_WAIT_TX && !state->first_timeout) state->first_timeout = (u8)-result;
    return result;
}

static void after_send(void *context, u8 command)
{
    if (command == FGBL_SERVICE_RESET) {
        barrier();
        SCB_AIRCR = SCB_AIRCR_VECTKEY | (SCB_AIRCR & SCB_AIRCR_PRIGROUP_MASK) |
                    SCB_AIRCR_SYSRESETREQ;
        barrier();
        for (;;) {}
    }
}

static void init_can(void)
{
    /* The native updater already runs HSE at 16 MHz. */
    REG32(RCC_D2CCIP1R) &= ~RCC_FDCANSEL_MASK;
    REG32(RCC_APB1HENR) |= RCC_FDCANEN;
    (void)REG32(RCC_APB1HENR);
    REG32(RCC_APB1HRSTR) |= RCC_FDCANRST;
    REG32(RCC_APB1HRSTR) &= ~RCC_FDCANRST;
    (void)REG32(RCC_APB1HRSTR);
    barrier();
}

static void service_loop(void)
{
    struct service_state state = {
        .io = {
            .receive = fgbl_fdcan_receive,
            .send = send_frame,
            .millis = millis,
            .housekeeping = service_housekeeping,
            .after_send = after_send,
            .context = &state,
        },
        .reset_flags = REG32(RCC_RSR),
        /* Native startup has already checked 100 ms of good supply. */
        .supply_good = true,
    };
    FgblStorage storage = {
        .read = storage_read,
        .erase = storage_erase,
        .write = storage_write,
        .context = &state,
        .housekeeping = service_housekeeping,
        .ready = supply_ready,
    };
    FgblServiceCommands commands = {
        .storage = &storage,
        .build_id = build_id,
        .raw_block = sram_service_lz4_buffer.raw,
        .compression_state = &sram_service_lz4_state,
        .security_info = security_info,
        .diagnostics = diagnostics,
        .context = &state,
    };

    snapshot_policy(&state);
    u32 now = sram_updater_get_tick();
    state.good_since = now - SUPPLY_STABLE_MS;
    state.last_tick = now - 1u;
    service_housekeeping(&state);
    for (;;) {
        init_can();
        int result = fgbl_fdcan_init(&state.io, false);
        if (result == 0) break;
        if (state.init_failures != UINT8_MAX) ++state.init_failures;
        if (!state.first_timeout) state.first_timeout = (u8)-result;
        fgbl_service_active = SERVICE_ERROR | (u32)-result;
        service_housekeeping(&state);
    }
    fgbl_service_active = SERVICE_ACTIVE;
    fgbl_service_init(&sram_service_session, state.io, fgbl_service_dispatch, &commands);
    for (;;) fgbl_service_poll(&sram_service_session);
}

void __attribute__((section(".text.0.main"))) start(void *context)
{
    if (fgbl_service_cookie != SERVICE_COOKIE) {
        sram_updater_run_staged_upgrade_flow(context);
        return;
    }
    fgbl_service_cookie = 0u;
    barrier();
    service_loop();
}
