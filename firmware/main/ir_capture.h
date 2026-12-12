#pragma once

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

/** Start the IR capture front end (see docs/CAPTURE_FORMAT.md for the output). */
esp_err_t ir_capture_start(void);

#ifdef __cplusplus
}
#endif
