#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static volatile sig_atomic_t stop_requested;

static void on_stop(int ignored) { (void)ignored; stop_requested = 1; }

static double mono_seconds(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) { perror("clock_gettime"); exit(1); }
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1000000000.0;
}

static void usage(void) {
    fprintf(stderr,
        "usage: memhog anon <size> [--rate <MiB/s>] [--hold <sec>]\n"
        "       memhog file <path> [--rate <MiB/s>] [--loops <n>] [--bytes <size>]\n"
        "       memhog probe [--interval <ms>] [--size <KiB>]\n");
}

static uint64_t parse_u64(const char *text, const char *what) {
    char *end = NULL;
    errno = 0;
    unsigned long long value = strtoull(text, &end, 10);
    if (errno || end == text || *end != '\0') {
        fprintf(stderr, "memhog: invalid %s: %s\n", what, text); exit(2);
    }
    return (uint64_t)value;
}

static uint64_t parse_size(const char *text) {
    char *end = NULL;
    errno = 0;
    unsigned long long value = strtoull(text, &end, 10);
    if (errno || end == text || value == 0) { fprintf(stderr, "memhog: invalid size: %s\n", text); exit(2); }
    uint64_t factor = 1;
    if (*end != '\0') {
        if (strcmp(end, "KiB") == 0) factor = 1024ULL;
        else if (strcmp(end, "MiB") == 0) factor = 1024ULL * 1024ULL;
        else if (strcmp(end, "GiB") == 0) factor = 1024ULL * 1024ULL * 1024ULL;
        else { fprintf(stderr, "memhog: size suffix must be KiB, MiB, or GiB: %s\n", text); exit(2); }
    }
    if (value > UINT64_MAX / factor) { fprintf(stderr, "memhog: size too large\n"); exit(2); }
    return (uint64_t)value * factor;
}

static void sleep_to(double deadline) {
    while (!stop_requested) {
        double remaining = deadline - mono_seconds();
        if (remaining <= 0) return;
        struct timespec ts = {.tv_sec = (time_t)remaining,
                              .tv_nsec = (long)((remaining - (double)(time_t)remaining) * 1e9)};
        if (nanosleep(&ts, NULL) != 0 && errno != EINTR) { perror("nanosleep"); exit(1); }
    }
}

static void pace(uint64_t done, uint64_t rate_mib, double started) {
    if (rate_mib == 0) return;
    double wanted = (double)done / ((double)rate_mib * 1024.0 * 1024.0);
    sleep_to(started + wanted);
}

