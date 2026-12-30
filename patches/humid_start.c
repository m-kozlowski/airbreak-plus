/* Limit heated-tube warm-up to the humidity the water chamber can supply.
 *
 * The stock climate controller drives the tube toward HTS as soon as therapy
 * starts, long before the plate has heated the water, so early air is warm and
 * dry. While the plate warms, cap the tube setpoint where the estimated moisture
 * the chamber adds (humidity_model.h) gives the target RH, and let the stock
 * model aim above HTS, so the plate gets extra power and the water warms
 * sooner: the further the cap is below HTS, the more. The cap is never below
 * the Min Tube setting (at least 16 degC, the lowest tube setting).
 *
 * The cap ends once it reaches HTS or the warm-up time limit expires. A plate
 * that rises only slowly is still heating the water, so the cap keeps
 * following it rather than ending early. If a cap was applied, the stock model
 * keeps aiming for HTS until the measured tube is within a degree of it, so the
 * plate does not cool when the tube is released. Without a cap the reference
 * stays stock.
 */
#include "s10_vars.h"
#include "humidity_model.h"

typedef unsigned char u8;
typedef float (*getf_t)(void *);
typedef int (*geti_t)(void *);

struct obj {
    void *const *vptr;
};

enum {
    INPUT_SLOTS = 18,
    INPUT_HUMIDIFIER_ACTIVE = 0x20 / 4,
    INPUT_TUBE_HEAT_ENABLED = 0x24 / 4,
    INPUT_CLIMATE_MODE = 0x34 / 4,
    INPUT_TARGET_RH = 0x44 / 4,
    SENSOR_PLATE = 0x0c / 4,
    SENSOR_AMBIENT_T = 0x10 / 4,
    SENSOR_AMBIENT_RH = 0x14 / 4,
    /* The climate controller stores its sensors at +0x14 and inputs at +0x28. */
    SENSORS_TO_INPUTS = 0x14,
    /* The tube's PI controller sits at +0x4c of the climate controller, which
     * is 0x24 above its inputs; its integral term (a float) is at +0x10. The
     * patcher checks this layout for each version. */
    INPUTS_TO_TUBE_PI_INTEGRAL = 0x24 + 0x10,
    CLIMATE_MODE_AUTO = 1,
    SAMPLE_MS = 60000,
    IDLE_MS = 60000,
    MAX_MINUTES = 60,
    HANDOFF_MS = 300000,
    STATE_MAGIC = 0x50555754,
};

/* The highest temperature the stock humidity model is asked to aim for, degC:
 * the stock Manual reference for the highest humidity level with a heated tube.
 * While capping, the model aims as far above HTS as the cap is below it, up to
 * this; the stock plate limit (about 63-68 degC) still applies.
 */
#define WARMUP_REFERENCE 37.0f
/* The plate and tube heaters share one power budget (about 97%), so extra plate
 * power can leave the tube too little to follow the rising cap. The extra
 * fades out as the tube falls behind the cap: all of it up to BOOST_LAG - 1
 * degC behind, none from BOOST_LAG on. It fades instead of switching because a
 * switch made the plate power flip between about 45 % and 80 %.
 */
#define BOOST_LAG 1.5f
/* How close the measured tube must get to HTS before the stock reference
 * temperature takes over again, degC.
 */
#define HANDOFF_MARGIN 1.0f
/* How far the setpoint must be above the measured tube, degC, before a
 * negative PI integral is cleared (see start()).
 */
#define PI_RESET_GAP 0.5f

/* Cloning the inputs vtable lets both hooks find this state from their own
 * object without reserving a writable global.
 *
 * The block is allocated once and never freed on purpose. In the 0401 image the
 * climate controller (constructor at 0x080EBD24, sensors at +0x14, inputs at
 * +0x28) has one caller, the wrapper constructor at 0x080EBE6C, whose only
 * caller is a static initializer that registers the destructor with
 * __cxa_atexit. It is a boot-time singleton that is never rebuilt per therapy
 * session, so this is one allocation per power-up, not one per session. A new
 * session is told apart by the timers in the state (see start()). */
