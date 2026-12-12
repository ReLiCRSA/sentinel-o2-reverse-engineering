/*
 * sentinel_ir_selftest — LOOPBACK SELF-TEST TRANSMITTER.
 *
 * *** WARNING: this build TRANSMITS INFRARED. ***
 *
 * Per AGENTS.md rule 2 this is a deliberately separate build target from the
 * monitor/receiver firmware in ../firmware, which contains no transmit code.
 * Its only permitted purpose is transmitting to OUR OWN receiver on the same
 * bench to prove the capture and decode chain end to end (docs/PLAN.md §10,
 * loopback proof). It must never be pointed at, wired near, or powered up
 * beside a rebreather sending unit or handset while they are operating.
 *
 * What it emits: UART-8N1-style mark/space frames at a configurable bit time,
 * a synthetic payload (sender id, three 16-bit cell fields, battery, flags,
 * sequence counter, CRC-8), through an external 38 kHz IR LED driver stage.
 *
 * Wiring: RMT TX GPIO -> IR LED driver (transistor + IR LED). RMT symbol level
 * 0 = line low = MARK = LED conducting, which matches the active-low TSOP
 * convention used by the capture firmware and tools/synth.py.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <string.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/rmt_tx.h"
#include "driver/rmt_encoder.h"
#include "esp_err.h"

#ifndef CONFIG_ST_TX_GPIO
#define CONFIG_ST_TX_GPIO 18
#endif
#ifndef CONFIG_ST_BIT_US
#define CONFIG_ST_BIT_US 417
#endif
#ifndef CONFIG_ST_GAP_US
#define CONFIG_ST_GAP_US 10000
#endif
#ifndef CONFIG_ST_CARRIER_HZ
#define CONFIG_ST_CARRIER_HZ 38000
#endif

#define FRAME_BYTES 11
#define SYM_CAP     96 /* worst case: ~56 level runs + blip splits, chunked by the encoder */

static rmt_channel_handle_t s_tx_chan;
static rmt_encoder_handle_t s_enc;

/* synthetic sender state — same shape tools/synth.py generates */
static uint8_t  s_id = 0xA5;
static uint16_t s_cell1 = 114, s_cell2 = 116, s_cell3 = 112; /* mV x 10 */
static uint8_t  s_batt10 = 78;                               /* 7.8 V */
static uint8_t  s_flags = 0x00;
static uint8_t  s_seq = 0;

static uint8_t crc8(const uint8_t *d, size_t n, uint8_t poly, uint8_t init)
{
    uint8_t crc = init;
    for (size_t i = 0; i < n; i++) {
        crc ^= d[i];
        for (int b = 0; b < 8; b++) {
            crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ poly) : (uint8_t)(crc << 1);
        }
    }
    return crc;
}

/*
 * Build the symbol list for one frame: a leading idle gap, then 10 UART bits
 * per byte (start 0, eight data bits LSB-first, stop 1), coalesced into
 * same-level runs.
 *
 * MARK = symbol level 0 (line low, LED on), SPACE = level 1 (line high, dark).
 *
 * RMT symbol memory alternates levels (duration0/level0 then duration1/level1),
 * so runs are emitted as alternating pairs and must never place two same-level
 * runs in adjacent slots. Two devices are used, both disclosed:
 *
 * 1. Idle gap (SPACE) before a frame that starts with a MARK: natural
 *    alternation, no trick needed.
 * 2. Two same-level runs meeting (long SPACE runs, or a long MARK run that
 *    ends the frame before trailing idle): split with a 1 us blip of the
 *    opposite level. 1 us is 0.04 of a 38 kHz carrier cycle — far below any IR
 *    receiver's minimum burst (~263 us) and below the capture side's 15 us
 *    glitch gate, so it is invisible to both the TSOP and our own analysis.
 *    Durations above the 15-bit symbol limit are split the same way.
 *
 * A self-test that quietly lies about its own output is worthless, so the blip
 * is documented rather than hidden.
 */
