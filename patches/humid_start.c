/* Limit heated-tube warm-up to the humidity the water chamber can supply.
 *
 * The stock climate controller drives the tube toward HTS as soon as therapy
 * starts, long before the plate has heated the water, so early air is warm and
 * dry. While the plate warms, cap the tube setpoint where the estimated moisture
 * the chamber adds (humidity_model.h) gives the target RH, and let the stock
 * model aim for WARMUP_REFERENCE so the plate heats at full power and the water
 * warms sooner. The cap is never below the Min Tube setting (at least 16 degC,
 * the lowest tube setting).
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
    INPUT_TUBE_PRESENT = 0x1c / 4,
    INPUT_HUMIDIFIER_ACTIVE = 0x20 / 4,
    INPUT_CLIMATE_MODE = 0x34 / 4,
    INPUT_TARGET_RH = 0x44 / 4,
    SENSOR_PLATE = 0x0c / 4,
    SENSOR_AMBIENT_T = 0x10 / 4,
    SENSOR_AMBIENT_RH = 0x14 / 4,
    /* The climate controller stores its sensors at +0x14 and inputs at +0x28. */
    SENSORS_TO_INPUTS = 0x14,
    CLIMATE_MODE_AUTO = 1,
    SAMPLE_MS = 60000,
    IDLE_MS = 60000,
    MAX_MINUTES = 60,
    HANDOFF_MS = 300000,
    STATE_MAGIC = 0x50555754,
};

/* The temperature the stock humidity model aims for while the tube is capped
 * and keeping up with the cap, degC: the stock Manual reference for the
 * highest humidity level with a heated tube. Above every tube setting, so the
 * model asks for full heater power; the stock plate limit (about 63-68 degC)
 * still applies. After warm-up the model aims for HTS during the hand-off, then
 * stock.
 */
#define WARMUP_REFERENCE 37.0f
/* How far the measured tube may fall below the cap before the boost stops,
 * degC. The plate and tube heaters share one power budget (about 97%), so a
 * plate at full power can leave the tube too little to follow the rising cap.
 * While the tube is further behind, the model aims for HTS instead, so the
 * plate asks for less and the tube gets the power to catch up.
 */
#define BOOST_LAG 1.0f
/* How close the measured tube must get to HTS before the stock reference
 * temperature takes over again, degC.
 */
#define HANDOFF_MARGIN 1.0f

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

/* Matches the stock reference-temperature branch that returns the measured
 * tube temperature: a heated tube in Auto climate control.
 */
static int auto_with_tube(struct obj *inputs)
{
    return call_i(inputs, INPUT_TUBE_PRESENT) &&
           call_i(inputs, INPUT_CLIMATE_MODE) == CLIMATE_MODE_AUTO;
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
    if (s->done || !call_i(inputs, INPUT_HUMIDIFIER_ACTIVE) ||
            !auto_with_tube(inputs))
        return set;

    float ambient = call_f(sensors, SENSOR_AMBIENT_T);
    if (millisecond_timer_expired(s->sample, SAMPLE_MS)) {
        millisecond_timer_init(s->sample, 0);
        if (++s->minutes >= MAX_MINUTES) {
            finish(s);
            return set;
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
        return set;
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
        return set;
    }
    /* 2 boosts the plate; 1 (also the hand-off) aims for HTS, here because
     * the tube lags the cap and needs the power to catch up.
     */
    s->capping = 2 - (tube < limit * 10.0f - 10.0f * BOOST_LAG);
    s->capped = 1;
    return limit;
}

/* Replaces the sensors' humidity-model reference temperature. */
float humid_start_reference(struct obj *sensors)
{
    struct obj *inputs = (struct obj *)((u8 *)sensors + SENSORS_TO_INPUTS);
    struct state *s = state_of(inputs, 0);
    if (s && s->capping && auto_with_tube(inputs))
        return s->capping == 2 ? WARMUP_REFERENCE : climate_tube_setpoint_get(inputs);
    return climate_reference_temperature_get(sensors);
}
