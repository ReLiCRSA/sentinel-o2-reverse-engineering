/*
 * ir_capture — IR link capture front end for the Sentinel O2 monitor project.
 *
 * MONITOR ONLY. This file listens. There is no transmit path in this build
 * (AGENTS.md rule 2). The only transmitter in the repository is ../selftest,
 * which exists solely to loop back into this same capture chain.
 *
 * Two modes, selected at build time:
 *
 *   CONFIG_IR_MODE_EDGE — GPIO both-edge ISR recording absolute timestamps from
 *                         esp_timer_get_time(). Ground-truth mode: it reports true
 *                         idle durations, so a gap the RMT peripheral invented
 *                         shows up as a mismatch (docs/PLAN.md §6).
 *   CONFIG_IR_MODE_RMT  — RMT RX channel, 1 us ticks, generous idle threshold.
 *
 * Output: CSV on the console UART, format documented in docs/CAPTURE_FORMAT.md.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <inttypes.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "driver/gpio.h"
#include "esp_err.h"
#include "esp_rom_serial_output.h"
#include "esp_timer.h"

#include "ir_capture.h"

#ifdef CONFIG_IR_MODE_RMT
#include "driver/rmt_rx.h"
#endif

#define FW_REV "m0"

#ifndef CONFIG_IR_RX_GPIO
#define CONFIG_IR_RX_GPIO 27
#endif
#ifndef CONFIG_IR_MARK_GPIO
#define CONFIG_IR_MARK_GPIO 21
#endif
#ifndef CONFIG_IR_IDLE_GAP_US
#define CONFIG_IR_IDLE_GAP_US 10000
#endif
#ifndef CONFIG_IR_RMT_MAX_US
#define CONFIG_IR_RMT_MAX_US 60000
#endif
#ifndef CONFIG_IR_MAX_RUNS
#define CONFIG_IR_MAX_RUNS 512
#endif
#ifndef CONFIG_IR_RING_SLOTS
#define CONFIG_IR_RING_SLOTS 32
#endif
#ifndef CONFIG_IR_HEARTBEAT_S
#define CONFIG_IR_HEARTBEAT_S 10
#endif

#define IR_RX_GPIO   ((gpio_num_t)CONFIG_IR_RX_GPIO)
#define IR_MARK_GPIO ((gpio_num_t)CONFIG_IR_MARK_GPIO)
#define IDLE_GAP_US  CONFIG_IR_IDLE_GAP_US
#define RMT_MAX_US   CONFIG_IR_RMT_MAX_US
#define IR_MAX_RUNS  CONFIG_IR_MAX_RUNS
#define RING_SLOTS   CONFIG_IR_RING_SLOTS
#define HEARTBEAT_S  CONFIG_IR_HEARTBEAT_S

#define MARK_QUEUE 8
#define HIST_BINS  2000   /* 25 us buckets, covers 0 .. 50 ms */

/* ---------------------------------------------------------------------- */
/* frame ring: single producer (ISR), single consumer (printer task)       */
/* ---------------------------------------------------------------------- */

typedef struct {
    uint32_t seq;
    int64_t  t0_us;          /* start of first recorded run */
    int64_t  t1_us;          /* end of last recorded run */
    int32_t  n;
    int32_t  d[IR_MAX_RUNS]; /* signed runs: >0 MARK (line low), <0 SPACE (line high) */
    bool     overflow;
} ring_entry_t;

static ring_entry_t g_ring[RING_SLOTS];
static volatile size_t g_ring_head;
static volatile size_t g_ring_tail;

static volatile bool     g_capture_enabled = true;
static volatile uint32_t g_frames_total;
static volatile uint32_t g_frames_dropped;
static volatile uint32_t g_frames_overflow;
static volatile uint32_t g_edge_count;
static uint32_t g_hist[HIST_BINS];
static char g_state[24] = "unset";

