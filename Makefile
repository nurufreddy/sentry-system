CXX = clang++
CXXFLAGS = -std=c++17 -Wall -Wextra -Wpedantic
SOURCES = cpp/main.cpp cpp/detector.cpp cpp/monitor.cpp cpp/replay.cpp cpp/simulated_sensor.cpp cpp/tests.cpp
HEADERS = $(wildcard cpp/*.h)

.PHONY: all test replay long-range registration-demo registered-replay recovery-replay stream-demo dashboard
all: build/sentry

build/sentry: $(SOURCES) $(HEADERS) Makefile
	mkdir -p build
	$(CXX) $(CXXFLAGS) $(SOURCES) -o $@

test: build/sentry build/stream_demo
	./build/sentry --test
	python3 tests/test_cli.py ./build/sentry
	python3 tests/test_stream_cli.py ./build/stream_demo
	python3 -m unittest discover -s tests -p test_server.py
	python3 -m unittest discover -s tests -p test_stream_server.py

replay: build/sentry
	./build/sentry --replay data/timestamped_replay.txt

long-range: build/sentry
	./build/sentry --config data/long_range_sim.conf --replay data/long_range_replay.txt

build/registration_demo: cpp/registration_demo.cpp cpp/detector.cpp cpp/monitor.cpp cpp/replay.cpp $(HEADERS) Makefile
	mkdir -p build
	$(CXX) $(CXXFLAGS) cpp/registration_demo.cpp cpp/detector.cpp cpp/monitor.cpp cpp/replay.cpp -o $@

registration-demo: build/registration_demo
	./build/registration_demo

registered-replay: build/sentry
	./build/sentry --sensors data/registered_sensors.conf --replay data/silent_sensors_replay.txt

recovery-replay: build/sentry
	./build/sentry --sensors data/registered_sensors.conf --replay data/registered_recovery_replay.txt

build/stream_demo: cpp/stream_demo.cpp cpp/stream_profile.cpp cpp/simulated_sensor.cpp cpp/detector.cpp cpp/monitor.cpp cpp/replay.cpp $(HEADERS) Makefile
	mkdir -p build
	$(CXX) $(CXXFLAGS) -pthread cpp/stream_demo.cpp cpp/stream_profile.cpp cpp/simulated_sensor.cpp cpp/detector.cpp cpp/monitor.cpp cpp/replay.cpp -o $@

stream-demo: build/stream_demo
	./build/stream_demo

dashboard: build/sentry build/stream_demo
	python3 python/sentry_server.py
