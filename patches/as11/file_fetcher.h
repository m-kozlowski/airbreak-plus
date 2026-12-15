#ifndef AS11_FILE_FETCHER_H
#define AS11_FILE_FETCHER_H

#include "stubs.h"

typedef struct {
    const void **vtable;
} native_object_t;

typedef struct {
    const void *vtable;
    const void **http_vtable;
    void *logger;
    void *config;
    native_object_t *http_client;
    void *file_receiver;
    unsigned int bytes_received;
} modem_fota_t;

typedef struct {
    unsigned char reserved[0x0Cu];
    void *config;
    unsigned char storage[0x28u];
    modem_fota_t fota;
} upgrade_command_executor_t;

static const char key_path[] = "UPGRD_PATH";
static const char key_host[] = "UPGRD_HOST";
static const char key_port[] = "UPGRD_PORT";
static const char key_protocol[] = "UPGRD_HTTPS";
static const char key_type[] = "UPGRD_TYPE";
static const char key_size[] = "UPGRD_SIZE";
static const char key_status[] = "UPGRD_STATUS_URI";
static const char key_start_time[] = "UPGRD_START_TIME";

static inline void config_set(void *config, const char *key, const char *value)
{
    typedef void (*config_set_t)(void *, const char *, const char *);
    const void **vtable = ((native_object_t *)config)->vtable;
    ((config_set_t)vtable[2])(config, key, value);
}

static inline int config_equals(void *config, const char *key, const char *value)
{
    typedef int (*config_equals_t)(void *, const char *, const char *);
    const void **vtable = ((native_object_t *)config)->vtable;
    return ((config_equals_t)vtable[7])(config, key, value);
}

static inline void file_fetcher_clear_source(void *config)
{
    config_set(config, key_path, "");
    config_set(config, key_host, "");
    config_set(config, key_port, "");
    config_set(config, key_protocol, "");
}

/* FileFetcher result 0 arms the upgrade checker. Result 1 releases the task
 * after the caller has recorded the outcome of a download-only request.
 */
static inline void file_fetcher_release(upgrade_command_executor_t *executor)
{
    upgrade_command_executor_reset(executor);
    upgrade_command_executor_notify_result(executor, 1u);
}

#endif