typedef struct {
    int64_t t_us;
    char    source;      /* 'h' button, 's' soft command */
} mark_rec_t;
static mark_rec_t g_marks[MARK_QUEUE];
static volatile size_t g_mark_head;
static volatile size_t g_mark_tail;
static volatile bool   g_stats_request;

/* edge-mode frame accumulator (ISR-owned) */
static int32_t  s_d[IR_MAX_RUNS];
static volatile int32_t s_n;
static int64_t  s_frame_start_us;
static int      s_prev_level = -1;   /* line level reported by the previous edge */
static int64_t  s_prev_us;

/* ---------------------------------------------------------------------- */
/* marks                                                                   */
/* ---------------------------------------------------------------------- */

static void queue_mark(int64_t t_us, char source)
{
    size_t next = (g_mark_head + 1) % MARK_QUEUE;
    if (next == g_mark_tail) {
        return; /* mark queue full: drop the mark, never the capture */
    }
    g_marks[g_mark_head].t_us = t_us;
    g_marks[g_mark_head].source = source;
    g_mark_head = next;
}

static void IRAM_ATTR mark_isr(void *arg)
{
    (void)arg;
    static int64_t last_press_us;
    int64_t t = esp_timer_get_time();
    if (t - last_press_us < 250000) {  /* 250 ms debounce: bench taps are >=300 ms apart;
                                          60 ms let switch chatter through (2026-12-12) */
        return;
    }
    last_press_us = t;
    queue_mark(t, 'h');
}

/* ---------------------------------------------------------------------- */
/* frame commit                                                            */
/* ---------------------------------------------------------------------- */

static void commit_frame(int64_t t0_us, int64_t t1_us, const int32_t *d, int n,
                         bool overflow)
{
    if (n <= 0) {
        return;
    }
    size_t next = (g_ring_head + 1) % RING_SLOTS;
    if (next == g_ring_tail) {
        g_frames_dropped++;
        return;
    }
    ring_entry_t *e = &g_ring[g_ring_head];
    e->seq = g_frames_total;
    e->t0_us = t0_us;
    e->t1_us = t1_us;
    e->overflow = overflow;
    e->n = n > IR_MAX_RUNS ? IR_MAX_RUNS : n;
    for (int i = 0; i < e->n; i++) {
        e->d[i] = d[i];
        uint32_t a = d[i] < 0 ? (uint32_t)(-d[i]) : (uint32_t)d[i];
        uint32_t bin = a / 25;
        if (bin >= HIST_BINS) {
            bin = HIST_BINS - 1;
        }
        g_hist[bin]++;
    }
    if (overflow) {
        g_frames_overflow++;
    }
    g_ring_head = next;
    g_frames_total++;
}

/* ---------------------------------------------------------------------- */
/* edge-ISR mode (default)                                                 */
/* ---------------------------------------------------------------------- */

static void edge_add_run(int level, int64_t start_us, int64_t dur_us)
{
    if (dur_us < 1) {
        return;
    }
    if (level == 0) {   /* MARK: a frame must begin with a mark */
        if (s_n == 0) {
            s_frame_start_us = start_us;
        }
        if (s_n < IR_MAX_RUNS) {
            s_d[s_n++] = (int32_t)dur_us;
        } else {
            s_d[IR_MAX_RUNS - 1] += (int32_t)dur_us;  /* fold tail, overflow flagged */
        }
    } else {            /* SPACE */
        if (s_n > 0) {
            if (s_d[s_n - 1] < 0) {
                s_d[s_n - 1] -= (int32_t)dur_us;      /* extend SPACE run */
            } else if (s_n < IR_MAX_RUNS) {
                s_d[s_n++] = -(int32_t)dur_us;
            } else {
                s_d[IR_MAX_RUNS - 1] -= (int32_t)dur_us;
            }
        }
        /* s_n == 0: leading SPACE (dark idle) before any mark — not part of a frame */
    }
}

static void edge_flush(bool overflow)
{
    if (s_n > 0) {
        commit_frame(s_frame_start_us, s_prev_us, s_d, s_n, overflow);
    }
    s_n = 0;
    s_frame_start_us = s_prev_us;
}

