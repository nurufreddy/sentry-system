#ifndef SENTRY_DETECTOR_H
#define SENTRY_DETECTOR_H

#include "sensor_reading.h"
#include <string>

ReadingValidity validateDistance(double distanceMeters,
                                 double minMeters = 0.02,
                                 double maxMeters = 4.0);

// Original count-based detector, retained for the first learning scenario.
std::string processReading(SensorReading& reading,
                           int& consecutiveNearReadings,
                           bool& alertActive);

#endif
