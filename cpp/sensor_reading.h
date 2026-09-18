#ifndef SENTRY_SENSOR_READING_H
#define SENTRY_SENSOR_READING_H

#include <string>

enum class ReadingValidity {
    Unknown,
    Valid,
    OutOfRange,
    NonFinite
};

struct SensorReading {
    std::string sensorId;
    // Milliseconds since session start, on a shared nondecreasing clock.
    long long timestampMs = 0;
    double distanceMeters = 0.0;
    ReadingValidity validity = ReadingValidity::Unknown;
};

#endif