static void IRAM_ATTR edge_isr(void *arg)
{
    (void)arg;
    if (!g_capture_enabled) {
        return;
    }
    int64_t t = esp_timer_get_time();
    int lvl = gpio_get_level(IR_RX_GPIO);

    g_edge_count++;

    if (s_prev_level < 0) {
        /* first edge since boot: the level *before* this edge is unobservable */
        s_prev_us = t;
        s_prev_level = lvl;
        return;
    }

    int64_t gap = t - s_prev_us;
    if (gap > IDLE_GAP_US && s_n > 0) {
        edge_flush(false);            /* the long SPACE closes the frame */
    }
    edge_add_run(s_prev_level, s_prev_us, gap);

    s_prev_us = t;
    s_prev_level = lvl;

    if (s_n >= IR_MAX_RUNS) {
        edge_flush(true);             /* buffer full: flush truncated frame */
    }
}

/* ---------------------------------------------------------------------- */
/* RMT mode                                                                */
/* ---------------------------------------------------------------------- */

#ifdef CONFIG_IR_MODE_RMT

#define RMT_SYM_CAP 256               /* symbol pairs per reception */

static rmt_channel_handle_t s_rx_channel;
static rmt_symbol_word_t s_sym_a[RMT_SYM_CAP];
static rmt_symbol_word_t s_sym_b[RMT_SYM_CAP];
static rmt_symbol_word_t *s_next_buf = s_sym_b;
static int32_t s_rmt_d[IR_MAX_RUNS];  /* static: keep the ISR stack small */

static void rmt_arm(void)
{
    rmt_receive_config_t rc = {
        .signal_range_min_ns = 15000,                        /* glitch gate <15 us */
        .signal_range_max_ns = (uint32_t)RMT_MAX_US * 1000u, /* idle threshold */
    };
    rmt_receive(s_rx_channel, s_next_buf,
                RMT_SYM_CAP * sizeof(rmt_symbol_word_t), &rc);
}

static bool IRAM_ATTR rmt_done(rmt_channel_handle_t chan,
                               const rmt_rx_done_event_data_t *edata,
                               void *user_ctx)
{
    (void)chan;
    (void)user_ctx;

    bool ready = false;

    if (g_capture_enabled) {
        int64_t t_end = esp_timer_get_time();
        int64_t sum_us = 0;
        int n = 0;
        int cur_level = -1;
        int64_t cur_dur = 0;
        bool overflow = false;

        for (size_t i = 0; i < edata->num_symbols; i++) {
            rmt_symbol_word_t s = edata->received_symbols[i];
            uint32_t durs[2] = { s.duration0, s.duration1 };
            int levels[2] = { s.level0, s.level1 };
            for (int h = 0; h < 2; h++) {
                if (durs[h] == 0) {
                    continue;
                }
                /* level 0 == line low == carrier present == MARK.
                 * RMT symbols max out at 32767 ticks, so a long level arrives as
                 * several symbols: coalesce same-level neighbours back into a run. */
                if ((int)levels[h] == cur_level) {
                    cur_dur += durs[h];
                } else {
                    if (cur_level >= 0 && n < IR_MAX_RUNS) {
                        s_rmt_d[n++] = (int)(cur_level == 0 ? cur_dur : -cur_dur);
                    } else if (cur_level >= 0) {
                        overflow = true;
                    }
                    cur_level = (int)levels[h];
                    cur_dur = durs[h];
                }
                sum_us += durs[h];
            }
        }
        if (cur_level >= 0) {
            if (n < IR_MAX_RUNS) {
                s_rmt_d[n++] = (int)(cur_level == 0 ? cur_dur : -cur_dur);
            } else {
                overflow = true;
            }
        }

        if (edata->flags.is_last) {
            s_next_buf = (s_next_buf == s_sym_a) ? s_sym_b : s_sym_a;
            rmt_arm();
            ready = true;
        }
        if (n > 0) {
            /* frames start at their first MARK; t0 derived from the reception end.
             * Edge mode is the ground-truth mode for absolute timing. */
            commit_frame(t_end - sum_us, t_end, s_rmt_d, n, overflow);
        }
    } else if (edata->flags.is_last) {
        s_next_buf = (s_next_buf == s_sym_a) ? s_sym_b : s_sym_a;
    }
    return ready;
}

