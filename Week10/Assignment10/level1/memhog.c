#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <math.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

static volatile sig_atomic_t stopped;

static void stop(int ignored) { (void)ignored; stopped = 1; }
static double now(void) { struct timespec t; if (clock_gettime(CLOCK_MONOTONIC, &t)) { perror("clock_gettime"); exit(1); } return t.tv_sec + t.tv_nsec / 1e9; }

static void usage(void) {
    fputs("usage: memhog anon SIZE [--rate MiB/s] [--hold SEC] [--adj N]\n"
          "       memhog file PATH [--rate MiB/s] [--loops N] [--bytes SIZE] [--adj N]\n"
          "       memhog reserve SIZE [--touch FRACTION] [--step SIZE] [--adj N]\n"
          "       memhog probe [--interval MS] [--size KiB]\n", stderr);
}

static uint64_t number(const char *s, const char *name) {
    char *end; errno = 0; unsigned long long n = strtoull(s, &end, 10);
    if (errno || end == s || *end || s[0] == '-') { fprintf(stderr, "memhog: bad %s: %s\n", name, s); exit(2); }
    return n;
}
static uint64_t size(const char *s) {
    char *end; errno = 0; unsigned long long n = strtoull(s, &end, 10), factor = 1;
    if (errno || end == s || n == 0 || s[0] == '-') { fprintf(stderr, "memhog: bad size: %s\n", s); exit(2); }
    if (!strcmp(end, "KiB")) factor = 1024ULL;
    else if (!strcmp(end, "MiB")) factor = 1024ULL * 1024;
    else if (!strcmp(end, "GiB")) factor = 1024ULL * 1024 * 1024;
    else if (*end) { fprintf(stderr, "memhog: size suffix is KiB, MiB, or GiB: %s\n", s); exit(2); }
    if (n > UINT64_MAX / factor) { fputs("memhog: size overflow\n", stderr); exit(2); }
    return n * factor;
}
static double fraction(const char *s) {
    char *end; errno = 0; double f = strtod(s, &end);
    if (errno || end == s || *end || !isfinite(f) || f < 0 || f > 1) { fprintf(stderr, "memhog: bad fraction: %s\n", s); exit(2); }
    return f;
}
static void sleep_until(double deadline) {
    while (!stopped) { double left = deadline - now(); if (left <= 0) break; struct timespec ts = {(time_t)left, (long)((left - (time_t)left) * 1e9)}; if (nanosleep(&ts, NULL) && errno != EINTR) { perror("nanosleep"); exit(1); } }
}
static void pace(uint64_t done, uint64_t mib_s, double start) { if (mib_s) sleep_until(start + (double)done / (mib_s * 1048576.0)); }

static long meminfo_value(const char *name) {
    FILE *f = fopen("/proc/meminfo", "r"); char key[80]; long value; char unit[32];
    if (!f) return -1;
    while (fscanf(f, "%79[^:]: %ld %31s\n", key, &value, unit) == 3)
        if (!strcmp(key, name)) { fclose(f); return value; }
    fclose(f); return -1;
}
static int set_adj(const char *s) {
    char *end; errno = 0; long value = strtol(s, &end, 10);
    if (errno || end == s || *end || value < -1000 || value > 1000) { fprintf(stderr, "memhog: --adj must be -1000..1000\n"); return -1; }
    FILE *f = fopen("/proc/self/oom_score_adj", "w");
    if (!f) { perror("memhog oom_score_adj open"); return -1; }
    if (fprintf(f, "%ld\n", value) < 0 || fclose(f)) { perror("memhog oom_score_adj write"); return -1; }
    long actual = -2000; f = fopen("/proc/self/oom_score_adj", "r");
    if (!f || fscanf(f, "%ld", &actual) != 1) { perror("memhog oom_score_adj readback"); if (f) fclose(f); return -1; }
    fclose(f); printf("t=%.6f event=oom_score_adj requested=%ld actual=%ld\n", now(), value, actual); fflush(stdout);
    return actual == value ? 0 : -1;
}
static uint64_t pages(uint64_t bytes, long page) {
    uint64_t unit = (uint64_t)page;
    if (bytes > UINT64_MAX - (unit - 1)) { fputs("memhog: page rounding overflow\n", stderr); exit(2); }
    return (bytes + unit - 1) / unit * unit;
}

