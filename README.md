## Distance monitor

A C++ proximity monitor using simulated distance measurements.

### Build
```bash
mkdir -p build
clang++ -std=c++17 -Wall -Wextra cpp/main.cpp -o build/sentry
```

### Run interactively
```bash
./build/sentry
```

### Replay a scenario
```bash
./build/sentry < data/proximity_test.txt
```

### Run automated checks
```bash
./build/sentry --test
```

### Current limitations
- Measurements are simulated.
- Detection uses consecutive readings, not elapsed time.
- Interactive input stops on any nonnumeric input.