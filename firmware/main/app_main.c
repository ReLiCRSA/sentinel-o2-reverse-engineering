#include "esp_err.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"

#include "ir_capture.h"

/*
 * Capture app entry point. Monitor only: this build contains no transmit code.
 * The loopback transmitter lives in ../selftest and is a separate build target.
 */
static const char *TAG = "ir_capture_app";

void app_main(void)
{
    ESP_ERROR_CHECK(ir_capture_start());
    ESP_LOGI(TAG, "capture running — commands: help");
    while (1) {
        vTaskDelay(pdMS_TO_TICKS(10000));
    }
}