static int anon(int argc, char **argv, long page) {
    if (argc < 3) return 2;
    uint64_t bytes = size(argv[2]), rate = 0, hold = 5;
    const char *adj = NULL;
    for (int i = 3; i < argc; ++i) { if (!strcmp(argv[i], "--rate") && i + 1 < argc) rate = number(argv[++i], "rate"); else if (!strcmp(argv[i], "--hold") && i + 1 < argc) hold = number(argv[++i], "hold"); else if (!strcmp(argv[i], "--adj") && i + 1 < argc) adj = argv[++i]; else return 2; }
    if (adj && set_adj(adj)) return 1;
    bytes = pages(bytes, page);
    if (bytes > SIZE_MAX) return 2;
    void *p = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0); if (p == MAP_FAILED) { perror("memhog anon mmap"); return 1; }
    double start = now(); printf("t=%.6f event=anon_start bytes=%" PRIu64 " rate_mib_s=%" PRIu64 "\n", start, bytes, rate); fflush(stdout);
    uint64_t off; for (off = 0; off < bytes && !stopped; off += page) { ((volatile unsigned char *)p)[off] = (unsigned char)(off / page + 1); pace(off + page, rate, start); }
    printf("t=%.6f event=anon_touched bytes=%" PRIu64 "\n", now(), off); fflush(stdout); sleep_until(now() + hold);
    munmap(p, bytes); printf("t=%.6f event=anon_end interrupted=%d\n", now(), stopped); return stopped ? 130 : 0;
}

static int reserve(int argc, char **argv, long page) {
    if (argc < 3) return 2;
    uint64_t bytes = size(argv[2]), step = 0;
    double touch = 0;
    const char *adj = NULL;
    for (int i = 3; i < argc; ++i) { if (!strcmp(argv[i], "--touch") && i + 1 < argc) touch = fraction(argv[++i]); else if (!strcmp(argv[i], "--step") && i + 1 < argc) step = size(argv[++i]); else if (!strcmp(argv[i], "--adj") && i + 1 < argc) adj = argv[++i]; else return 2; }
    if (adj && set_adj(adj)) return 1;
    bytes = pages(bytes, page);
    if (!step) step = (uint64_t)page;
    step = pages(step, page);
    if (bytes > SIZE_MAX) return 2;
    long committed_before = meminfo_value("Committed_AS"); double start = now();
    errno = 0;
    void *p = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    int mmap_errno = errno;
    if (p == MAP_FAILED) { printf("t=%.6f event=reserve_failed mmap_result=MAP_FAILED errno=%d committed_as_kib=%ld\n", now(), mmap_errno, meminfo_value("Committed_AS")); perror("memhog reserve mmap"); return 1; }
    uint64_t target = pages((uint64_t)(bytes * touch), page); if (target > bytes) target = bytes;
    printf("t=%.6f event=reserve_ok mmap_result=%p errno=%d bytes=%" PRIu64 " committed_as_before_kib=%ld committed_as_after_kib=%ld touch_fraction=%.6f target_bytes=%" PRIu64 "\n", now(), p, mmap_errno, bytes, committed_before, meminfo_value("Committed_AS"), touch, target); fflush(stdout);
    for (uint64_t base = 0; base < target && !stopped; base += step) { uint64_t end = base + step; if (end > target) end = target; for (uint64_t off = base; off < end; off += page) ((volatile unsigned char *)p)[off] = 1; printf("t=%.6f event=touch_step bytes=%" PRIu64 " memavailable_kib=%ld\n", now(), end, meminfo_value("MemAvailable")); fflush(stdout); }
    munmap(p, bytes); printf("t=%.6f event=reserve_end elapsed_s=%.6f interrupted=%d\n", now(), now() - start, stopped); return stopped ? 130 : 0;
}