struct state {
    void *methods[INPUT_SLOTS];
    unsigned magic;
    unsigned seen[3];
    unsigned sample[3];
    /* Words, not bytes: Thumb has short loads for them at these offsets. */
    unsigned minutes;
    unsigned done;
    unsigned capping;
    /* A cap was applied in this session; only then does the hand-off hold. */
    unsigned capped;
    /* The tube setting and target RH last seen; a change restarts the check. */
    float setpoints;
    struct humidity_coeffs coeffs;
    /* The reference temperature the humidity model is given while capping or
     * in the hand-off, degC: HTS plus the boost, or HTS in the hand-off.
     */
    float reference;
};

extern void *malloc(unsigned size);
extern void millisecond_timer_init(void *timer, unsigned elapsed);
extern int millisecond_timer_expired(void *timer, unsigned ms);
extern float climate_tube_setpoint_get(struct obj *inputs);
extern float climate_reference_temperature_get(struct obj *sensors);
extern void *const climate_inputs_vtable[];
extern const unsigned short humid_start_min_tube_c;
extern int variable_get_by_id(int var_id);

static float call_f(struct obj *o, int slot) { return ((getf_t)o->vptr[slot])(o); }
static int call_i(struct obj *o, int slot) { return ((geti_t)o->vptr[slot])(o); }

/* Starts a warm-up check. A changed setpoint keeps capped, so a tube that was
 * already held back still gets the hand-off if the new check ends at once.
 */
static void restart(struct state *s, int session)
{
    s->done = 0;
    if (session)
        s->capped = 0;
    s->minutes = 0;
    humidity_coeffs_read(&s->coeffs);
    millisecond_timer_init(s->sample, 0);
}

/* Ends warm-up. The sample timer is free from here on and times the hand-off,
 * which starts on this call if a cap was applied.
 */
static void finish(struct state *s)
{
    s->done = 1;
    s->capping = s->capped;
    millisecond_timer_init(s->sample, 0);
}

/* inputs->vptr is the stock vtable or the block installed here. Anything else
 * would fail the magic check, which only reads the word after the slots.
 */
static struct state *state_of(struct obj *inputs, int create)
{
    struct state *s = (struct state *)inputs->vptr;
    if (inputs->vptr != climate_inputs_vtable)
        return s->magic == STATE_MAGIC ? s : 0;
    if (!create || !(s = malloc(sizeof(*s))))
        return 0;
    for (unsigned i = 0; i < INPUT_SLOTS; ++i)
        s->methods[i] = climate_inputs_vtable[i];
    s->magic = STATE_MAGIC;
    inputs->vptr = (void *const *)s->methods;
    return s;
}

/* Humidifier active, Auto climate and tube heat on; the climate selector
 * alone does not distinguish Tube Temp Off.
 */
static int applies(struct obj *inputs)
{
    return call_i(inputs, INPUT_HUMIDIFIER_ACTIVE) &&
           call_i(inputs, INPUT_TUBE_HEAT_ENABLED) &&
           call_i(inputs, INPUT_CLIMATE_MODE) == CLIMATE_MODE_AUTO;
}

/* The stock tube PI winds its integral down while the setpoint is below the
 * tube (down to -1/0.06, about -17, at the floor), five times faster than it
 * recovers once the setpoint rises above the tube again: after a low setpoint
 * the heater stayed at 0 % for 1 to 3 minutes (live log, 2026-12-20). While the
 * tube is capped or handed off, a negative integral is cleared once the
 * setpoint returned is clearly above the tube, so the heater starts at once.
 * Otherwise the tube PI is left as stock. The patcher checks the layout.
 */
static void clear_pi(struct obj *inputs, float set, int tube)
{
    float *integral = (float *)((u8 *)inputs + INPUTS_TO_TUBE_PI_INTEGRAL);
    if (*integral < 0.0f && set * 10.0f > tube + 10.0f * PI_RESET_GAP)
        *integral = 0.0f;
}

