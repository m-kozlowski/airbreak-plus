/* Read-only RPC objects for Airbreak metadata and the running OpenFGBL. */

#include "stubs.h"
#include "rpc_object.h"

#define AIRBREAK_INFO_JSON_CAPACITY 2048u

/* Finalization writes the complete JSON value and its exact encoded length. */
volatile const unsigned char airbreak_info_json[AIRBREAK_INFO_JSON_CAPACITY]
    __attribute__((used, section(".rodata.manifest"))) = {0};
volatile const unsigned int airbreak_info_json_length
    __attribute__((used, section(".rodata.params"))) = 0u;

static int airbreak_info_write_value(void *context, void *encoder)
{
    const rpc_json_span_t span = {
        (const unsigned char *)airbreak_info_json,
        (const unsigned char *)airbreak_info_json + airbreak_info_json_length,
    };

    return json_encoder_write_raw_span(context, encoder, &span);
}

static int airbreak_info_write_schema(void *context, void *encoder)
{
    static const unsigned char schema[] =
        "{\"type\":\"object\",\"readOnly\":true}";
    const rpc_json_span_t span = {
        schema,
        schema + sizeof(schema) - 1u,
    };

    return json_encoder_write_raw_span(context, encoder, &span);
}

static const char airbreak_info_name[] = "AirbreakInfo";

const rpc_object_t airbreak_info_rpc_object
    __attribute__((used, section(".rodata.rpc_object"))) = {
        .name = airbreak_info_name,
        .name_length = sizeof(airbreak_info_name) - 1u,
        /* This object has its own schema and no backing firmware DataItem. */
        .dataitem_var_id = RPC_OBJECT_NO_DATAITEM,
        .write_value = airbreak_info_write_value,
        .write_schema = airbreak_info_write_schema,
    };

/* OpenFGBL copies its 12-byte manifest to ITCM before the ResMed boot-info area. */
#define OPENFGBL_MANIFEST ((const volatile unsigned char *)0x0000fef0u)

static int openfgbl_available(void *context)
{
    const volatile unsigned int *words = (const volatile unsigned int *)OPENFGBL_MANIFEST;
    return words[0] == 0x6e65704f && words[1] == 0x4c424746;
}

static unsigned char *append_decimal_byte(unsigned char *p, unsigned char v)
{
    if (v >= 100) *p++ = '0' + v / 100;
    if (v >= 10) *p++ = '0' + (v / 10) % 10;
    *p++ = '0' + v % 10;
    return p;
}

static int openfgbl_write_version(void *context, void *encoder)
{
    unsigned char value[13];
    unsigned char *p = value;
    if (!openfgbl_available(context)) return 0;
    *p++ = '"';
    for (unsigned int i = 8; i < 11; ++i) {
        if (i != 8) *p++ = '.';
        p = append_decimal_byte(p, OPENFGBL_MANIFEST[i]);
    }
    *p++ = '"';
    const rpc_json_span_t span = {value, p};
    return json_encoder_write_raw_span(context, encoder, &span);
}

static int openfgbl_write_version_schema(void *context, void *encoder)
{
    static const unsigned char schema[] = "{\"type\":\"string\",\"readOnly\":true}";
    const rpc_json_span_t span = {schema, schema + sizeof(schema) - 1u};
    return json_encoder_write_raw_span(context, encoder, &span);
}

const rpc_object_t openfgbl_version_rpc_object
    __attribute__((used, section(".rodata.rpc_object"))) = {
        .name = "OpenFgblVersion",
        .name_length = sizeof("OpenFgblVersion") - 1u,
        .dataitem_var_id = RPC_OBJECT_NO_DATAITEM,
        .is_available = openfgbl_available,
        .write_value = openfgbl_write_version,
        .write_schema = openfgbl_write_version_schema,
    };

static int openfgbl_write_policy(void *context, void *encoder)
{
    unsigned char value[3];
    if (!openfgbl_available(context)) return 0;
    const rpc_json_span_t span = {value, append_decimal_byte(value, OPENFGBL_MANIFEST[11])};
    return json_encoder_write_raw_span(context, encoder, &span);
}

static int openfgbl_write_policy_schema(void *context, void *encoder)
{
    static const unsigned char schema[] = "{\"type\":\"integer\",\"readOnly\":true}";
    const rpc_json_span_t span = {schema, schema + sizeof(schema) - 1u};
    return json_encoder_write_raw_span(context, encoder, &span);
}

const rpc_object_t openfgbl_policy_rpc_object
    __attribute__((used, section(".rodata.rpc_object"))) = {
        .name = "OpenFgblPolicy",
        .name_length = sizeof("OpenFgblPolicy") - 1u,
        .dataitem_var_id = RPC_OBJECT_NO_DATAITEM,
        .is_available = openfgbl_available,
        .write_value = openfgbl_write_policy,
        .write_schema = openfgbl_write_policy_schema,
    };

void __attribute__((section(".text.0.main")))
start(void)
{
    /* Payload linker entry; rpc_object registration uses the descriptor. */
}
