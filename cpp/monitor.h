#ifndef SENTRY_MONITOR_H
#define SENTRY_MONITOR_H

#include "sensor_reading.h"
#include <map>
#include <optional>
#include <string>
#include <vector>

struct MonitorConfig {
    double minDistanceMeters = 0.02;
    double maxDistanceMeters = 4.0;
    double zoneMeters = 1.0;
    long long requiredDurationMs = 200;
    long long maxSampleGapMs = 500;
    long long missingAfterMs = 1000;
};

struct SensorDefinition {
    std::string sensorId;
    MonitorConfig config;
};

enum class SensorHealth { Unknown, Healthy, Invalid, Missing };
enum class ZoneStatus { Unknown, Inside, Outside };
enum class EventType {
    Checking, AlertStarted, Inside, Outside, AlertCleared,
    SensorError, SensorMissing, SensorRecovered, InputRejected
};

struct MonitorEvent {
    long long timestampMs = 0;
    std::string sensorId;
    EventType type = EventType::Checking;
    std::optional<double> distanceMeters;
    ReadingValidity validity = ReadingValidity::Unknown;
    SensorHealth health = SensorHealth::Unknown;
    ZoneStatus zone = ZoneStatus::Unknown;
    bool alertActive = false;
    long long nearDurationMs = 0;
    std::string message;
};

struct SensorState {
    std::optional<long long> lastReadingMs;
    std::optional<long long> nearSinceMs;
    SensorHealth health = SensorHealth::Unknown;
    ZoneStatus zone = ZoneStatus::Unknown;
    bool alertActive = false;
};

// One common, nondecreasing session clock; independent state for each sensor.
// Single-threaded: an adapter must serialize calls to process/advanceTime.
class Monitor {
public:
    explicit Monitor(MonitorConfig config = {});
    // Expect a sensor from the current session time, without inventing a reading.
    // Copies its settings; invalid definitions and existing IDs throw invalid_argument.
    void registerSensor(SensorDefinition definition);
    std::vector<MonitorEvent> process(SensorReading reading);
    std::vector<MonitorEvent> advanceTime(long long timestampMs);
    const SensorState* stateFor(const std::string& sensorId) const;

private:
    struct SensorRecord {
        MonitorConfig config;
        long long registeredAtMs;
        SensorState state;
    };

    MonitorConfig config_;
    long long clockMs_ = 0;
    std::map<std::string, SensorRecord> sensors_;
};

bool validSensorId(const std::string& sensorId);
const char* eventName(EventType value);
const char* healthName(SensorHealth value);
const char* zoneName(ZoneStatus value);
const char* validityName(ReadingValidity value);

#endif