/* Replaces the climate inputs' tube-setpoint getter (HTS, degC). */
float start(struct obj *inputs)
{
    float set = climate_tube_setpoint_get(inputs);
    /* A new state starts a session; its timers are not set yet. */
    int fresh = inputs->vptr == climate_inputs_vtable;
    struct state *s = state_of(inputs, 1);
    if (!s)
        return set;
    struct obj *sensors = (struct obj *)((u8 *)inputs - SENSORS_TO_INPUTS);
    float plate = call_f(sensors, SENSOR_PLATE);
    /* The tube controller only asks during therapy; a long gap starts a session.
     * A changed tube setting or target RH checks again whether the tube needs
     * holding back, which ends at once if the water is already warm enough.
     */
    /* The tube setting steps by whole degrees and the target RH is above 0 and
     * at most 1, so their sum is different for every pair.
     */
    float target_rh = call_f(inputs, INPUT_TARGET_RH);
    int tube = variable_get_by_id(VAR_ID_HTT);
    int session = fresh || millisecond_timer_expired(s->seen, IDLE_MS);
    if (session || set + target_rh != s->setpoints)
        restart(s, session);
    s->setpoints = set + target_rh;
    millisecond_timer_init(s->seen, 0);
    /* After a capped warm-up the reference stays at HTS until the tube has
     * caught up. A warm-up that never capped leaves the reference stock.
     */
    s->capping = s->done && s->capped &&
                 tube < set * 10.0f - 10.0f * HANDOFF_MARGIN &&
                 !millisecond_timer_expired(s->sample, HANDOFF_MS);
    s->reference = set;
    if (!applies(inputs))
        return set;
    if (s->done)
        goto out;

    float ambient = call_f(sensors, SENSOR_AMBIENT_T);
    if (millisecond_timer_expired(s->sample, SAMPLE_MS)) {
        millisecond_timer_init(s->sample, 0);
        if (++s->minutes >= MAX_MINUTES) {
            finish(s);
            goto out;
        }
    }

    float outlet = humidity_outlet(&s->coeffs, plate, ambient,
                                   call_f(sensors, SENSOR_AMBIENT_RH),
                                   variable_get_by_id(VAR_ID_PPA) * 0.01f,
                                   variable_get_by_id(VAR_ID_AFL) * 0.01f,
                                   HUMIDITY_PLATE_COUPLING);
    /* Without a usable estimate (a sensor reading NaN) the tube behaves as stock
     * instead of waiting at the floor.
     */
    if (!(outlet >= 0.0f)) {
        finish(s);
        goto out;
    }
    /* The floor is the Min Tube setting (16..30, checked by the patcher), not
     * the ambient reading: the sensor sits in the warm case, and a floor above
     * the tube would keep it heating. The tube heats to the floor at once and
     * stays there until the estimated moisture allows more. A floor at or above
     * the tube setting leaves nothing to search for, which ends warm-up below.
     */
    float limit = humidity_model_temperature(outlet, target_rh,
                                             (float)humid_start_min_tube_c, set);
    if (limit + 0.01f >= set) {
        finish(s);
        goto out;
    }
    float boost = WARMUP_REFERENCE - set;
    if (set - limit < boost)
        boost = set - limit;
    float share = BOOST_LAG - (limit - tube * 0.1f);
    if (share < 1.0f)
        boost = share > 0.0f ? boost * share : 0.0f;
    s->reference = set + boost;
    s->capping = 1;
    s->capped = 1;
    set = limit;
out:
    if (s->capping)
        clear_pi(inputs, set, tube);
    return set;
}

/* Replaces the sensors' humidity-model reference temperature. */
float humid_start_reference(struct obj *sensors)
{
    struct obj *inputs = (struct obj *)((u8 *)sensors + SENSORS_TO_INPUTS);
    struct state *s = state_of(inputs, 0);
    if (s && s->capping && applies(inputs))
        return s->reference;
    return climate_reference_temperature_get(sensors);
}