static int anon_mode(int argc, char **argv, long page) {
    if (argc < 3) { usage(); return 2; }
    uint64_t requested = parse_size(argv[2]);
    uint64_t rate = 0, hold = 30;
    for (int i = 3; i < argc; ++i) {
        if (strcmp(argv[i], "--rate") == 0 && i + 1 < argc) rate = parse_u64(argv[++i], "rate");
        else if (strcmp(argv[i], "--hold") == 0 && i + 1 < argc) hold = parse_u64(argv[++i], "hold");
        else { usage(); return 2; }
    }
    uint64_t actual = ((requested + (uint64_t)page - 1) / (uint64_t)page) * (uint64_t)page;
    if (actual > SIZE_MAX) { fprintf(stderr, "memhog: allocation too large\n"); return 2; }
    void *mapping = mmap(NULL, (size_t)actual, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (mapping == MAP_FAILED) { perror("memhog anon mmap"); return 1; }
    double begin = mono_seconds();
    printf("clock_monotonic_s=%.6f phase=fill_start requested_bytes=%" PRIu64 " actual_bytes=%" PRIu64 " pages=%" PRIu64 " rate_MiB_s=%" PRIu64 "\n", begin, requested, actual, actual / (uint64_t)page, rate);
    fflush(stdout);
    for (uint64_t off = 0; off < actual && !stop_requested; off += (uint64_t)page) {
        memset((char *)mapping + off, (int)((off / (uint64_t)page) % 251U + 1U), (size_t)page);
        pace(off + (uint64_t)page, rate, begin);
    }
    double filled = mono_seconds();
    printf("clock_monotonic_s=%.6f phase=fill_end bytes_written=%" PRIu64 " pages=%" PRIu64 " elapsed_s=%.6f status=%s\n", filled, actual, actual / (uint64_t)page, filled - begin, stop_requested ? "interrupted" : "ok");
    fflush(stdout);
    if (!stop_requested) {
        printf("clock_monotonic_s=%.6f phase=hold_start requested_s=%" PRIu64 "\n", mono_seconds(), hold); fflush(stdout);
        sleep_to(mono_seconds() + (double)hold);
        printf("clock_monotonic_s=%.6f phase=hold_end status=%s\n", mono_seconds(), stop_requested ? "interrupted" : "ok"); fflush(stdout);
    }
    if (munmap(mapping, (size_t)actual) != 0) { perror("memhog anon munmap"); return 1; }
    return 0;
}

static int file_mode(int argc, char **argv) {
    if (argc < 3) { usage(); return 2; }
    uint64_t rate = 0, loops = 1, limit = 0;
    for (int i = 3; i < argc; ++i) {
        if (strcmp(argv[i], "--rate") == 0 && i + 1 < argc) rate = parse_u64(argv[++i], "rate");
        else if (strcmp(argv[i], "--loops") == 0 && i + 1 < argc) loops = parse_u64(argv[++i], "loops");
        else if (strcmp(argv[i], "--bytes") == 0 && i + 1 < argc) limit = parse_size(argv[++i]);
        else { usage(); return 2; }
    }
    int fd = open(argv[2], O_RDONLY);
    if (fd < 0) { perror("memhog file open"); return 1; }
    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size <= 0) { perror("memhog file fstat"); close(fd); return 1; }
    uint64_t file_bytes = (uint64_t)st.st_size;
    uint64_t target = limit == 0 ? file_bytes : limit;
    if (target > file_bytes) { fprintf(stderr, "memhog: --bytes exceeds file size\n"); close(fd); return 2; }
    char *buffer = malloc(1024 * 1024);
    if (!buffer) { perror("memhog file malloc"); close(fd); return 1; }
    printf("clock_monotonic_s=%.6f phase=file_start file_bytes=%" PRIu64 " target_bytes=%" PRIu64 " loops=%" PRIu64 " rate_MiB_s=%" PRIu64 "\n", mono_seconds(), file_bytes, target, loops, rate); fflush(stdout);
    uint64_t total = 0;
    double whole_start = mono_seconds();
    for (uint64_t pass = 1; pass <= loops && !stop_requested; ++pass) {
        if (lseek(fd, 0, SEEK_SET) < 0) { perror("memhog file lseek"); free(buffer); close(fd); return 1; }
        uint64_t pass_bytes = 0;
        double started = mono_seconds();
        while (pass_bytes < target && !stop_requested) {
            size_t want = (size_t)((target - pass_bytes) > 1024 * 1024 ? 1024 * 1024 : (target - pass_bytes));
            ssize_t got = read(fd, buffer, want);
            if (got < 0) { if (errno == EINTR) continue; perror("memhog file read"); free(buffer); close(fd); return 1; }
            if (got == 0) { fprintf(stderr, "memhog: unexpected EOF\n"); free(buffer); close(fd); return 1; }
            pass_bytes += (uint64_t)got; total += (uint64_t)got;
            pace(pass_bytes, rate, started);
        }
        double ended = mono_seconds();
        printf("clock_monotonic_s=%.6f phase=file_pass pass=%" PRIu64 " bytes_read=%" PRIu64 " elapsed_s=%.6f throughput_MiB_s=%.2f\n", ended, pass, pass_bytes, ended - started, (double)pass_bytes / (1024.0 * 1024.0 * (ended - started))); fflush(stdout);
    }
    double ended = mono_seconds();
    printf("clock_monotonic_s=%.6f phase=file_end total_bytes=%" PRIu64 " elapsed_s=%.6f throughput_MiB_s=%.2f status=%s\n", ended, total, ended - whole_start, (double)total / (1024.0 * 1024.0 * (ended - whole_start)), stop_requested ? "interrupted" : "ok"); fflush(stdout);
    free(buffer); close(fd); return stop_requested ? 130 : 0;
}

static int cmp_u64(const void *a, const void *b) {
    uint64_t aa = *(const uint64_t *)a, bb = *(const uint64_t *)b;
    return aa < bb ? -1 : aa > bb;
}

