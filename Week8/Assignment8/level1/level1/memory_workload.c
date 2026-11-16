#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define MIB (1024UL * 1024)

static size_t page_size;
static volatile unsigned long checksum;

static void fail(const char *message)
{
    perror(message);
    exit(EXIT_FAILURE);
}

static void checkpoint(const char *name, volatile unsigned char *address,
                       size_t length, long cached_pages)
{
    printf("checkpoint %s PID=%ld", name, (long)getpid());
    if (address != NULL)
        printf(" START=%p END=%p BYTES=%zu", (void *)address, (void *)(address + length), length);
    if (cached_pages >= 0)
        printf(" cached_pages=%ld", cached_pages);
    putchar('\n');
    int input;
    do {
        input = getchar();
    } while (input != '\n' && input != EOF);
    if (input == EOF) {
        fputs("checkpoint input closed before continuing\n", stderr);
        exit(EXIT_FAILURE);
    }
}

static volatile unsigned char *anonymous_region(size_t length)
{
    void *address = mmap(NULL, length, PROT_READ | PROT_WRITE,
                         MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (address == MAP_FAILED)
        fail("mmap anonymous region");
    if (madvise(address, length, MADV_NOHUGEPAGE) < 0)
        fail("madvise MADV_NOHUGEPAGE");
    return address;
}

static void release(volatile unsigned char *address, size_t length)
{
    if (munmap((void *)address, length) < 0)
        fail("munmap");
}

static void write_pages(volatile unsigned char *address, size_t length, size_t stride)
{
    for (size_t offset = 0; offset < length; offset += stride)
        address[offset] = 1;
}

static void read_pages(const volatile unsigned char *address, size_t length)
{
    unsigned long total = 0;
    for (size_t offset = 0; offset < length; offset += page_size)
        total += address[offset];
    checksum = total;
}

static void anonymous_run(const char *mode)
{
    size_t length = 64 * MIB;
    checkpoint("baseline", NULL, 0, -1);
    volatile unsigned char *address = anonymous_region(length);
    checkpoint("mapped", address, length, -1);
    if (strcmp(mode, "read-write") == 0) {
        read_pages(address, length);
        checkpoint("read", address, length, -1);
        write_pages(address, length, page_size);
        checkpoint("written", address, length, -1);
    } else {
        write_pages(address, length, page_size);
        checkpoint("page-written", address, length, -1);
        memset((void *)address, 2, length);
        checkpoint("all-written", address, length, -1);
    }
    release(address, length);
}

static void cow_run(void)
{
    size_t length = 64 * MIB;
    volatile unsigned char *address = anonymous_region(length);
    write_pages(address, length, page_size);
    checkpoint("parent-written", address, length, -1);

    pid_t child = fork();
    if (child < 0)
        fail("fork");
    if (child == 0) {
        checkpoint("child-before", address, length, -1);
        for (size_t offset = 0; offset < 16 * MIB; offset += page_size)
            address[offset] = 2;
        checkpoint("child-after", address, length, -1);
        release(address, length);
        _exit(EXIT_SUCCESS);
    }
    int status;
    pid_t waited;
    do {
        waited = waitpid(child, &status, 0);
    } while (waited < 0 && errno == EINTR);
    if (waited < 0)
        fail("waitpid");
    release(address, length);
    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0)
        exit(EXIT_FAILURE);
}

static long cached_pages(volatile unsigned char *address, size_t length, unsigned char *vector)
{
    if (mincore((void *)address, length, vector) < 0)
        fail("mincore");
    long count = 0;
    for (size_t i = 0; i < length / page_size; ++i)
        count += (vector[i] & 1) != 0;
    return count;
}

static void file_run(const char *path, int advice, int external_cold)
{
    size_t length = 64 * MIB;
    int fd = open(path, O_RDONLY);
    if (fd < 0)
        fail("open input file");
    struct stat info;
    if (fstat(fd, &info) < 0)
        fail("fstat");
    if (!S_ISREG(info.st_mode) || info.st_size != (off_t)length ||
        info.st_blocks < (off_t)(length / 512)) {
        fputs("expected a fully written, non-sparse 64 MiB file\n", stderr);
        exit(EXIT_FAILURE);
    }

    unsigned char *vector = malloc(length / page_size);
    if (vector == NULL)
        fail("malloc mincore vector");
    if (!external_cold) {
        int result = posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED);
        if (result != 0) {
            errno = result;
            fail("posix_fadvise POSIX_FADV_DONTNEED");
        }
    }

    for (int warm = 0; warm <= 1; ++warm) {
        volatile unsigned char *address = mmap(NULL, length, PROT_READ, MAP_PRIVATE, fd, 0);
        if (address == MAP_FAILED)
            fail("mmap file");
        if (advice == MADV_RANDOM && madvise((void *)address, length, advice) < 0)
            fail("madvise MADV_RANDOM");
        long cached = cached_pages(address, length, vector);
        checkpoint(warm ? "warm-before" : "cold-before", address, length, cached);

        read_pages(address, length);
        cached = cached_pages(address, length, vector);
        checkpoint(warm ? "warm-after" : "cold-after", address, length, cached);
        release(address, length);
    }
    free(vector);
    if (close(fd) < 0)
        fail("close input file");
}

static void page_table_run(int sparse)
{
    size_t span = page_size * (page_size / sizeof(unsigned long long));
    size_t length = sparse ? 256 * span : 256 * page_size;
    checkpoint("baseline", NULL, 0, -1);
    volatile unsigned char *address = anonymous_region(length);
    write_pages(address, length, sparse ? span : page_size);
    checkpoint("touched", address, length, -1);
    release(address, length);
}

int main(int argc, char **argv)
{
    long size = sysconf(_SC_PAGESIZE);
    if (size <= 0)
        fail("sysconf page size");
    page_size = (size_t)size;
    setvbuf(stdin, NULL, _IONBF, 0);
    setvbuf(stdout, NULL, _IOLBF, 0);

    if (argc == 2 && (strcmp(argv[1], "demand") == 0 || strcmp(argv[1], "read-write") == 0)) {
        anonymous_run(argv[1]);
    } else if (argc == 2 && strcmp(argv[1], "cow") == 0) {
        cow_run();
    } else if (argc == 2 && (strcmp(argv[1], "dense") == 0 || strcmp(argv[1], "sparse") == 0)) {
        page_table_run(strcmp(argv[1], "sparse") == 0);
    } else if ((argc == 4 || (argc == 5 && strcmp(argv[4], "--external-cold") == 0)) &&
               strcmp(argv[1], "file") == 0 &&
               (strcmp(argv[2], "default") == 0 || strcmp(argv[2], "random") == 0)) {
        file_run(argv[3], strcmp(argv[2], "random") == 0 ? MADV_RANDOM : MADV_NORMAL, argc == 5);
    } else {
        fprintf(stderr, "usage: %s demand|read-write|cow|dense|sparse\n"
                        "       %s file default|random PATH [--external-cold]\n", argv[0], argv[0]);
        return 2;
    }
    return 0;
}
