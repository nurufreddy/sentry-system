#include "detector.h"

#include <cmath>

using std::string;
using std::to_string;

ReadingValidity validateDistance(double distanceMeters, double minMeters, double maxMeters) {
    if (!std::isfinite(distanceMeters)) {
        return ReadingValidity::NonFinite;
    }

    if (distanceMeters < minMeters || distanceMeters > maxMeters) {
        return ReadingValidity::OutOfRange;
    }

    return ReadingValidity::Valid;
}

string processReading(
    SensorReading& reading,
    int& consecutiveNearReadings,
    bool& alertActive
) {
    const double alertDistanceMeters = 1.0;
    const int requiredNearReadings = 3;

    reading.validity = validateDistance(reading.distanceMeters);
    if (reading.validity != ReadingValidity::Valid) {

        consecutiveNearReadings = 0;
        return "SENSOR ERROR: Zone status unknown";
    }

    if (reading.distanceMeters < alertDistanceMeters) {
        if (consecutiveNearReadings < requiredNearReadings) {
            ++consecutiveNearReadings;
        }

        if (!alertActive &&
            consecutiveNearReadings >= requiredNearReadings) {

            alertActive = true;
            return "ALERT STARTED: Sustained nearby detection";
        }

        if (alertActive) {
            return "Object remains inside monitoring zone";
        }

        return "Checking: " + to_string(consecutiveNearReadings)
             + "/" + to_string(requiredNearReadings)
             + " nearby readings";
    }

    consecutiveNearReadings = 0;

    if (alertActive) {
        alertActive = false;
        return "ALERT CLEARED: Object outside monitoring zone";
    }

    return "Object outside monitoring zone";
}
