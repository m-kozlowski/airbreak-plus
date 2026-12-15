/* Both updaters leave this workspace above the native stack. */
sram_service_lz4_state = 0x24030000;
sram_service_lz4_buffer = 0x24035000;
sram_service_session = 0x24036000;

/* The updater calls the first instruction and does no C startup. */
ASSERT((start & ~1) == ADDR(.text), "FGBL extension must begin at start")
ASSERT(SIZEOF(.bss) == 0 && SIZEOF(.data) == 0, "FGBL extension needs C startup")
SECTIONS {} INSERT AFTER .text;
