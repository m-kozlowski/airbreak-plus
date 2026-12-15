/* FGBL 2.1.0.8046cc2bd and its copied SRAM updater. */

#define NSTUB(addr, name) \
    .global name; \
    .type name, %function; \
    .thumb_set name, addr

#define NDATA(addr, name) \
    .global name; \
    .type name, %object; \
    name = addr

.text

NSTUB(0x080038FA, fgbl_read_backup_register)
NSTUB(0x24007140, sram_updater_run_staged_upgrade_flow)
NSTUB(0x2400EC4C, sram_updater_crc16_ccitt)
NSTUB(0x2400612E, sram_nor_read_job_submit_and_copy)
NSTUB(0x2400618A, sram_nor_read_job_transmit)
NSTUB(0x24006290, sram_nor_read_job_get)
NSTUB(0x240062C2, sram_writer_wrapper_service)
NSTUB(0x24005E0C, sram_status_blinker_service)
NSTUB(0x24001AE8, sram_updater_get_tick)
NSTUB(0x24006434, sram_flash_writer_init)
NSTUB(0x24006484, sram_flash_writer_queue_overlapping_sectors)
NSTUB(0x240064C2, sram_flash_writer_unlock)
NSTUB(0x240064CA, sram_flash_writer_lock)
NSTUB(0x240064D2, sram_flash_writer_busy)
NSTUB(0x240064F8, sram_flash_writer_erase_next_sector)
NSTUB(0x24006548, sram_flash_writer_erase_queue_done)
NSTUB(0x2400655A, sram_flash_writer_program_range)
NSTUB(0x240065A8, sram_flash_writer_flush_partial)
NSTUB(0x240103D8, sram_nor_enable_status_write_protection)
NSTUB(0x24010410, sram_nor_write_status_register)
NSTUB(0x24010614, sram_nor_delay_ticks)
NSTUB(0x2401057C, sram_nor_set_chip_select)
NSTUB(0x240105AE, sram_nor_set_write_protect)
NSTUB(0x240105C8, sram_nor_spi_reader_singleton)

NDATA(0x24026D40, sram_flash_writer_singleton)
NDATA(0x24027240, sram_writer_wrapper_singleton)
NDATA(0x2401FFF0, fgbl_service_cookie)
NDATA(0x2401FFF4, fgbl_service_active)