#endif /* CONFIG_IR_MODE_RMT */

/* ---------------------------------------------------------------------- */
/* printer + heartbeat                                                     */
/* ---------------------------------------------------------------------- */

static void print_pending_marks(void)
{
    static uint32_t mark_idx;
    while (g_mark_tail != g_mark_head) {
        mark_rec_t m = g_marks[g_mark_tail];
        g_mark_tail = (g_mark_tail + 1) % MARK_QUEUE;
        printf("# MARK,%" PRIu32 ",%lld,%c,%s\n", mark_idx++, (long long)m.t_us,
               m.source, g_state);
    }
}

static void print_stats(void)
{
    printf("# STATS,frames=%" PRIu32 ",dropped=%" PRIu32 ",overflow=%" PRIu32
           ",edges=%" PRIu32 ",gap_us=%d,"
           "state=%s,t_ms=%lld\n",
           g_frames_total, g_frames_dropped, g_frames_overflow, g_edge_count,
           IDLE_GAP_US, g_state, (long long)(esp_timer_get_time() / 1000));
    int shown = 0;
    for (int b = 0; b < HIST_BINS && shown < 40; b++) {
        if (g_hist[b] > 0) {
            printf("# HIST,%d-%d,%" PRIu32 "\n", b * 25, b * 25 + 24, g_hist[b]);
            shown++;
        }
    }
}

static void printer_task(void *arg)
{
    (void)arg;
    int64_t last_hb_us = esp_timer_get_time();
    for (;;) {
        bool busy = false;
        while (g_ring_tail != g_ring_head) {
            ring_entry_t *e = &g_ring[g_ring_tail];
            print_pending_marks();
            if (e->overflow) {
                printf("# WARN,overflow,truncated_frame_seq=%" PRIu32 ",t_us=%lld\n",
                       e->seq, (long long)e->t0_us);
            }
            printf("F,%" PRIu32 ",%lld,%lld,%" PRId32, e->seq, (long long)e->t0_us,
                   (long long)e->t1_us, e->n);
            for (int i = 0; i < e->n; i++) {
                printf(",%" PRId32, e->d[i]);
            }
            printf("\n");
            g_ring_tail = (g_ring_tail + 1) % RING_SLOTS;
            busy = true;
        }
        print_pending_marks();
        if (g_stats_request) {
            g_stats_request = false;
            print_stats();
            busy = true;
        }
        int64_t now = esp_timer_get_time();
        if (HEARTBEAT_S > 0 && now - last_hb_us >= (int64_t)HEARTBEAT_S * 1000000) {
            last_hb_us = now;
            printf("# HB,%lld,%" PRIu32 "\n", (long long)now, g_frames_total);
            busy = true;
        }
        if (!busy) {
            vTaskDelay(pdMS_TO_TICKS(20));
        }
    }
}

/* ---------------------------------------------------------------------- */
/* command reader (raw ROM UART — no VFS, keeps the 921600 stream simple)   */
/* ---------------------------------------------------------------------- */

static void print_help(void)
{
    printf("# CMD,help: mark | state <name> | stats | clear | start | stop | help\n");
}

