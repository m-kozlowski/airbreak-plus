// Air11 APPX 8.0.1 native function addresses.

#define NSTUB(addr, name) \
	.global name; \
	.type name, %function; \
	.thumb_set name, addr

.text

// Skip the native caller's r4 setup.
NSTUB(0x0806E7E0, DataItem_get_var_id_virtual)
NSTUB(0x080683F6, DataItem_read_bytes_by_id)
NSTUB(0x08068118, DataItem_read_value_by_id)
NSTUB(0x08067F8E, DataItem_write_raw_by_id)
NSTUB(0x0806848E, DataItem_write_text_notify_by_id)
NSTUB(0x0812C502, memset)
NSTUB(0x08061370, heap_alloc)
NSTUB(0x08066424, GuiScroller_ctor)
NSTUB(0x08143BE0, rpc_profile_json_formatter_registry_ctor)
NSTUB(0x08144296, rpc_profile_json_formatter_registration_ctor)
NSTUB(0x08143C30, json_encoder_write_raw_span)
NSTUB(0x080CE4B8, upgrade_command_executor_set_result)
NSTUB(0x080CE394, upgrade_command_executor_reset)
NSTUB(0x080CE4BE, upgrade_command_executor_notify_result)
NSTUB(0x080CE454, upgrade_command_executor_report_status)
NSTUB(0x080DB85C, upgrade_state_apply_file_reported)
NSTUB(0x080DB820, upgrade_state_apply_file_enter)
NSTUB(0x0806E942, GuiPaint_DrawLocalizedTextById)
NSTUB(0x0806E8FE, GuiPaint_DrawStringInRect)
NSTUB(0x08060BB0, gui_localized_text_font_slot_for_id)
NSTUB(0x0807DA5A, datetime_current_local_milliseconds_of_day)
NSTUB(0x0806196A, user_interface_root_widget_ctor)
NSTUB(0x08061A54, user_interface_root_widget_status_blink_timer_callback_adjustor)
NSTUB(0x0806C2FC, thunk_gui_timer_handle_reschedule_with_optional_delay)
NSTUB(0x08061238, gui_owned_object_invalidate)
