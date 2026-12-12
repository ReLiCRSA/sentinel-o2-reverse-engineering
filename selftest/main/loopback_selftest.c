/*
 * SELFTEST/ — LOOPBACK TRANSMITTER SELF-TEST (IR OUTPUT).
 *
 * AGENTS.md rule 2: this is the ONLY transmit code in the repository. It exists
 * solely to loopback through our own decoder (PLAN.md §10 acceptance): it emits
 * known UART-8N1 frames on an IR LED (38 kHz carrier via RMT) while the same board
 * captures with the identical edge-mode measurement path used by ../firmware.
 * It is NOT a receiver build and NOT dive equipment; the operational listener is
 * ../firmware. Never dive with this build flashed.
 *
 * What it proves (PLAN.md §10 "loopback proof"):
 *   - bit time and polarity recovered from a *known* transmission match exactly;
 *   - payloads byte-for-byte equal what was sent (CRC-8 0x07 verifies too);
 *   - the capture file it prints is a legal docs/CAPTURE_FORMAT.md file: every
 *     selftest line is a comment ('#'), so tools parse it unchanged.
 *
 * Wiring (bench): IR LED anode -> GPIO4 (CONFIG_IR_TX_GPIO) through a ~150-220 Ω
 * series resistor, cathode -> GND. IR receiver (VS1838B/TSOP4838) OUT -> GPIO27,
 * VCC -> 3V3. Keep the LED ~20-30 cm from the receiver (too close saturates the
 * AGC — docs/PLAN.md §6).
 *
 * Output lines (all comments, so the serial log is a legal capture file):
 *   # SELFTEST,...              identity + parameters
 *   # TXn,<t_us>,<bit_us>,<nruns>,<11 payload bytes hex>
 *                               ground truth of every transmitted frame
 *   # F,<seq>,<t0>,<t1>,<n>,<durations>   captured frames (comment-prefixed;
 *                               tools read them once the leading '# ' is stripped)
 *   # HB,<t_ms>,<edges>,<tx_frames>       heartbeat
 */
#include <stdio.h>
#include <stdint.h>
#include <stdbool.h>
#include <inttypes.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/rmt_tx.h"
#include "driver/rmt_encoder.h"
#include "driver/gpio.h"
#include "esp_timer.h"
#include "esp_err.h"

#ifndef CONFIG_IR_TX_GPIO
#define CONFIG_IR_TX_GPIO 4
#endif
#ifndef CONFIG_IR_CARRIER_HZ
#define CONFIG_IR_CARRIER_HZ 38000
#endif
#ifndef CONFIG_IR_BIT_US
#define CONFIG_IR_BIT_US 417
#endif
#ifndef CONFIG_IR_TX_GAP_MS
#define CONFIG_IR_TX_GAP_MS 80
#endif

#define IR_RX_GPIO   27            /* same as the receiver build default */
#define TX_PAYLOAD_LEN 11          /* same straw-man shape as tools/synth.py */
#define TX_CELL_BASE 100           /* 10.0 mV in 0.1 mV counts */
#define TX_BATT 78                 /* 7.8 V */
#define TX_ID 0xA5
#define MAX_RUNS 128               /* merged UART runs per frame: worst case 55 */

#if CONFIG_IR_TX_GPIO == IR_RX_GPIO
#error "IR_TX_GPIO must differ from the capture RX GPIO (27)"
#endif

/* ------------------------------------------------------------------ */
/* capture path — identical convention to firmware/main/ir_capture.c:
   positive duration = MARK = carrier present = receiver line LOW        */
/* ------------------------------------------------------------------ */
static volatile int32_t s_d[MAX_RUNS];
static volatile int s_n;
static volatile int s_prev_level = -1;
static volatile int64_t s_prev_us;
static int64_t s_frame_start_us;
static volatile bool s_capture_enabled;
static uint32_t s_rx_seq, s_edge_count;

