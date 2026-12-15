/*
 * CAN service adapter for the native SRAM updater. The gate selects the
 * service once. Otherwise the native updater receives its original context.
 */

#include "fgbl/commands.h"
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
extern u8 sram_service_lz4_buffer[FGBL_SERVICE_BLOCK_MAX];
extern FgblService sram_service_session;

/* The updater stack ends below this workspace in both SRAM layouts. */
_Static_assert(sizeof(LZ4_stream_t) <= 0x5000u, "LZ4 state exceeds reserved SRAM");
_Static_assert(FGBL_SERVICE_BLOCK_MAX <= 0x1000u, "LZ4 block exceeds reserved SRAM");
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
#define NOR_COMMAND_WRITE_ENABLE 0x06u
#define NOR_COMMAND_READ_STATUS 0x05u
#define NOR_COMMAND_PAGE_PROGRAM 0x02u
#define NOR_COMMAND_ERASE_4K 0x20u
#define NOR_COMMAND_ERASE_64K 0xD8u
#define NOR_STATUS_BUSY 0x01u
#define NOR_STATUS_WRITE_ENABLE 0x02u
#define NOR_STATUS_WRITE_PROTECT 0x80u
#define NOR_WAIT_LIMIT 1000000u

#define RCC_D2CCIP1R  0x58024450u
#define RCC_APB1HRSTR 0x58024494u
#define RCC_AHB1ENR   0x580244D8u
#define RCC_APB1HENR  0x580244ECu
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

static bool supply_sample(void)
{
    if (!(REG32(RCC_AHB1ENR) & RCC_ADC12EN)) return false;
    if (!(ADC2_CR & ADC_ADEN)) {
        ADC2_ISR = ADC_ADRDY;
        ADC2_CR |= ADC_ADEN;
    }
    if (!adc_ready(ADC_ADRDY) || (ADC2_CR & ADC_ADSTART)) return false;
    ADC2_ISR = ADC_EOC | ADC_EOS | ADC_OVR;
    ADC2_CR |= ADC_ADSTART;
    return adc_ready(ADC_EOC) && ADC2_DR >= SUPPLY_MIN_SAMPLE;
}

static void sample_supply(struct service_state *state, u32 now)
{
    bool good = supply_sample();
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

static int send_frame(void *context, const u8 *frame, u8 length)
{
    struct service_state *state = context;
    return fgbl_fdcan_send(&state->io, frame, length);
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
        .raw_block = sram_service_lz4_buffer,
        .compression_state = &sram_service_lz4_state,
        .security_info = security_info,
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
