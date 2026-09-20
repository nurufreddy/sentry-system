CXX = clang++
CXXFLAGS = -std=c++17 -Wall -Wextra -Wpedantic
SOURCES = cpp/main.cpp cpp/detector.cpp cpp/monitor.cpp cpp/replay.cpp cpp/tests.cpp
HEADERS = $(wildcard cpp/*.h)

.PHONY: all test replay long-range dashboard
all: build/sentry

build/sentry: $(SOURCES) $(HEADERS) Makefile
	mkdir -p build
	$(CXX) $(CXXFLAGS) $(SOURCES) -o $@

test: build/sentry
	./build/sentry --test
	python3 tests/test_cli.py ./build/sentry
	python3 -m unittest discover -s tests -p test_server.py

replay: build/sentry
	./build/sentry --replay data/timestamped_replay.txt

long-range: build/sentry
	./build/sentry --config data/long_range_sim.conf --replay data/long_range_replay.txt

dashboard: build/sentry
	python3 python/sentry_server.py