static void rx_isr(void *arg)
{
    (void)arg;
    if (!s_capture_enabled) {
        return;
    }
    int64_t t = esp_timer_get_time();
    int lvl = gpio_get_level(IR_RX_GPIO);

    s_edge_count++;

    if (s_prev_level < 0) {
        s_prev_us = t;
        s_prev_level = lvl;
        return;
    }

    int64_t gap = t - s_prev_us;
    if (gap > 10000 && s_n > 0) {
        /* long SPACE closes the frame: print it as a comment line */
        static int32_t local[MAX_RUNS];
        int n = s_n;
        memcpy(local, (const void *)s_d, n * sizeof(int32_t));
        printf("# F,%" PRIu32 ",%" PRId64 ",%" PRId64 ",%d", s_rx_seq++,
               s_frame_start_us, t, n);
        for (int i = 0; i < n; i++) {
            printf(",%" PRId32, local[i]);
        }
        printf("\n");
        s_n = 0;
    }

    if (lvl == 0) {                        /* MARK */
        if (s_n == 0) {
            s_frame_start_us = s_prev_us;
        }
        if (s_n < MAX_RUNS) {
            s_d[s_n++] = (int32_t)gap;
        }
    } else {                               /* SPACE */
        if (s_n > 0) {
            if (s_d[s_n - 1] < 0) {
                s_d[s_n - 1] -= (int32_t)gap;
            } else if (s_n < MAX_RUNS) {
                s_d[s_n++] = -(int32_t)gap;
            }
        }
    }

    s_prev_us = t;
    s_prev_level = lvl;
}

/* ------------------------------------------------------------------ */
/* payload + UART-8N1 merged bit stream (matches tools/synth.py)        */
/* ------------------------------------------------------------------ */
static uint8_t crc8(const uint8_t *data, int len, uint8_t poly, uint8_t init)
{
    uint8_t crc = init;
    for (int i = 0; i < len; i++) {
        crc ^= data[i];
        for (int b = 0; b < 8; b++) {
            crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ poly) : (uint8_t)(crc << 1);
        }
    }
    return crc;
}

static void build_payload(uint32_t tick, uint8_t out[TX_PAYLOAD_LEN])
{
    /* cells rise 10 counts (1.0 mV) per second: pairing-visible differential motion */
    int cell = (int)(TX_CELL_BASE + tick / 1000);
    out[0] = TX_ID;
    for (int i = 0; i < 3; i++) {
        int v = cell + 4 * i;
        out[1 + 2 * i] = (uint8_t)((v >> 8) & 0xFF);
        out[2 + 2 * i] = (uint8_t)(v & 0xFF);
    }
    out[7] = TX_BATT;
    out[8] = 0x00;                        /* flags */
    out[9] = (uint8_t)(tick & 0xFF);      /* seq */
    out[10] = crc8(out, 10, 0x07, 0x00);
}

/* merged runs of the 8N1 bit stream: consecutive equal-level bits become one run,
   exactly like a capture (which only sees edges). level: 1 = pin high = carrier
   modulated ON (MARK), 0 = pin low = dark (SPACE). */
static int g_levels[MAX_RUNS], g_durs[MAX_RUNS], g_nruns;

static void encode_bits(const uint8_t payload[TX_PAYLOAD_LEN])
{
    int bits[TX_PAYLOAD_LEN * 10 + 20];
    int nb = 0;
    for (int i = 0; i < 20; i++) {
        bits[nb++] = 1;                   /* idle line high */
    }
    for (int p = 0; p < TX_PAYLOAD_LEN; p++) {
        bits[nb++] = 0;                   /* start bit = MARK = carrier ON */
        for (int b = 0; b < 8; b++) {
            bits[nb++] = (payload[p] >> b) & 1;   /* LSB first */
        }
        bits[nb++] = 1;                   /* stop bit = SPACE = dark */
    }
    g_nruns = 0;
    for (int i = 0; i < nb; i++) {
        if (g_nruns > 0 && g_levels[g_nruns - 1] == bits[i]) {
            g_durs[g_nruns - 1]++;
        } else {
            g_levels[g_nruns] = bits[i];
            g_durs[g_nruns] = 1;
            g_nruns++;
        }
    }
    /* drop the leading idle run: the frame record starts at its first MARK */
    int start = 0;
    while (start < g_nruns && g_levels[start] == 1) {
        start++;
    }
    int out = 0;
    for (int i = start; i < g_nruns; i++) {
        g_levels[out] = g_levels[i];
        g_durs[out] = g_durs[i];
        out++;
    }
    g_nruns = out;
}

/* ------------------------------------------------------------------ */
/* RMT simple-encoder callback: emit merged runs as symbol pairs.
   Each run's duration is split across duration0/duration1 (same level —
   the split is invisible to the receiver: no edge between equal levels),
   because one 16-bit duration field cannot hold a 26-bit merged run.   */
/* ------------------------------------------------------------------ */
static int32_t s_bit_us;

static size_t encode_cb(const void *data, size_t data_size, size_t symbols_written,
                        size_t symbols_free, rmt_symbol_word_t *symbols, bool *done,
                        void *arg)
{
    (void)data;
    (void)data_size;
    (void)arg;
    size_t written = 0;
    for (int i = (int)symbols_written; i < g_nruns && written < symbols_free; i++, written += 2) {
        uint32_t us = (uint32_t)g_durs[i] * (uint32_t)s_bit_us;
        symbols[written].duration0 = (uint16_t)(us / 2);
        symbols[written].level0 = (uint8_t)g_levels[i];
        symbols[written].duration1 = (uint16_t)(us - us / 2);
        symbols[written].level1 = (uint8_t)g_levels[i];
    }
    *done = true;
    return written;
}

