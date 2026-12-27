/* The GUI runs the page timer first and passes its result to the clinical timer. */
typedef int (*request_t)(void);

extern const request_t *const gui_page_requests;
extern const request_t *const gui_clinical_requests;
extern int gui_inactivity_filter(void *timer, int event);

enum { ACTIVITY = 12 };

static int filter(void *timer, int event, const request_t *requests)
{
    for (; *requests; ++requests) {
        if ((*requests)()) {
            /* Restart this timer without forwarding synthetic activity to the next. */
            gui_inactivity_filter(timer, ACTIVITY);
            return event;
        }
    }
    return gui_inactivity_filter(timer, event);
}

int gui_page_inactivity(void *timer, int event)
{
    return filter(timer, event, gui_page_requests);
}

int gui_clinical_inactivity(void *timer, int event)
{
    return filter(timer, event, gui_clinical_requests);
}
