#ifndef AS11_FGBL_SERVICE_INFO_H
#define AS11_FGBL_SERVICE_INFO_H

/* Public metadata for the two diagnostic replies in protocol v2. */
#define SERVICE_INFO_SIZE 19u
#define SERVICE_SECURITY_FLAGS_SIZE 4u
#define SERVICE_PUBLIC_KEY_SHA256_SIZE 32u
#define SERVICE_SECURITY_UNKNOWN 0xFFu
#define SERVICE_OTA0006_SIGNATURE_NOT_REQUIRED 0u
#define SERVICE_OTA0006_SIGNATURE_REQUIRED 1u
#define SERVICE_OTA0006_UNSUPPORTED 2u

struct fgbl_service_profile {
    unsigned char bid[16];
};

static const struct fgbl_service_profile fgbl_info_1_1_0 = {"1.1.0.736edbdfd"};
static const struct fgbl_service_profile fgbl_info_2_1_0 = {"2.1.0.8046cc2bd"};

static inline void service_encode_info(
    unsigned char info[SERVICE_INFO_SIZE], const struct fgbl_service_profile *profile)
{
    unsigned int i;

    info[0] = 0u;
    info[1] = 10u;
    info[2] = 0u;
    for (i = 0; i != sizeof(profile->bid); ++i) {
        info[3 + i] = profile->bid[i];
    }
}

/* The public key can vary between images with the same BID. */
static inline unsigned int service_encode_security_info(
    unsigned char *info, unsigned int capacity, unsigned char security_enabled,
    unsigned char fgbl_secure, unsigned char boot_signatures_enforced,
    unsigned char ota0006_signature_policy,
    const unsigned char *public_key_sha256)
{
    unsigned int length = SERVICE_SECURITY_FLAGS_SIZE;
    unsigned int i;

    if (public_key_sha256) {
        length += SERVICE_PUBLIC_KEY_SHA256_SIZE;
    }
    if (capacity < length) {
        return 0u;
    }
    info[0] = security_enabled;
    info[1] = fgbl_secure;
    info[2] = boot_signatures_enforced;
    info[3] = ota0006_signature_policy;
    for (i = SERVICE_SECURITY_FLAGS_SIZE; i < length; ++i) {
        info[i] = public_key_sha256[i - SERVICE_SECURITY_FLAGS_SIZE];
    }
    return length;
}

#endif
