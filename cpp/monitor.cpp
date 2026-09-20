#include "monitor.h"
#include "detector.h"

#include <cmath>
#include <stdexcept>
#include <utility>

namespace {
void validateConfig(const MonitorConfig& config) {
    if (!std::isfinite(config.minDistanceMeters) ||
        !std::isfinite(config.maxDistanceMeters) ||
        !std::isfinite(config.zoneMeters) ||
        config.minDistanceMeters < 0 ||
        config.maxDistanceMeters <= config.minDistanceMeters ||
        config.zoneMeters <= config.minDistanceMeters ||
        config.zoneMeters > config.maxDistanceMeters ||
        config.requiredDurationMs <= 0 || config.maxSampleGapMs <= 0 ||
        config.missingAfterMs <= config.maxSampleGapMs) {
        throw std::invalid_argument("Invalid monitor configuration: require finite ordered ranges, "
                                    "positive durations, and missing_after_ms > max_sample_gap_ms");
    }
}

MonitorEvent eventFor(long long time, const std::string& id, EventType type,
                      const SensorState& state, const std::string& message) {
    MonitorEvent event;
    event.timestampMs = time;
    event.sensorId = id;
    event.type = type;
    event.health = state.health;
    event.zone = state.zone;
    event.alertActive = state.alertActive;
    event.message = message;
    return event;
}
}

bool validSensorId(const std::string& id) {
    if (id.empty() || id.size() > 64) return false;
    for (char c : id) {
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
              (c >= '0' && c <= '9') || c == '_' || c == '-')) return false;
    }
    return true;
}

Monitor::Monitor(MonitorConfig config) : config_(config) {
    validateConfig(config_);
}

void Monitor::registerSensor(SensorDefinition definition) {
    if (!validSensorId(definition.sensorId)) {
        throw std::invalid_argument("Invalid sensor ID");
    }
    if (sensors_.find(definition.sensorId) != sensors_.end()) {
        throw std::invalid_argument("Sensor already registered: " + definition.sensorId);
    }
    validateConfig(definition.config);
    sensors_.emplace(definition.sensorId, SensorRecord{definition.config, clockMs_, {}});
}

const SensorState* Monitor::stateFor(const std::string& id) const {
    const auto it = sensors_.find(id);
    return it == sensors_.end() ? nullptr : &it->second.state;
}

std::vector<MonitorEvent> Monitor::advanceTime(long long timestampMs) {
    if (timestampMs < clockMs_) {
        throw std::invalid_argument("Session time must be nonnegative and never move backward");
    }
    clockMs_ = timestampMs;
    std::vector<MonitorEvent> events;
    for (auto& entry : sensors_) {
        const std::string& id = entry.first;
        SensorRecord& sensor = entry.second;
        SensorState& state = sensor.state;
        const long long gap = timestampMs - state.lastReadingMs.value_or(sensor.registeredAtMs);
        if (gap > sensor.config.maxSampleGapMs) {
            state.nearSinceMs.reset();
            state.zone = ZoneStatus::Unknown;
        }
        if (gap >= sensor.config.missingAfterMs && state.health != SensorHealth::Missing) {
            state.health = SensorHealth::Missing;
            state.zone = ZoneStatus::Unknown;
            events.push_back(eventFor(timestampMs, id, EventType::SensorMissing, state,
                                      "No readings within timeout; zone status unknown"));
        }
    }
    return events;
}

