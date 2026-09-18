#include "detector.h"
#include "monitor.h"
#include "replay.h"

#include <cassert>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>

#ifdef NDEBUG
#error "Build the test runner with assertions enabled (omit -DNDEBUG)."
#endif

using std::cout;
using std::string;

void runLegacyTests() {
    // Accept both range endpoints and a typical measurement.
    assert(validateDistance(0.02) == ReadingValidity::Valid);
    assert(validateDistance(0.8) == ReadingValidity::Valid);
    assert(validateDistance(4.0) == ReadingValidity::Valid);

    // Reject values beyond either endpoint.
    assert(validateDistance(0.01) == ReadingValidity::OutOfRange);
    assert(validateDistance(4.01) == ReadingValidity::OutOfRange);
    assert(validateDistance(129.0) == ReadingValidity::OutOfRange);

    // Special floating-point values are not usable distances.
    assert(validateDistance(std::numeric_limits<double>::quiet_NaN())
           == ReadingValidity::NonFinite);
    assert(validateDistance(std::numeric_limits<double>::infinity())
           == ReadingValidity::NonFinite);
    assert(validateDistance(-std::numeric_limits<double>::infinity())
           == ReadingValidity::NonFinite);

    int count = 0;
    bool active = false;
    string result;
    SensorReading reading;
    reading.sensorId = "test-front";
    reading.timestampMs = 500;
    assert(reading.validity == ReadingValidity::Unknown);

    // One nearby reading must not start an alert.
    reading.distanceMeters = 0.8;
    processReading(reading, count, active);
    assert(reading.validity == ReadingValidity::Valid);
    assert(reading.sensorId == "test-front");
    assert(reading.timestampMs == 500);
    assert(reading.distanceMeters == 0.8);
    assert(count == 1);
    assert(active == false);

    // An outside reading must reset the count.
    reading.distanceMeters = 2.0;
    processReading(reading, count, active);
    assert(count == 0);
    assert(active == false);

    // Two nearby readings must still leave the alert off.
    reading.distanceMeters = 0.8;
    processReading(reading, count, active);
    reading.distanceMeters = 0.7;
    processReading(reading, count, active);
    assert(count == 2);
    assert(active == false);

    // The third nearby reading must start the alert.
    reading.distanceMeters = 0.6;
    result = processReading(reading, count, active);
    assert(count == 3);
    assert(active == true);
    assert(result == "ALERT STARTED: Sustained nearby detection");

    // Further nearby readings must not restart the alert.
    reading.distanceMeters = 0.5;
    result = processReading(reading, count, active);
    assert(count == 3);
    assert(active == true);
    assert(result == "Object remains inside monitoring zone");

    // An invalid reading must not clear an existing alert.
    reading.distanceMeters = 129.0;
    result = processReading(reading, count, active);
    assert(reading.validity == ReadingValidity::OutOfRange);
    assert(count == 0);
    assert(active == true);
    assert(result == "SENSOR ERROR: Zone status unknown");

    // A valid outside reading must clear the alert.
    reading.distanceMeters = 2.0;
    result = processReading(reading, count, active);
    assert(count == 0);
    assert(active == false);
    assert(result == "ALERT CLEARED: Object outside monitoring zone");

    // Exactly 1 meter is outside our alert zone.
    reading.distanceMeters = 1.0;
    result = processReading(reading, count, active);
    assert(count == 0);
    assert(active == false);
    assert(result == "Object outside monitoring zone");

    // Invalid data breaks a pending streak and preserves an active alert.
    const double invalidDistances[] = {
        0.01,
        129.0,
        std::numeric_limits<double>::quiet_NaN(),
        std::numeric_limits<double>::infinity(),
        -std::numeric_limits<double>::infinity()
    };

    for (double invalidDistance : invalidDistances) {
        count = 2;
        active = false;
        reading.distanceMeters = invalidDistance;
        result = processReading(reading, count, active);
        assert(reading.validity == validateDistance(invalidDistance));
        assert(count == 0);
        assert(active == false);
        assert(result == "SENSOR ERROR: Zone status unknown");

        // A fresh valid nearby reading starts a new streak.
        reading.distanceMeters = 0.8;
        processReading(reading, count, active);
        assert(reading.validity == ReadingValidity::Valid);
        assert(count == 1);
        assert(active == false);

        count = 3;
        active = true;
        reading.distanceMeters = invalidDistance;
        result = processReading(reading, count, active);
        assert(count == 0);
        assert(active == true);
        assert(result == "SENSOR ERROR: Zone status unknown");

        reading.distanceMeters = 2.0;
        result = processReading(reading, count, active);
        assert(count == 0);
        assert(active == false);
        assert(result == "ALERT CLEARED: Object outside monitoring zone");
    }

    cout << "Legacy monitor checks passed.\n";
}