static void handle_command(char *line)
{
    while (*line == ' ') {
        line++;
    }
    if (strncmp(line, "mark", 4) == 0) {
        queue_mark(esp_timer_get_time(), 's');
    } else if (strncmp(line, "state", 5) == 0) {
        char *p = line + 5;
        while (*p == ' ') p++;
        if (*p) {
            strncpy(g_state, p, sizeof(g_state) - 1);
            g_state[sizeof(g_state) - 1] = 0;
            printf("# STATE,%s\n", g_state);
            queue_mark(esp_timer_get_time(), 's');
        }
    } else if (strncmp(line, "stats", 5) == 0) {
        g_stats_request = true;
    } else if (strncmp(line, "clear", 5) == 0) {
        memset(g_hist, 0, sizeof(g_hist));
        g_frames_dropped = 0;
        g_frames_overflow = 0;
        printf("# CLEARED\n");
    } else if (strncmp(line, "start", 5) == 0) {
        g_capture_enabled = true;
        printf("# CMD,capture started\n");
    } else if (strncmp(line, "stop", 4) == 0) {
        g_capture_enabled = false;
        printf("# CMD,capture stopped\n");
    } else if (line[0] == 0 || strncmp(line, "help", 4) == 0) {
        print_help();
    } else {
        printf("# WARN,unknown command: %s\n", line);
        print_help();
    }
}

static void cmd_task(void *arg)
{
    (void)arg;
    char line[64];
    size_t len = 0;
    for (;;) {
        uint8_t c;
        if (esp_rom_output_rx_one_char(&c) == 0) {
            if (c == '\r' || c == '\n') {
                line[len] = 0;
                if (len) {
                    handle_command(line);
                }
                len = 0;
            } else if (len < sizeof(line) - 1) {
                line[len++] = (char)c;
            }
        } else {
            vTaskDelay(pdMS_TO_TICKS(50));
        }
    }
}

/* ---------------------------------------------------------------------- */
/* init                                                                    */
/* ---------------------------------------------------------------------- */

esp_err_t ir_capture_start(void)
{
    printf("# CAPTURE,sentinel_ir_capture,%s,%s\n", FW_REV, __DATE__);

    gpio_config_t mc = {
        .pin_bit_mask = 1ULL << IR_MARK_GPIO,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_NEGEDGE,
    };
    ESP_ERROR_CHECK(gpio_config(&mc));
    ESP_ERROR_CHECK(gpio_install_isr_service(0));
    ESP_ERROR_CHECK(gpio_isr_handler_add(IR_MARK_GPIO, mark_isr, NULL));
    printf("# HW,mark_gpio=%d\n", CONFIG_IR_MARK_GPIO);

#ifdef CONFIG_IR_MODE_RMT
    rmt_rx_channel_config_t rx_cfg = {
        .gpio_num = IR_RX_GPIO,
        .clk_src = RMT_CLK_SRC_DEFAULT,
        .resolution_hz = 1000000,     /* 1 us ticks */
        .mem_block_symbols = 64,
    };
    ESP_ERROR_CHECK(rmt_new_rx_channel(&rx_cfg, &s_rx_channel));
    rmt_rx_event_callbacks_t cbs = { .on_recv_done = rmt_done };
    ESP_ERROR_CHECK(rmt_rx_register_event_callbacks(s_rx_channel, &cbs, NULL));
    ESP_ERROR_CHECK(rmt_enable(s_rx_channel));
    printf("# HW,rx=module,gpio=%d,mode=rmt,max_us=%d,tick_us=1\n",
           CONFIG_IR_RX_GPIO, RMT_MAX_US);
    rmt_arm();
#else
    gpio_config_t gc = {
        .pin_bit_mask = 1ULL << IR_RX_GPIO,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_ANYEDGE,
    };
    ESP_ERROR_CHECK(gpio_config(&gc));
    ESP_ERROR_CHECK(gpio_isr_handler_add(IR_RX_GPIO, edge_isr, NULL));
    s_prev_level = -1;
    s_prev_us = esp_timer_get_time();
    printf("# HW,rx=module,gpio=%d,mode=edge,idle_us=%d,tick_us=1\n",
           CONFIG_IR_RX_GPIO, IDLE_GAP_US);
#endif

    print_help();

    xTaskCreate(printer_task, "ir_print", 6144, NULL, 5, NULL);
    xTaskCreate(cmd_task, "ir_cmd", 4096, NULL, 4, NULL);
    return ESP_OK;
}
