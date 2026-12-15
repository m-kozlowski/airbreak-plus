/* Finish a cellular flow-generator download after CheckFile succeeds. */

#include "file_fetcher.h"

typedef struct {
    unsigned char reserved[0x0Cu];
    upgrade_command_executor_t *executor;
} apply_file_state_t;

enum { FIRMWARE_FILE_DOWNLOAD_SUCCESS = 5 };

void __attribute__((section(".text.0.main")))
start(apply_file_state_t *state)
{
    upgrade_command_executor_t *executor = state->executor;
    void *config = executor->config;

    if (!config_equals(config, key_type, "FG")) {
        upgrade_state_apply_file_enter(state);
        return;
    }

    /* Report the verified download through the native status sender. Keep
     * the component and status URI until the asynchronous report completes.
     */
    file_fetcher_clear_source(config);
    config_set(config, key_size, "");
    upgrade_command_executor_set_result(executor, FIRMWARE_FILE_DOWNLOAD_SUCCESS);
    upgrade_command_executor_report_status(executor);
}

void cloud_stage_reported(apply_file_state_t *state)
{
    upgrade_command_executor_t *executor = state->executor;
    void *config = executor->config;

    if (!config_equals(config, key_type, "FG")) {
        upgrade_state_apply_file_reported(state);
        return;
    }

    config_set(config, key_type, "");
    config_set(config, key_start_time, "");
    config_set(config, key_status, "");
    file_fetcher_release(executor);
}
