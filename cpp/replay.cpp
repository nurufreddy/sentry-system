#include "replay.h"

#include <charconv>
#include <cmath>
#include <iomanip>
#include <istream>
#include <ostream>
#include <set>
#include <sstream>
#include <stdexcept>
#include <vector>

namespace {
std::string trim(const std::string& text) {
    const auto first = text.find_first_not_of(" \t\r\n");
    if (first == std::string::npos) return {};
    const auto last = text.find_last_not_of(" \t\r\n");
    return text.substr(first, last - first + 1);
}

long long integer(const std::string& text) {
    long long value = 0;
    const auto result = std::from_chars(text.data(), text.data() + text.size(), value);
    if (result.ec != std::errc{} || result.ptr != text.data() + text.size() || value < 0) {
        throw std::invalid_argument("Expected a nonnegative integer in milliseconds");
    }
    return value;
}

double number(const std::string& text) {
    std::size_t consumed = 0;
    const double value = std::stod(text, &consumed);
    if (consumed != text.size()) throw std::invalid_argument("Invalid distance or configuration number");
    return value;
}

void applyConfigSetting(MonitorConfig& config, const std::string& line,
                        std::set<std::string>& seen) {
    const auto separator = line.find('=');
    if (separator == std::string::npos) throw std::invalid_argument("Expected key=value");
    const auto key = trim(line.substr(0, separator));
    const auto value = trim(line.substr(separator + 1));
    if (!seen.insert(key).second) throw std::invalid_argument("Duplicate key: " + key);
    if (key == "min_distance_m") config.minDistanceMeters = number(value);
    else if (key == "max_distance_m") config.maxDistanceMeters = number(value);
    else if (key == "zone_m") config.zoneMeters = number(value);
    else if (key == "required_duration_ms") config.requiredDurationMs = integer(value);
    else if (key == "max_sample_gap_ms") config.maxSampleGapMs = integer(value);
    else if (key == "missing_after_ms") config.missingAfterMs = integer(value);
    else throw std::invalid_argument("Unknown key: " + key);
}

std::string csvQuote(const std::string& text) {
    std::string result = "\"";
    for (char c : text) {
        if (c == '"') result += '"';
        result += c;
    }
    return result + '"';
}
}

MonitorConfig loadConfig(std::istream& input) {
    MonitorConfig config;
    std::set<std::string> seen;
    std::string line;
    std::size_t lineNumber = 0;
    while (std::getline(input, line)) {
        ++lineNumber;
        line = trim(line.substr(0, line.find('#')));
        if (line.empty()) continue;
        try {
            applyConfigSetting(config, line, seen);
        } catch (const std::exception& error) {
            throw std::invalid_argument("Config line " + std::to_string(lineNumber) + ": " + error.what());
        }
    }
    if (input.bad()) throw std::runtime_error("Failed to read configuration");
    Monitor checked(config); // Validate relationships as well as individual values.
    return config;
}

std::vector<SensorDefinition> loadSensorRegistry(std::istream& input, MonitorConfig defaults) {
    try {
        Monitor checked(defaults);
    } catch (const std::exception& error) {
        throw std::invalid_argument("Sensor registry line 0: Invalid defaults: " + std::string(error.what()));
    }

    std::vector<SensorDefinition> definitions;
    std::vector<std::size_t> sectionLines;
    std::set<std::string> sensorIds;
    std::set<std::string> seenKeys;
    std::string line;
    std::size_t lineNumber = 0;
    while (std::getline(input, line)) {
        ++lineNumber;
        line = trim(line.substr(0, line.find('#')));
        if (line.empty()) continue;
        try {
            if (line.front() == '[') {
                if (line.back() != ']') throw std::invalid_argument("Expected [sensor_id] section header");
                const auto id = line.substr(1, line.size() - 2);
                if (!validSensorId(id)) {
                    throw std::invalid_argument("Invalid sensor ID (use 1-64 letters, digits, _ or -)");
                }
                if (!sensorIds.insert(id).second) throw std::invalid_argument("Duplicate sensor ID: " + id);
                definitions.push_back({id, defaults});
                sectionLines.push_back(lineNumber);
                seenKeys.clear();
            } else {
                if (definitions.empty()) throw std::invalid_argument("Expected [sensor_id] before settings");
                applyConfigSetting(definitions.back().config, line, seenKeys);
            }
        } catch (const std::exception& error) {
            throw std::invalid_argument("Sensor registry line " + std::to_string(lineNumber) + ": " + error.what());
        }
    }
    if (input.bad()) {
        throw std::runtime_error("Sensor registry line " + std::to_string(lineNumber + 1) + ": Failed to read registry");
    }
    // Check completed sections so valid overrides need not be written in a particular order.
    for (std::size_t i = 0; i < definitions.size(); ++i) {
        try {
            Monitor checked(definitions[i].config);
        } catch (const std::exception& error) {
            throw std::invalid_argument("Sensor registry line " + std::to_string(sectionLines[i]) +
                                        ": Sensor " + definitions[i].sensorId + ": " + error.what());
        }
    }
    return definitions;
}

std::optional<ReplayRecord> parseReplayLine(const std::string& original) {
    std::istringstream input(original.substr(0, original.find('#')));
    std::vector<std::string> fields;
    std::string field;
    while (input >> field) fields.push_back(field);
    if (fields.empty()) return std::nullopt;
    ReplayRecord record;
    if (fields[0] == "TICK") {
        if (fields.size() != 2) throw std::invalid_argument("Expected TICK timestamp_ms");
        record.timestampMs = integer(fields[1]);
    } else {
        if (fields.size() != 3) throw std::invalid_argument("Expected timestamp_ms sensor_id distance_m");
        record.timestampMs = integer(fields[0]);
        if (!validSensorId(fields[1])) throw std::invalid_argument("Invalid sensor ID (use 1-64 letters, digits, _ or -)");
        record.reading = SensorReading{fields[1], record.timestampMs, number(fields[2])};
    }
    return record;
}

void writeEventHeader(std::ostream& output) {
    output << "timestamp_ms,sensor_id,event,distance_m,validity,health,zone,alert_active,near_duration_ms,message\n";
}

void writeEventCsv(std::ostream& output, const MonitorEvent& event) {
    output << event.timestampMs << ',' << csvQuote(event.sensorId) << ',' << eventName(event.type) << ',';
    if (event.distanceMeters) output << std::setprecision(17) << *event.distanceMeters;
    output << ',' << validityName(event.validity) << ',' << healthName(event.health)
           << ',' << zoneName(event.zone) << ',' << (event.alertActive ? "true" : "false")
           << ',' << event.nearDurationMs << ',' << csvQuote(event.message) << '\n';
}

void printEvent(std::ostream& output, const MonitorEvent& event) {
    output << '[' << event.timestampMs << " ms] " << event.sensorId << ' '
           << eventName(event.type) << " | health=" << healthName(event.health)
           << " zone=" << zoneName(event.zone)
           << " alert=" << (event.alertActive ? "on" : "off");
    if (event.distanceMeters) output << " distance=" << *event.distanceMeters << " m";
    output << " | " << event.message << '\n';
}