static size_t build_frame(rmt_symbol_word_t *syms, size_t cap,
                          const uint8_t *bytes, size_t nbytes)
{
    /* level 1 = SPACE (idle), level 0 = MARK */
    int bits[1 + FRAME_BYTES * 10];
    size_t nbits = 0;
    bits[nbits++] = 1;
    for (size_t i = 0; i < nbytes; i++) {
        bits[nbits++] = 0;                       /* start bit: MARK */
        for (int b = 0; b < 8; b++) {
            bits[nbits++] = (bytes[i] >> b) & 1;
        }
        bits[nbits++] = 1;                       /* stop bit: SPACE */
    }

    const uint32_t gap = CONFIG_ST_GAP_US > 32767 ? 32767 : (uint32_t)CONFIG_ST_GAP_US;
    const uint32_t MAXD = 32767;

    size_t nsym = 0;
    int last_emitted = -1; /* level written in the last symbol slot */
    size_t i = 0;
    while (i < nbits) {
        int level = bits[i];
        size_t j = i;
        while (j < nbits && bits[j] == level) {
            j++;
        }
        uint32_t dur = (uint32_t)(j - i) * (uint32_t)CONFIG_ST_BIT_US;
        if (i == 0) {
            dur = gap; /* leading idle run */
        }
        if (level != last_emitted) {
            /* alternation is natural for this run */
            while (dur > MAXD) {
                if (nsym + 2 > cap) {
                    return 0;
                }
                syms[nsym].duration0 = MAXD;
                syms[nsym].level0 = (uint8_t)level;
                syms[nsym].duration1 = 1;
                syms[nsym].level1 = (uint8_t)(1 - level);
                nsym++;
                last_emitted = 1 - level;
                dur -= MAXD;
            }
            if (nsym + 1 > cap) {
                return 0;
            }
            syms[nsym].duration0 = dur;
            syms[nsym].level0 = (uint8_t)level;
            syms[nsym].duration1 = 0;
            syms[nsym].level1 = (uint8_t)(1 - level);
            nsym++;
            last_emitted = level;
        } else {
            /* same-level collision: 1 us opposite-level blip opens the run */
            if (nsym + 1 > cap) {
                return 0;
            }
            syms[nsym].duration0 = 1;
            syms[nsym].level0 = (uint8_t)(1 - level);
            syms[nsym].duration1 = dur > MAXD ? MAXD : dur;
            syms[nsym].level1 = (uint8_t)level;
            nsym++;
            last_emitted = level;
            if (dur > MAXD) {
                dur -= MAXD;
                while (dur > 0) {
                    if (nsym + 1 > cap) {
                        return 0;
                    }
                    syms[nsym].duration0 = 1;
                    syms[nsym].level0 = (uint8_t)(1 - level);
                    uint32_t d = dur > MAXD ? MAXD : dur;
                    syms[nsym].duration1 = d;
                    syms[nsym].level1 = (uint8_t)level;
                    nsym++;
                    dur -= d;
                }
            }
        }
        i = j;
    }
    return nsym;
}

void app_main(void)
{
    rmt_tx_channel_config_t tx_cfg = {
        .gpio_num = (gpio_num_t)CONFIG_ST_TX_GPIO,
        .clk_src = RMT_CLK_SRC_DEFAULT,
        .resolution_hz = 1000000,          /* 1 us ticks, same as the capture side */
        .mem_block_symbols = 64,
        .trans_queue_depth = 4,
        .flags = { .init_level = 1 },      /* idle high, like a TSOP idle line */
    };
    ESP_ERROR_CHECK(rmt_new_tx_channel(&tx_cfg, &s_tx_chan));

    rmt_transmit_config_t tc = { .loop_count = 0, .flags = { .eot_level = 1 } };
    /* IDF built-in: writes the symbol array verbatim, chunking large payloads */
    ESP_ERROR_CHECK(rmt_new_copy_encoder(NULL, &s_enc));
    ESP_ERROR_CHECK(rmt_enable(s_tx_chan));

    printf("# SELFTEST,loopback transmitter — IR OUTPUT ACTIVE on GPIO %d\n",
           CONFIG_ST_TX_GPIO);
    printf("# SELFTEST,bit_us=%d,gap_us=%d,carrier_hz_assumed=%d\n",
           CONFIG_ST_BIT_US, CONFIG_ST_GAP_US, CONFIG_ST_CARRIER_HZ);
    printf("# SELFTEST,WARNING: bench only, never operate near a live rebreather\n");

    uint8_t frame[FRAME_BYTES];
    /* double buffer: rmt_transmit is async, never overwrite symbols in flight */
    rmt_symbol_word_t bufs[2][SYM_CAP];
    int cur = 0;

    for (;;) {
        frame[0] = s_id;
        frame[1] = (uint8_t)(s_cell1 >> 8); frame[2] = (uint8_t)(s_cell1 & 0xff);
        frame[3] = (uint8_t)(s_cell2 >> 8); frame[4] = (uint8_t)(s_cell2 & 0xff);
        frame[5] = (uint8_t)(s_cell3 >> 8); frame[6] = (uint8_t)(s_cell3 & 0xff);
        frame[7] = s_batt10;
        frame[8] = s_flags;
        frame[9] = s_seq;
        frame[10] = crc8(frame, FRAME_BYTES - 1, 0x07, 0x00);

        size_t nsym = build_frame(bufs[cur], SYM_CAP, frame, FRAME_BYTES);
        if (nsym == 0) {
            printf("# SELFTEST,ERROR,symbol buffer overflow\n");
            continue;
        }
        ESP_ERROR_CHECK(rmt_transmit(s_tx_chan, s_enc, bufs[cur],
                                     nsym * sizeof(rmt_symbol_word_t), &tc));
        cur ^= 1;
        /* let the previous frame drain so its buffer becomes reusable.
         * The symbol stream is at most ~15 ms (10 ms idle gap + ~5 ms frame),
         * so a 2 s deadline is generous. */
        ESP_ERROR_CHECK(rmt_tx_wait_all_done(s_tx_chan, 2000));

        s_seq++;
        if ((s_seq % 10) == 0) {
            printf("tx frame: id=%02X c1=%u c2=%u c3=%u batt=%u flags=%02X seq=%02X crc=%02X\n",
                   s_id, s_cell1, s_cell2, s_cell3, s_batt10, s_flags, s_seq, frame[10]);
        }
        vTaskDelay(pdMS_TO_TICKS(100));
    }
}
