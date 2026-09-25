#ifndef SENTRY_STREAM_PROFILE_H
#define SENTRY_STREAM_PROFILE_H

#include "monitor.h"
#include "simulated_sensor.h"

#include <istream>
#include <string>
#include <vector>

struct StreamProfile {
    std::string id;
    MonitorConfig monitor;
    std::vector<SimulatedSensorConfig> sources;
};

StreamProfile defaultStreamProfile();
// A whole profile is validated before any event file or simulation is started.
StreamProfile loadStreamProfile(std::istream& input);

#endif
