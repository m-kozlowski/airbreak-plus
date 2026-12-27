#ifndef THERAPY_SCREEN_H
#define THERAPY_SCREEN_H

enum therapy_screen_choice {
    THERAPY_AUTO, THERAPY_SIMPLE, THERAPY_BAR,
    THERAPY_AUTO_GRAPH, THERAPY_SIMPLE_GRAPH, THERAPY_BAR_GRAPH,
    THERAPY_SCREEN_CHOICE_COUNT
};

unsigned therapy_screen_get_choice(void);

/* Gauge, pressure bar and the two live data pages. */
static inline int is_therapy_page(unsigned page)
{
#if defined(CDX_VER_0204) || defined(CDX_VER_0205)
    return page >= 9 && page <= 12;
#else
    return page >= 8 && page <= 11;
#endif
}

static inline int therapy_screen_has_graph(unsigned choice)
{
    return choice == THERAPY_BAR_GRAPH || choice == THERAPY_AUTO_GRAPH ||
           choice == THERAPY_SIMPLE_GRAPH;
}

#endif