/* ------------------------------------------------------------------ */
/* main                                                                  */
/* ------------------------------------------------------------------ */
void app_main(void)
{
    printf("\n");
    printf("!!! SELFTEST LOOPBACK TRANSMITTER — IR LED on GPIO%d, 38 kHz class !!!\n",
           CONFIG_IR_TX_GPIO);
    printf("!!! Monitor-only rule (AGENTS.md 2): this build TRANSMITS. Bench self-test\n");
    printf("!!! target only — never the dive/receiver build (that is ../firmware).\n");
    printf("# SELFTEST,loopback,tx_gpio=%d,rx_gpio=%d,carrier_hz=%d,bit_us=%d,"
           "gap_ms=%d,payload=11B,crc8=0x07,id=%02X\n",
           CONFIG_IR_TX_GPIO, IR_RX_GPIO, CONFIG_IR_CARRIER_HZ, CONFIG_IR_BIT_US,
           CONFIG_IR_TX_GAP_MS, TX_ID);

    /* --- RMT TX with carrier modulation (carrier modulated onto pin-high) --- */
    rmt_tx_channel_config_t tx_cfg = {
        .gpio_num = CONFIG_IR_TX_GPIO,
        .clk_src = RMT_CLK_SRC_APB,
        .resolution_hz = 1000000,         /* 1 us ticks */
        .mem_block_symbols = 64,
        .trans_queue_depth = 4,
    };
    rmt_channel_handle_t tx_ch = NULL;
    ESP_ERROR_CHECK(rmt_new_tx_channel(&tx_cfg, &tx_ch));

    rmt_carrier_config_t carrier = {
        .frequency_hz = CONFIG_IR_CARRIER_HZ,
        .flags.polarity_active_low = false,
    };
    ESP_ERROR_CHECK(rmt_apply_carrier(tx_ch, &carrier));
    ESP_ERROR_CHECK(rmt_enable(tx_ch));

    rmt_simple_encoder_config_t sec = { .callback = encode_cb };
    rmt_encoder_handle_t enc = NULL;
    ESP_ERROR_CHECK(rmt_new_simple_encoder(&sec, &enc));

    s_bit_us = CONFIG_IR_BIT_US;

    /* --- capture path on the same board --- */
    gpio_config_t rx_io = {
        .pin_bit_mask = 1ULL << IR_RX_GPIO,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_ANYEDGE,
    };
    ESP_ERROR_CHECK(gpio_config(&rx_io));
    ESP_ERROR_CHECK(gpio_install_isr_service(0));
    ESP_ERROR_CHECK(gpio_isr_handler_add(IR_RX_GPIO, rx_isr, NULL));
    s_capture_enabled = true;

    uint32_t tick = 0;
    uint32_t tx_frames = 0;
    int64_t t_last_hb = esp_timer_get_time();

    while (true) {
        uint8_t payload[TX_PAYLOAD_LEN];
        build_payload(tick, payload);
        encode_bits(payload);

        int64_t t_tx = esp_timer_get_time();
        rmt_transmit_config_t tc = { .loop_count = 0 };
        ESP_ERROR_CHECK(rmt_transmit(tx_ch, enc, payload, sizeof(payload), &tc));
        rmt_tx_wait_all_done(tx_ch, -1);

        printf("# TX%" PRIu32 ",%" PRId64 ",%d,%d", tx_frames++, t_tx,
               (int)s_bit_us, g_nruns);
        for (int i = 0; i < TX_PAYLOAD_LEN; i++) {
            printf(",%02X", payload[i]);
        }
        printf("\n");

        tick += 1000;                     /* cells: +10 counts per frame */
        vTaskDelay(pdMS_TO_TICKS(CONFIG_IR_TX_GAP_MS));

        if (esp_timer_get_time() - t_last_hb > 10000000) {
            t_last_hb = esp_timer_get_time();
            printf("# HB,%" PRId64 ",%u,%" PRIu32 "\n",
                   t_last_hb / 1000, (unsigned)s_edge_count, tx_frames);
            if (tx_frames >= 60) {
                printf("# SELFTEST,done,tx_frames=%" PRIu32 " — reflash ../firmware "
                       "for the listener build\n", tx_frames);
                s_capture_enabled = false;
            }
        }
    }
}
