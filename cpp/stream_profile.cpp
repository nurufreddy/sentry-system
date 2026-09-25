#include "stream_profile.h"

#include "replay.h"

#include <charconv>
#include <cmath>
#include <limits>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>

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
    if (text.empty() || result.ec != std::errc{} || result.ptr != text.data() + text.size() || value < 0) {
        throw std::invalid_argument("Expected a nonnegative integer in milliseconds");
    }
    return value;
}

std::vector<double> distances(const std::string& text) {
    std::vector<double> values;
    if (text.empty()) return values; // A registered sensor may remain silent.
    std::istringstream input(text);
    std::string item;
    while (std::getline(input, item, ',')) {
        item = trim(item);
        std::size_t consumed = 0;
        double value = 0;
        try {
            value = std::stod(item, &consumed);
        } catch (const std::exception&) {
            throw std::invalid_argument("Invalid distance sequence");
        }
        if (item.empty() || consumed != item.size() || !std::isfinite(value)) {
            throw std::invalid_argument("Distances must be finite numbers in meters");
        }
        values.push_back(value);
        if (values.size() > 32) throw std::invalid_argument("At most 32 readings per sensor");
    }
    if (text.back() == ',') throw std::invalid_argument("Trailing comma in distance sequence");
    return values;
}

struct SourceSection {
    SimulatedSensorConfig config;
    std::set<std::string> keys;
};
}

StreamProfile defaultStreamProfile() {
    return {"two-sensor", MonitorConfig{},
            {SimulatedSensorConfig{},
             SimulatedSensorConfig{"south", {2.5, 2.4, 2.3, 2.2, 2.1, 2.0, 2.2, 2.4}, 0, 250}}};
}

StreamProfile loadStreamProfile(std::istream& input) {
    StreamProfile profile;
    std::vector<SourceSection> sections;
    std::set<std::string> sectionNames;
    std::set<std::string> monitorKeys;
    std::string section;
    std::ostringstream monitorSettings;
    bool hasProfile = false;
    bool hasMonitor = false;
    std::string line;
    std::size_t lineNumber = 0;
    std::size_t totalBytes = 0;
    while (std::getline(input, line)) {
        ++lineNumber;
        totalBytes += line.size() + 1;
        if (totalBytes > 65536) throw std::invalid_argument("Profile file exceeds 64 KiB");
        line = trim(line.substr(0, line.find('#')));
        if (line.empty()) continue;
        try {
            if (line.front() == '[') {
                if (line.back() != ']') throw std::invalid_argument("Expected a complete section header");
                section = line.substr(1, line.size() - 2);
                if (section == "profile") {
                    if (hasProfile) throw std::invalid_argument("Duplicate profile section");
                    hasProfile = true;
                } else if (section == "monitor") {
                    if (hasMonitor) throw std::invalid_argument("Duplicate monitor section");
                    hasMonitor = true;
                } else if (section.rfind("sensor ", 0) == 0) {
                    const std::string sensorId = section.substr(7);
                    if (!validSensorId(sensorId)) throw std::invalid_argument("Invalid sensor ID");
                    if (!sectionNames.insert(sensorId).second) throw std::invalid_argument("Duplicate sensor ID");
                    if (sections.size() == 8) throw std::invalid_argument("At most eight sensors per profile");
                    SourceSection source;
                    source.config.sensorId = sensorId;
                    source.config.distancesMeters.clear();
                    sections.push_back(std::move(source));
                } else {
                    throw std::invalid_argument("Unknown section");
                }
                continue;
            }
            const auto separator = line.find('=');
            if (separator == std::string::npos) throw std::invalid_argument("Expected key=value");
            const std::string key = trim(line.substr(0, separator));
            const std::string value = trim(line.substr(separator + 1));
            if (section == "profile") {
                if (key != "id" || !profile.id.empty()) throw std::invalid_argument("Expected one profile id");
                if (!validSensorId(value)) throw std::invalid_argument("Invalid profile ID");
                profile.id = value;
            } else if (section == "monitor") {
                if (!monitorKeys.insert(key).second) throw std::invalid_argument("Duplicate monitor key");
                monitorSettings << key << '=' << value << '\n';
            } else if (section.rfind("sensor ", 0) == 0) {
                auto& source = sections.back();
                if (!source.keys.insert(key).second) throw std::invalid_argument("Duplicate sensor key");
                if (key == "first_reading_ms") source.config.firstReadingMs = integer(value);
                else if (key == "sample_interval_ms") source.config.sampleIntervalMs = integer(value);
                else if (key == "distances_m") source.config.distancesMeters = distances(value);
                else throw std::invalid_argument("Unknown sensor key");
            } else {
                throw std::invalid_argument("Expected a section before settings");
            }
        } catch (const std::exception& error) {
            throw std::invalid_argument("Profile line " + std::to_string(lineNumber) + ": " + error.what());
        }
    }
    if (input.bad()) throw std::runtime_error("Failed to read stream profile");
    if (!hasProfile || profile.id.empty() || !hasMonitor || sections.empty()) {
        throw std::invalid_argument("Profile requires [profile], [monitor], and at least one [sensor ID]");
    }
    std::istringstream monitorInput(monitorSettings.str());
    profile.monitor = loadConfig(monitorInput);
    if (profile.monitor.missingAfterMs > 4000) {
        throw std::invalid_argument("missing_after_ms must not exceed 4000 for a finite stream");
    }
    for (auto& sectionEntry : sections) {
        if (sectionEntry.keys != std::set<std::string>{"first_reading_ms", "sample_interval_ms", "distances_m"}) {
            throw std::invalid_argument("Each sensor needs first_reading_ms, sample_interval_ms, and distances_m");
        }
        const auto& source = sectionEntry.config;
        if (source.firstReadingMs > 10000 || source.sampleIntervalMs < 50 || source.sampleIntervalMs > 2000) {
            throw std::invalid_argument("Sensor timing is outside the finite stream limits");
        }
        const auto count = source.distancesMeters.size();
        const auto finalDue = source.firstReadingMs + (count ? (count - 1) * source.sampleIntervalMs : 0);
        if (finalDue + profile.monitor.missingAfterMs > 12000) {
            throw std::invalid_argument("Sensor sequence exceeds the 12 second session bound");
        }
        // The adapter owns its own ID and timing validation; the monitor validates its settings.
        SimulatedSensor checked(source);
        profile.sources.push_back(std::move(sectionEntry.config));
    }
    return profile;
}
