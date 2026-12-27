.syntax unified
.thumb
.section .rodata
.balign 4

.global gui_page_requests, gui_clinical_requests
.type gui_page_requests,%object
gui_page_requests:
    .word 0
.size gui_page_requests,4
.type gui_clinical_requests,%object
gui_clinical_requests:
    .word 0
.size gui_clinical_requests,4
