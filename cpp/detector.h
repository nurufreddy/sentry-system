#ifndef SENTRY_DETECTOR_H
#define SENTRY_DETECTOR_H

#include "sensor_reading.h"
#include <string>

ReadingValidity validateDistance(double distanceMeters,
                                 double minMeters = 0.02,
                                 double maxMeters = 4.0);

// Count-based detector used by the interactive CLI.
std::string processReading(SensorReading& reading,
                           int& consecutiveNearReadings,
                           bool& alertActive);

#endif
