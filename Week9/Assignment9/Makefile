CC ?= gcc
CFLAGS ?= -O2 -g -std=c11 -Wall -Wextra -Wpedantic -Werror

.PHONY: all clean

all: memhog

memhog: level1/memhog.c
	$(CC) $(CFLAGS) $< -o $@

clean:
	rm -f memhog