static void print_window(uint64_t *values, size_t count, double start, double end, bool final) {
    if (count == 0) return;
    qsort(values, count, sizeof(*values), cmp_u64);
    size_t p50 = (count * 50 + 99) / 100 - 1;
    size_t p99 = (count * 99 + 99) / 100 - 1;
    printf("clock_monotonic_s=%.6f phase=%s window_start_s=%.6f window_end_s=%.6f n=%zu p50_us=%" PRIu64 " p99_us=%" PRIu64 " max_us=%" PRIu64 "\n", end, final ? "probe_final" : "probe_window", start, end, count, values[p50], values[p99], values[count - 1]);
    fflush(stdout);
}

static int probe_mode(int argc, char **argv, long page) {
    uint64_t interval_ms = 100, size_kib = 64;
    for (int i = 2; i < argc; ++i) {
        if (strcmp(argv[i], "--interval") == 0 && i + 1 < argc) interval_ms = parse_u64(argv[++i], "interval");
        else if (strcmp(argv[i], "--size") == 0 && i + 1 < argc) size_kib = parse_u64(argv[++i], "size");
        else { usage(); return 2; }
    }
    if (interval_ms == 0 || size_kib == 0) { fprintf(stderr, "memhog: probe interval and size must be positive\n"); return 2; }
    uint64_t bytes = size_kib * 1024ULL;
    bytes = ((bytes + (uint64_t)page - 1) / (uint64_t)page) * (uint64_t)page;
    uint64_t *all = NULL, *window = NULL;
    size_t count = 0, cap = 0, win_count = 0, win_cap = 0;
    double probe_start = mono_seconds(), window_start = probe_start, next = probe_start;
    printf("clock_monotonic_s=%.6f phase=probe_start actual_bytes=%" PRIu64 " pages=%" PRIu64 " interval_ms=%" PRIu64 "\n", probe_start, bytes, bytes / (uint64_t)page, interval_ms); fflush(stdout);
    while (!stop_requested) {
        next += (double)interval_ms / 1000.0;
        double started = mono_seconds();
        void *mapping = mmap(NULL, (size_t)bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (mapping == MAP_FAILED) { perror("memhog probe mmap"); break; }
        for (uint64_t off = 0; off < bytes; off += (uint64_t)page) ((volatile unsigned char *)mapping)[off] = (unsigned char)(off / (uint64_t)page + 1U);
        if (munmap(mapping, (size_t)bytes) != 0) { perror("memhog probe munmap"); break; }
        double ended = mono_seconds();
        uint64_t elapsed_us = (uint64_t)((ended - started) * 1000000.0 + 0.5);
        if (count == cap) { cap = cap ? cap * 2 : 1024; all = realloc(all, cap * sizeof(*all)); if (!all) { perror("realloc"); return 1; } }
        if (win_count == win_cap) { win_cap = win_cap ? win_cap * 2 : 128; window = realloc(window, win_cap * sizeof(*window)); if (!window) { perror("realloc"); free(all); return 1; } }
        all[count++] = elapsed_us; window[win_count++] = elapsed_us;
        if (ended - window_start >= 5.0) { print_window(window, win_count, window_start, ended, false); win_count = 0; window_start = ended; }
        sleep_to(next);
    }
    double done = mono_seconds();
    print_window(window, win_count, window_start, done, false);
    print_window(all, count, probe_start, done, true);
    free(window); free(all);
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2) { usage(); return 2; }
    struct sigaction sa = {.sa_handler = on_stop}; sigemptyset(&sa.sa_mask); sa.sa_flags = 0;
    sigaction(SIGINT, &sa, NULL); sigaction(SIGTERM, &sa, NULL);
    long page = sysconf(_SC_PAGESIZE);
    if (page <= 0) { fprintf(stderr, "memhog: cannot determine page size\n"); return 1; }
    if (strcmp(argv[1], "anon") == 0) return anon_mode(argc, argv, page);
    if (strcmp(argv[1], "file") == 0) return file_mode(argc, argv);
    if (strcmp(argv[1], "probe") == 0) return probe_mode(argc, argv, page);
    usage(); return 2;
}