std::vector<MonitorEvent> Monitor::process(SensorReading reading) {
    const SensorState* previous = stateFor(reading.sensorId);
    if (!validSensorId(reading.sensorId) || reading.timestampMs < clockMs_ ||
        (previous && previous->lastReadingMs && reading.timestampMs <= *previous->lastReadingMs)) {
        const SensorState unchanged = previous ? *previous : SensorState{};
        // Rejected input cannot advance the clock, clear alerts, or refresh health.
        return {eventFor(reading.timestampMs, reading.sensorId, EventType::InputRejected,
                         unchanged, "Invalid sensor ID, backward time, or duplicate sensor timestamp")};
    }

    auto events = advanceTime(reading.timestampMs);
    // Replay inputs can still discover new sensors using the monitor's default settings.
    if (!previous) registerSensor({reading.sensorId, config_});
    SensorRecord& sensor = sensors_.at(reading.sensorId);
    SensorState& state = sensor.state;
    const MonitorConfig& config = sensor.config;
    const SensorHealth priorHealth = state.health;
    state.lastReadingMs = reading.timestampMs;
    reading.validity = validateDistance(reading.distanceMeters,
                                       config.minDistanceMeters, config.maxDistanceMeters);

    if (reading.validity != ReadingValidity::Valid) {
        state.health = SensorHealth::Invalid;
        state.zone = ZoneStatus::Unknown;
        state.nearSinceMs.reset();
        auto event = eventFor(reading.timestampMs, reading.sensorId, EventType::SensorError,
                              state, "Invalid distance; zone status unknown");
        event.distanceMeters = reading.distanceMeters;
        event.validity = reading.validity;
        events.push_back(std::move(event));
        return events;
    }

    state.health = SensorHealth::Healthy;
    state.zone = reading.distanceMeters < config.zoneMeters ? ZoneStatus::Inside : ZoneStatus::Outside;
    if (priorHealth == SensorHealth::Invalid || priorHealth == SensorHealth::Missing) {
        auto recovered = eventFor(reading.timestampMs, reading.sensorId, EventType::SensorRecovered,
                                  state, "Valid measurements resumed");
        recovered.validity = ReadingValidity::Valid;
        recovered.distanceMeters = reading.distanceMeters;
        events.push_back(std::move(recovered));
    }

    EventType type;
    std::string message;
    long long nearDuration = 0;
    if (state.zone == ZoneStatus::Inside) {
        if (!state.nearSinceMs) state.nearSinceMs = reading.timestampMs;
        nearDuration = reading.timestampMs - *state.nearSinceMs;
        if (!state.alertActive && nearDuration >= config.requiredDurationMs) {
            state.alertActive = true;
            type = EventType::AlertStarted;
            message = "Sustained nearby detection";
        } else if (state.alertActive) {
            type = EventType::Inside;
            message = "Object remains inside monitoring zone";
        } else {
            type = EventType::Checking;
            message = "Waiting for required nearby duration";
        }
    } else {
        state.nearSinceMs.reset();
        type = state.alertActive ? EventType::AlertCleared : EventType::Outside;
        state.alertActive = false;
        message = "Object outside monitoring zone";
    }

    auto event = eventFor(reading.timestampMs, reading.sensorId, type, state, message);
    event.distanceMeters = reading.distanceMeters;
    event.validity = reading.validity;
    event.nearDurationMs = nearDuration;
    events.push_back(std::move(event));
    return events;
}

const char* eventName(EventType value) {
    switch (value) {
        case EventType::Checking: return "CHECKING";
        case EventType::AlertStarted: return "ALERT_STARTED";
        case EventType::Inside: return "INSIDE";
        case EventType::Outside: return "OUTSIDE";
        case EventType::AlertCleared: return "ALERT_CLEARED";
        case EventType::SensorError: return "SENSOR_ERROR";
        case EventType::SensorMissing: return "SENSOR_MISSING";
        case EventType::SensorRecovered: return "SENSOR_RECOVERED";
        case EventType::InputRejected: return "INPUT_REJECTED";
    }
    return "UNKNOWN";
}

const char* healthName(SensorHealth value) {
    switch (value) {
        case SensorHealth::Unknown: return "UNKNOWN";
        case SensorHealth::Healthy: return "HEALTHY";
        case SensorHealth::Invalid: return "INVALID";
        case SensorHealth::Missing: return "MISSING";
    }
    return "UNKNOWN";
}

const char* zoneName(ZoneStatus value) {
    switch (value) {
        case ZoneStatus::Unknown: return "UNKNOWN";
        case ZoneStatus::Inside: return "INSIDE";
        case ZoneStatus::Outside: return "OUTSIDE";
    }
    return "UNKNOWN";
}

const char* validityName(ReadingValidity value) {
    switch (value) {
        case ReadingValidity::Unknown: return "UNKNOWN";
        case ReadingValidity::Valid: return "VALID";
        case ReadingValidity::OutOfRange: return "OUT_OF_RANGE";
        case ReadingValidity::NonFinite: return "NON_FINITE";
    }
    return "UNKNOWN";
}