namespace {
void check(bool condition, const string& message) {
    if (!condition) throw std::runtime_error("Test failed: " + message);
}

SensorReading sample(long long time, double distance, const string& id = "front") {
    return SensorReading{id, time, distance};
}

bool hasEvent(const std::vector<MonitorEvent>& events, EventType type) {
    for (const auto& event : events) if (event.type == type) return true;
    return false;
}

template <typename Function>
void mustThrow(Function function, const string& message) {
    bool threw = false;
    try { function(); } catch (const std::exception&) { threw = true; }
    check(threw, message);
}

void runDurationTests() {
    Monitor monitor;
    check(monitor.process(sample(0, 0.8)).back().type == EventType::Checking, "first near sample");
    monitor.process(sample(10, 0.7));
    check(monitor.process(sample(20, 0.6)).back().type == EventType::Checking,
          "three rapid readings cannot substitute for duration");
    check(monitor.process(sample(199, 0.6)).back().type == EventType::Checking, "before duration threshold");
    auto events = monitor.process(sample(200, 0.6));
    check(events.back().type == EventType::AlertStarted, "inclusive duration threshold");
    check(events.back().nearDurationMs == 200 && events.back().alertActive, "structured alert fields");
    check(monitor.process(sample(201, 0.6)).back().type == EventType::Inside, "no repeated alert start");
    events = monitor.process(sample(202, 129));
    check(events.back().type == EventType::SensorError && events.back().alertActive, "invalid preserves alert");
    check(events.back().zone == ZoneStatus::Unknown, "invalid zone unknown");
    events = monitor.process(sample(203, 1.0));
    check(hasEvent(events, EventType::SensorRecovered), "valid recovery event");
    check(events.back().type == EventType::AlertCleared && !events.back().alertActive,
          "exact zone boundary clears alert");

    // Range endpoints are accepted independently of the alert boundary.
    Monitor endpoints;
    check(endpoints.process(sample(0, 0.02)).back().validity == ReadingValidity::Valid, "minimum inclusive");
    check(endpoints.process(sample(1, 4.0)).back().type == EventType::Outside, "maximum inclusive");

    Monitor independent;
    independent.process(sample(0, 0.8, "front"));
    independent.process(sample(0, 0.8, "rear"));
    independent.process(sample(100, 2.0, "rear"));
    independent.process(sample(200, 0.8, "front"));
    check(independent.stateFor("front")->alertActive, "front has independent timer");
    check(!independent.stateFor("rear")->alertActive, "rear stays clear");

    Monitor gap;
    gap.process(sample(0, 0.8));
    check(gap.process(sample(501, 0.8)).back().type == EventType::Checking, "long gap restarts timer");
    check(gap.process(sample(701, 0.8)).back().type == EventType::AlertStarted, "new streak after gap");
    Monitor allowedGap;
    allowedGap.process(sample(0, 0.8));
    check(allowedGap.process(sample(500, 0.8)).back().type == EventType::AlertStarted,
          "maximum permitted gap inclusive");

    Monitor missing;
    missing.process(sample(0, 0.8));
    missing.process(sample(200, 0.8));
    check(missing.advanceTime(1199).empty(), "not missing before timeout");
    check(missing.stateFor("front")->zone == ZoneStatus::Unknown, "stale samples lose zone certainty");
    events = missing.advanceTime(1200);
    check(events.size() == 1 && events[0].type == EventType::SensorMissing, "timeout inclusive");
    check(events[0].alertActive && events[0].zone == ZoneStatus::Unknown, "missing preserves alert");
    check(missing.advanceTime(1500).empty(), "missing event emitted once");
    events = missing.process(sample(1501, 0.8));
    check(hasEvent(events, EventType::SensorRecovered) && events.back().type == EventType::Inside,
          "recovery inside preserves original alert");
    check(missing.process(sample(1502, 2.0)).back().type == EventType::AlertCleared, "recovery outside clears");

    Monitor pending;
    pending.process(sample(0, 0.8));
    pending.advanceTime(1000);
    events = pending.process(sample(1001, 0.8));
    check(events.back().type == EventType::Checking && !events.back().alertActive,
          "silence cannot complete pending duration");

    // All invalid distance classes break a streak and preserve active alerts.
    for (double distance : {0.01, 4.01, std::numeric_limits<double>::quiet_NaN(),
                            std::numeric_limits<double>::infinity(),
                            -std::numeric_limits<double>::infinity()}) {
        Monitor invalid;
        invalid.process(sample(0, 0.8));
        events = invalid.process(sample(100, distance));
        check(events.back().type == EventType::SensorError && !events.back().alertActive, "bad distance pending");
        check(invalid.process(sample(200, 0.8)).back().type == EventType::Checking, "invalid breaks duration");
        invalid.process(sample(400, 0.8));
        events = invalid.process(sample(401, distance));
        check(events.back().alertActive && events.back().zone == ZoneStatus::Unknown, "bad distance active");
        check(invalid.advanceTime(1401).back().type == EventType::SensorMissing, "invalid sensor can go missing");
    }

    Monitor timestamps;
    timestamps.process(sample(0, 0.8));
    timestamps.process(sample(200, 0.8));
    for (long long time : {-1LL, 100LL, 200LL}) {
        events = timestamps.process(sample(time, 2.0));
        check(events.back().type == EventType::InputRejected, "bad timestamp rejected");
        check(timestamps.stateFor("front")->alertActive && *timestamps.stateFor("front")->lastReadingMs == 200,
              "rejected timestamp cannot clear alert or refresh clock");
    }
    events = timestamps.process(sample(10000, 2.0, "bad,id"));
    check(events.back().type == EventType::InputRejected && !timestamps.stateFor("bad,id"), "bad ID no state");
    check(timestamps.process(sample(201, 2.0)).back().type == EventType::AlertCleared, "bad ID did not advance clock");
    mustThrow([&] { timestamps.advanceTime(0); }, "backward tick rejected");
    Monitor negative;
    mustThrow([&] { negative.advanceTime(-1); }, "negative tick rejected");

    Monitor extreme;
    const auto maximum = std::numeric_limits<long long>::max();
    extreme.process(sample(maximum - 200, 0.8));
    check(extreme.process(sample(maximum, 0.8)).back().type == EventType::AlertStarted, "large clock arithmetic");

    MonitorConfig longRange;
    longRange.maxDistanceMeters = 10000;
    longRange.zoneMeters = 6000;
    Monitor simulated(longRange);
    simulated.process(sample(0, 5500));
    check(simulated.process(sample(200, 5500)).back().type == EventType::AlertStarted, "configured simulation zone");
    check(simulated.process(sample(201, 6000)).back().type == EventType::AlertCleared, "configured boundary");
    check(simulated.process(sample(202, 10001)).back().type == EventType::SensorError, "configured max range");
}

void runReplayTests() {
    check(!parseReplayLine("  # empty"), "comments");
    const auto record = parseReplayLine("100 front 0.8 # note\r");
    check(record && record->reading && record->timestampMs == 100 && record->reading->sensorId == "front", "reading parse");
    check(!parseReplayLine("TICK 1000")->reading, "tick parse");
    check(parseReplayLine("0 front nan")->reading.has_value(), "nonfinite routed to validator");
    for (const string& line : {"-1 front 1", "0 front 1 extra", "0 front", "TICK", "TICK 1 extra",
                               "0.5 front 1", "0 bad,id 1", "0 front 1oops", "TICK 999999999999999999999999"}) {
        mustThrow([&] { parseReplayLine(line); }, "malformed replay: " + line);
    }
    std::istringstream validConfig("max_distance_m=10000\nzone_m=6000\nrequired_duration_ms=1000\n");
    const auto config = loadConfig(validConfig);
    check(config.maxDistanceMeters == 10000 && config.zoneMeters == 6000 && config.requiredDurationMs == 1000,
          "configuration overrides");
    for (const string& contents : {"zone_m=nan", "zone_m=0", "max_distance_m=0.01", "oops=1",
                                  "required_duration_ms=0", "max_sample_gap_ms=0", "missing_after_ms=500",
                                  "zone_m=1\nzone_m=2", "required_duration_ms=1.5", "zone_m=2garbage"}) {
        mustThrow([&] { std::istringstream input(contents); loadConfig(input); }, "bad config: " + contents);
    }
    Monitor monitor;
    auto event = monitor.process(sample(0, 0.8)).back();
    event.message = "test, \"quoted\"";
    std::ostringstream csv;
    writeEventHeader(csv);
    writeEventCsv(csv, event);
    check(csv.str().find("\"test, \"\"quoted\"\"\"") != string::npos, "CSV escaping");
}
}

void runTests() {
    runLegacyTests();
    runDurationTests();
    runReplayTests();
    cout << "All monitor checks passed (legacy, duration, health, replay, configuration).\n";
}
