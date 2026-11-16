CC ?= cc
CFLAGS ?= -O2 -g -std=c11 -Wall -Wextra -Wpedantic

.PHONY: all clean
all: faultwatch memory_workload

faultwatch: level1/faultwatch.py
	sed 's/\r$$//' $< > $@
	chmod +x $@

memory_workload: level1/memory_workload.c
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(LDFLAGS) $(LDLIBS) -o $@

clean:
	rm -f faultwatch memory_workload