static int file_mode(int argc, char **argv) {
    if (argc < 3) return 2;
    uint64_t rate = 0, loops = 1, limit = 0; const char *adj = NULL;
    for (int i = 3; i < argc; ++i) {
        if (!strcmp(argv[i], "--rate") && i + 1 < argc) rate = number(argv[++i], "rate");
        else if (!strcmp(argv[i], "--loops") && i + 1 < argc) loops = number(argv[++i], "loops");
        else if (!strcmp(argv[i], "--bytes") && i + 1 < argc) limit = size(argv[++i]);
        else if (!strcmp(argv[i], "--adj") && i + 1 < argc) adj = argv[++i];
        else return 2;
    }
    if (adj && set_adj(adj)) return 1;
    int fd = open(argv[2], O_RDONLY); struct stat st;
    if (fd < 0 || fstat(fd, &st) || st.st_size <= 0) { perror("memhog file"); if (fd >= 0) close(fd); return 1; }
    uint64_t target = limit ? limit : (uint64_t)st.st_size;
    if (target > (uint64_t)st.st_size || !loops) { close(fd); return 2; }
    char *buf = malloc(1024 * 1024); if (!buf) { perror("memhog file malloc"); close(fd); return 1; }
    for (uint64_t pass = 0; pass < loops && !stopped; ++pass) {
        uint64_t done = 0; double start = now(); if (lseek(fd, 0, SEEK_SET) < 0) { perror("memhog file lseek"); free(buf); close(fd); return 1; }
        while (done < target && !stopped) {
            size_t want = target - done > 1024 * 1024 ? 1024 * 1024 : (size_t)(target - done);
            ssize_t got = read(fd, buf, want); if (got <= 0) { if (got < 0 && errno == EINTR) continue; perror("memhog file read"); free(buf); close(fd); return 1; }
            done += (uint64_t)got; pace(done, rate, start);
        }
        printf("t=%.6f event=file_pass pass=%" PRIu64 " bytes=%" PRIu64 " elapsed_s=%.6f\n", now(), pass + 1, done, now() - start); fflush(stdout);
    }
    free(buf); close(fd); return stopped ? 130 : 0;
}

static int compare_u64(const void *a, const void *b) {
    uint64_t aa = *(const uint64_t *)a, bb = *(const uint64_t *)b;
    return aa < bb ? -1 : aa > bb;
}
static int probe(int argc, char **argv, long page) {
    uint64_t ms = 100, kib = 64, n = 0, cap = 0;
    uint64_t *samples = NULL;
    const char *adj = NULL;
    for (int i = 2; i < argc; ++i) {
        if (!strcmp(argv[i], "--interval") && i + 1 < argc) ms = number(argv[++i], "interval");
        else if (!strcmp(argv[i], "--size") && i + 1 < argc) kib = number(argv[++i], "size");
        else if (!strcmp(argv[i], "--adj") && i + 1 < argc) adj = argv[++i];
        else return 2;
    }
    if (!ms || !kib || kib > UINT64_MAX / 1024) return 2;
    if (adj && set_adj(adj)) return 1;
    uint64_t bytes = pages(kib * 1024, page); double deadline = now();
    while (!stopped) {
        deadline += ms / 1000.0;
        double a = now();
        void *p = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (p == MAP_FAILED) { perror("memhog probe mmap"); free(samples); return 1; }
        for (uint64_t off = 0; off < bytes; off += page) ((volatile char *)p)[off] = 1;
        if (munmap(p, bytes)) { perror("memhog probe munmap"); free(samples); return 1; }
        uint64_t us = (uint64_t)((now() - a) * 1e6 + 0.5);
        if (n == cap) {
            uint64_t next = cap ? cap * 2 : 128;
            if (next > SIZE_MAX / sizeof(*samples)) { free(samples); return 1; }
            void *tmp = realloc(samples, (size_t)next * sizeof(*samples));
            if (!tmp) { perror("memhog probe realloc"); free(samples); return 1; }
            samples = tmp; cap = next;
        }
        samples[n++] = us;
        printf("t=%.6f event=probe latency_us=%" PRIu64 " sample=%" PRIu64 "\n", now(), us, n); fflush(stdout);
        sleep_until(deadline);
    }
    if (n) {
        qsort(samples, (size_t)n, sizeof(*samples), compare_u64);
        uint64_t p50 = samples[(n * 50 + 99) / 100 - 1];
        uint64_t p99 = samples[(n * 99 + 99) / 100 - 1];
        printf("t=%.6f event=probe_end samples=%" PRIu64 " interval_ms=%" PRIu64 " units=us p50_us=%" PRIu64 " p99_us=%" PRIu64 " max_us=%" PRIu64 "\n", now(), n, ms, p50, p99, samples[n - 1]);
    }
    free(samples);
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2) { usage(); return 2; } struct sigaction sa = {.sa_handler = stop}; sigemptyset(&sa.sa_mask); sigaction(SIGINT, &sa, NULL); sigaction(SIGTERM, &sa, NULL);
    long page = sysconf(_SC_PAGESIZE); if (page <= 0) return 1;
    int rc; if (!strcmp(argv[1], "anon")) rc = anon(argc, argv, page); else if (!strcmp(argv[1], "reserve")) rc = reserve(argc, argv, page); else if (!strcmp(argv[1], "probe")) rc = probe(argc, argv, page); else if (!strcmp(argv[1], "file")) rc = file_mode(argc, argv); else rc = 2;
    if (rc == 2) usage();
    return rc;
}
