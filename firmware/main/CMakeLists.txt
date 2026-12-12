idf_component_register(
    SRCS "app_main.c" "ir_capture.c"
    INCLUDE_DIRS "."
    PRIV_REQUIRES esp_driver_rmt esp_driver_gpio esp_timer
)
