CC ?= cc
CFLAGS ?= -O0 -g3 -Wall -Wextra \
    -Wno-unused-function -fno-omit-frame-pointer -fno-optimize-sibling-calls

all: scenario foreground

level1: level1/memhog

level1/memhog: level1/memhog.c
	$(CC) $(CFLAGS) -std=c11 -o $@ $<

scenario: scenario_src/scenario.c scenario_src/common.h
	$(CC) $(CFLAGS) -rdynamic -o $@ scenario_src/scenario.c

foreground: student_support/foreground.c scenario_src/common.h
	$(CC) $(CFLAGS) -o $@ student_support/foreground.c

clean:
	rm -f scenario foreground level1/memhog

.PHONY: all clean level1

