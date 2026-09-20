#ifndef SENTRY_REPLAY_H
#define SENTRY_REPLAY_H

#include "monitor.h"
#include <iosfwd>
#include <optional>
#include <string>
#include <vector>

struct ReplayRecord {
    long long timestampMs = 0;
    std::optional<SensorReading> reading; // No reading means an explicit clock tick.
};

MonitorConfig loadConfig(std::istream& input);
// Each [sensor_id] section independently overrides the supplied defaults.
std::vector<SensorDefinition> loadSensorRegistry(std::istream& input, MonitorConfig defaults = {});
std::optional<ReplayRecord> parseReplayLine(const std::string& line);
void writeEventHeader(std::ostream& output);
void writeEventCsv(std::ostream& output, const MonitorEvent& event);
void printEvent(std::ostream& output, const MonitorEvent& event);

#endif
