#include "detector.h"
#include "lw20_ascii.h"
#include "lw20_mock.h"
#include "monitor.h"
#include "replay.h"
#include "simulated_sensor.h"

#include <cassert>
#include <cmath>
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

void runRegistrationTests() {
    Monitor silent;
    silent.registerSensor({"north", MonitorConfig{}});
    const auto* north = silent.stateFor("north");
    check(north && north->health == SensorHealth::Unknown && north->zone == ZoneStatus::Unknown,
          "registration creates an expected sensor with unknown condition");
    check(!north->lastReadingMs && !north->nearSinceMs && !north->alertActive,
          "registration is not a measurement or nearby observation");
    check(silent.advanceTime(999).empty() && north->health == SensorHealth::Unknown,
          "never-reported sensor remains unknown before its deadline");
    auto events = silent.advanceTime(1000);
    check(events.size() == 1 && events[0].type == EventType::SensorMissing &&
              events[0].sensorId == "north" && events[0].timestampMs == 1000,
          "never-reported sensor becomes missing exactly at its deadline");
    check(!events[0].distanceMeters && events[0].validity == ReadingValidity::Unknown &&
              events[0].health == SensorHealth::Missing && events[0].zone == ZoneStatus::Unknown &&
              !events[0].alertActive && !north->lastReadingMs,
          "missing event does not invent a measurement or alert");
    check(silent.advanceTime(1100).empty(), "never-reported missing event emitted only once");
    events = silent.process(sample(1100, 0.8, "north"));
    check(hasEvent(events, EventType::SensorRecovered) && events.back().type == EventType::Checking &&
              events.back().nearDurationMs == 0 && north->health == SensorHealth::Healthy,
          "first valid reading recovers a missing registered sensor and starts a fresh duration");
    check(silent.process(sample(1300, 0.8, "north")).back().type == EventType::AlertStarted,
          "registration time contributes no nearby detection duration");

    Monitor immediate;
    immediate.registerSensor({"front", MonitorConfig{}});
    events = immediate.process(sample(0, 0.8));
    check(events.size() == 1 && events[0].type == EventType::Checking &&
              immediate.stateFor("front")->lastReadingMs == 0,
          "first measurement at registration time is accepted without a false recovery");

    Monitor deadline;
    deadline.registerSensor({"front", MonitorConfig{}});
    events = deadline.process(sample(1000, 0.8));
    check(events.size() == 3 && events[0].type == EventType::SensorMissing &&
              events[1].type == EventType::SensorRecovered && events[2].type == EventType::Checking,
          "first valid reading exactly at timeout follows the missing then recovered transition");
    Monitor invalidFirst;
    invalidFirst.registerSensor({"front", MonitorConfig{}});
    events = invalidFirst.process(sample(1000, 129));
    check(events.size() == 2 && events[0].type == EventType::SensorMissing &&
              events[1].type == EventType::SensorError &&
              invalidFirst.stateFor("front")->health == SensorHealth::Invalid,
          "first invalid reading at timeout does not claim sensor recovery");

    Monitor late;
    late.advanceTime(5000);
    late.registerSensor({"late", MonitorConfig{}});
    check(late.advanceTime(5999).empty(), "late registration timeout starts at current session time");
    check(late.advanceTime(6000).back().type == EventType::SensorMissing,
          "late registration reaches its own missing deadline");
    Monitor extreme;
    const auto maximum = std::numeric_limits<long long>::max();
    extreme.advanceTime(maximum - 500);
    extreme.registerSensor({"late", MonitorConfig{}});
    check(extreme.advanceTime(maximum).empty(), "registration deadline beyond clock range cannot overflow");

    // A rejected registration must leave established monitoring behavior intact.
    Monitor protectedMonitor;
    protectedMonitor.registerSensor({"front", MonitorConfig{}});
    protectedMonitor.process(sample(0, 0.8));
    protectedMonitor.process(sample(200, 0.8));
    const auto before = *protectedMonitor.stateFor("front");
    MonitorConfig replacement;
    replacement.zoneMeters = 3.0;
    mustThrow([&] { protectedMonitor.registerSensor({"front", replacement}); },
              "duplicate registered sensor rejected");
    for (const string& id : std::vector<string>{"", "bad,id", "bad id", string(65, 'a')}) {
        mustThrow([&] { protectedMonitor.registerSensor({id, MonitorConfig{}}); },
                  "invalid registration ID rejected");
        check(!protectedMonitor.stateFor(id), "invalid registration creates no sensor");
    }
    MonitorConfig invalid;
    invalid.zoneMeters = std::numeric_limits<double>::quiet_NaN();
    mustThrow([&] { protectedMonitor.registerSensor({"bad-config", invalid}); },
              "invalid sensor configuration rejected");
    check(!protectedMonitor.stateFor("bad-config"), "invalid configuration creates no sensor");
    invalid = MonitorConfig{};
    invalid.missingAfterMs = invalid.maxSampleGapMs;
    mustThrow([&] { protectedMonitor.registerSensor({"bad-timing", invalid}); },
              "invalid registration timing rejected");
    check(!protectedMonitor.stateFor("bad-timing"), "invalid timing creates no sensor");
    const auto& after = *protectedMonitor.stateFor("front");
    check(after.lastReadingMs == before.lastReadingMs && after.nearSinceMs == before.nearSinceMs &&
              after.health == before.health && after.zone == before.zone && after.alertActive,
          "rejected registrations preserve active alert and measurement state");
    check(protectedMonitor.process(sample(201, 2.0)).back().type == EventType::AlertCleared,
          "duplicate registration cannot replace the original zone configuration");
    Monitor discovered;
    discovered.process(sample(0, 0.8));
    discovered.process(sample(200, 0.8));
    mustThrow([&] { discovered.registerSensor({"front", replacement}); },
              "cannot register over an automatically discovered sensor");
    check(discovered.stateFor("front")->alertActive &&
              discovered.process(sample(201, 2.0)).back().type == EventType::AlertCleared,
          "duplicate discovered sensor preserves both alert and original configuration");

    MonitorConfig nearby;
    nearby.minDistanceMeters = 0.1;
    nearby.maxDistanceMeters = 5;
    nearby.zoneMeters = 2;
    nearby.requiredDurationMs = 100;
    nearby.maxSampleGapMs = 150;
    nearby.missingAfterMs = 400;
    MonitorConfig distant;
    distant.minDistanceMeters = 10;
    distant.maxDistanceMeters = 100;
    distant.zoneMeters = 50;
    distant.requiredDurationMs = 300;
    distant.maxSampleGapMs = 350;
    distant.missingAfterMs = 800;
    MonitorConfig defaults;
    defaults.minDistanceMeters = 0.5;
    defaults.maxDistanceMeters = 20;
    defaults.zoneMeters = 10;

    Monitor ranges(defaults);
    ranges.registerSensor({"near", nearby});
    ranges.registerSensor({"far", distant});
    check(ranges.process(sample(0, 0.1, "near")).back().validity == ReadingValidity::Valid &&
              ranges.process(sample(0, 10, "far")).back().validity == ReadingValidity::Valid,
          "each sensor accepts its own minimum distance endpoint");
    check(ranges.process(sample(1, 5, "near")).back().type == EventType::Outside &&
              ranges.process(sample(1, 100, "far")).back().type == EventType::Outside,
          "each sensor accepts its own maximum distance endpoint");
    check(ranges.process(sample(2, 0.09, "near")).back().type == EventType::SensorError &&
              ranges.process(sample(2, 9.9, "far")).back().type == EventType::SensorError,
          "each sensor rejects values below its own minimum");
    check(ranges.process(sample(3, 5.01, "near")).back().type == EventType::SensorError &&
              ranges.process(sample(3, 100.1, "far")).back().type == EventType::SensorError,
          "each sensor rejects values above its own maximum");
    check(ranges.process(sample(4, 2, "near")).back().type == EventType::Outside &&
              ranges.process(sample(4, 50, "far")).back().type == EventType::Outside,
          "each sensor uses its own exclusive monitoring zone");

    Monitor timing(defaults);
    timing.registerSensor({"near", nearby});
    timing.registerSensor({"far", distant});
    timing.process(sample(0, 1, "near"));
    timing.process(sample(0, 40, "far"));
    timing.process(sample(0, 5, "auto"));
    check(timing.process(sample(100, 1, "near")).back().type == EventType::AlertStarted,
          "near sensor uses its shorter duration threshold");
    check(timing.process(sample(100, 40, "far")).back().type == EventType::Checking,
          "far sensor retains its longer duration threshold");
    check(timing.process(sample(100, 5, "auto")).back().type == EventType::Checking &&
              timing.process(sample(200, 5, "auto")).back().type == EventType::AlertStarted,
          "unregistered sensor uses monitor defaults for range, zone and duration");
    check(timing.process(sample(300, 40, "far")).back().type == EventType::AlertStarted,
          "far sensor completes its own duration");
    check(timing.stateFor("near")->zone == ZoneStatus::Unknown &&
              timing.stateFor("far")->zone == ZoneStatus::Inside &&
              timing.stateFor("near")->alertActive,
          "only the sensor beyond its sample gap loses zone certainty and keeps its alert");
    events = timing.advanceTime(500);
    check(events.size() == 1 && events[0].sensorId == "near" &&
              events[0].type == EventType::SensorMissing && events[0].alertActive,
          "near sensor missing timeout uses its own last measurement and configuration");
    timing.advanceTime(650);
    check(timing.stateFor("far")->zone == ZoneStatus::Inside, "sensor-specific maximum gap is inclusive");
    timing.advanceTime(651);
    check(timing.stateFor("far")->zone == ZoneStatus::Unknown &&
              timing.stateFor("auto")->zone == ZoneStatus::Inside,
          "different sample gap settings remain independent");
    events = timing.advanceTime(1100);
    check(events.size() == 1 && events[0].sensorId == "far" &&
              events[0].type == EventType::SensorMissing &&
              timing.stateFor("auto")->health == SensorHealth::Healthy,
          "far sensor timeout does not change the automatically discovered sensor timeout");
    events = timing.advanceTime(1200);
    check(events.size() == 1 && events[0].sensorId == "auto" && events[0].type == EventType::SensorMissing,
          "automatically discovered sensor retains the constructor missing timeout");

    Monitor interrupted(defaults);
    interrupted.registerSensor({"near", nearby});
    interrupted.registerSensor({"far", distant});
    interrupted.process(sample(0, 1, "near"));
    interrupted.process(sample(0, 40, "far"));
    check(interrupted.process(sample(151, 1, "near")).back().type == EventType::Checking,
          "sensor-specific sample gap restarts an unfinished nearby duration");
    interrupted.process(sample(151, 40, "far"));
    check(interrupted.process(sample(251, 1, "near")).back().type == EventType::AlertStarted &&
              interrupted.process(sample(300, 40, "far")).back().type == EventType::AlertStarted,
          "each sensor completes its own uninterrupted nearby duration after a gap");
}

void runSimulatedSensorTests() {
    SimulatedSensor sensor;
    check(!sensor.finished() && !sensor.poll(0) && !sensor.poll(1199),
          "simulated sensor waits for its first delivery without finishing");
    auto reading = sensor.poll(1200);
    check(reading && reading->sensorId == "north" && reading->timestampMs == 1200 &&
              reading->distanceMeters == 0.8 && reading->validity == ReadingValidity::Unknown,
          "adapter supplies an actual timestamp and leaves validation to the monitor");
    check(!sensor.poll(1200) && !sensor.poll(1349),
          "repeated or early polls cannot duplicate the first measurement");
    reading = sensor.poll(1350);
    check(reading && reading->timestampMs == 1350 && reading->distanceMeters == 0.7,
          "next measurement becomes available at the inclusive delivery interval");
    check(!sensor.poll(1499), "third measurement is not available before its interval");
    reading = sensor.poll(1500);
    check(reading && reading->distanceMeters == 0.6 && !sensor.finished(),
          "third nearby measurement leaves the outside measurement pending");
    check(!sensor.poll(1649), "outside measurement waits for its delivery interval");
    reading = sensor.poll(1650);
    check(reading && reading->timestampMs == 1650 && reading->distanceMeters == 2.0 &&
              sensor.finished(),
          "final outside measurement finishes the finite scenario");
    check(!sensor.poll(1650) && !sensor.poll(1800) && sensor.finished(),
          "finished adapter stays empty without restarting its scenario");
    mustThrow([&] { sensor.poll(1799); }, "finished adapter still rejects a backward clock");
    mustThrow([&] { sensor.poll(-1); }, "finished adapter still rejects a negative clock");
    check(!sensor.poll(1800) && sensor.finished(), "rejected clocks preserve completed state");

    SimulatedSensor independent;
    reading = independent.poll(1200);
    check(reading && reading->distanceMeters == 0.8 && !independent.finished(),
          "a new adapter owns an independent sequence and session clock");

    // A late poll delivers one reading now; it does not replay overdue samples in a burst.
    SimulatedSensor delayed;
    reading = delayed.poll(5000);
    check(reading && reading->timestampMs == 5000 && reading->distanceMeters == 0.8,
          "delayed first poll uses the actual delivery timestamp");
    check(!delayed.poll(5000) && !delayed.poll(5149),
          "late startup does not make later readings immediately available");
    reading = delayed.poll(5150);
    check(reading && reading->timestampMs == 5150 && reading->distanceMeters == 0.7,
          "next interval starts from the actual first delivery");
    reading = delayed.poll(10000);
    check(reading && reading->timestampMs == 10000 && reading->distanceMeters == 0.6,
          "a later pause also delivers only the next measurement");
    check(!delayed.poll(10000) && !delayed.poll(10149),
          "later delays do not create duplicate timestamps or catch-up bursts");
    reading = delayed.poll(10150);
    check(reading && reading->distanceMeters == 2.0 && delayed.finished(),
          "delayed deliveries preserve measurement order");

    SimulatedSensor rejected;
    mustThrow([&] { rejected.poll(-1); }, "initial negative adapter clock rejected");
    check(!rejected.poll(1199), "valid empty poll establishes the observed session time");
    mustThrow([&] { rejected.poll(1198); }, "clock cannot move backward after an empty poll");
    reading = rejected.poll(1200);
    check(reading && reading->distanceMeters == 0.8,
          "rejected startup clocks cannot consume the first reading");
    mustThrow([&] { rejected.poll(-1); }, "negative clock rejected after a delivery");
    mustThrow([&] { rejected.poll(1199); }, "backward clock rejected after a delivery");
    check(!rejected.poll(1349), "rejected clocks cannot shorten the next delivery interval");
    reading = rejected.poll(1350);
    check(reading && reading->distanceMeters == 0.7,
          "rejected clocks leave the next pending measurement intact");

    const auto maximum = std::numeric_limits<long long>::max();
    SimulatedSensor extreme;
    for (long long offset : {450LL, 300LL, 150LL, 0LL}) {
        reading = extreme.poll(maximum - offset);
        check(reading && reading->timestampMs == maximum - offset,
              "delivery intervals work up to the largest session timestamp");
    }
    check(extreme.finished() && !extreme.poll(maximum), "exhaustion works at the clock limit");
    SimulatedSensor nearLimit;
    check(nearLimit.poll(maximum - 149).has_value(), "first measurement can arrive near the clock limit");
    check(!nearLimit.poll(maximum) && !nearLimit.finished(),
          "an unrepresentable future deadline cannot overflow into an early delivery");

    // Drive the real monitor using adapter output, with one shared simulated clock.
    SimulatedSensor source;
    Monitor monitor;
    monitor.registerSensor({"north", MonitorConfig{}});
    check(monitor.advanceTime(999).empty() && !source.poll(999),
          "adapter startup silence creates no measurements or events before timeout");
    auto events = monitor.advanceTime(1000);
    check(events.size() == 1 && events[0].type == EventType::SensorMissing && !source.poll(1000),
          "the monitor detects startup silence while the adapter has no reading");
    const EventType expected[] = {
        EventType::Checking, EventType::Checking, EventType::AlertStarted, EventType::AlertCleared
    };
    std::size_t index = 0;
    for (long long time : {1200LL, 1350LL, 1500LL, 1650LL}) {
        check(monitor.advanceTime(time).empty(), "normal adapter intervals create no further silence events");
        reading = source.poll(time);
        check(reading.has_value(), "scheduled adapter measurement available for the monitor");
        events = monitor.process(*reading);
        check(!events.empty() && events.back().type == expected[index],
              "monitor owns the checking, alert-start and alert-clear transitions");
        if (index == 0) {
            check(events.size() == 2 && events[0].type == EventType::SensorRecovered &&
                      events.back().nearDurationMs == 0 && !events.back().alertActive,
                  "first adapter measurement recovers health without counting startup silence as nearby time");
        } else {
            check(events.size() == 1, "continued adapter readings do not repeat sensor recovery");
        }
        ++index;
    }
    const auto* state = monitor.stateFor("north");
    check(source.finished() && state && state->health == SensorHealth::Healthy &&
              state->zone == ZoneStatus::Outside && !state->alertActive && state->lastReadingMs == 1650,
          "completed adapter scenario leaves the real monitor healthy, outside and clear");
}

void runSimulatedSensorConfigTests() {
    SimulatedSensorConfig config{"south_sensor-2", {3.0, 2.0}, 50, 75};
    SimulatedSensor custom(config);
    config.sensorId = "changed";
    config.distancesMeters.clear();
    config.firstReadingMs = 0;
    config.sampleIntervalMs = 1;
    check(custom.sensorId() == "south_sensor-2" && !custom.poll(49),
          "adapter owns its identity and first-delivery configuration");
    auto reading = custom.poll(50);
    check(reading && reading->sensorId == custom.sensorId() && reading->distanceMeters == 3.0 &&
              reading->timestampMs == 50 && !custom.finished(),
          "caller changes cannot replace the adapter's copied measurement sequence");
    check(!custom.poll(124), "configured interval is independent of caller changes");
    reading = custom.poll(125);
    check(reading && reading->distanceMeters == 2.0 && custom.finished(),
          "custom delivery interval and sequence length control completion");

    const string longestId(64, 'a');
    SimulatedSensor longId({longestId, {2.0}, 0, 1});
    reading = longId.poll(0);
    check(reading && reading->sensorId == longestId && longId.finished(),
          "maximum-length sensor ID and a first reading at time zero are accepted");
    for (const string& id : std::vector<string>{"", "bad id", "bad,id", "bad.id", "north/south",
                                               string(65, 'a'), "\xC3\xA9"}) {
        mustThrow([&] { SimulatedSensor invalid({id, {2.0}, 0, 1}); },
                  "invalid simulated sensor ID rejected");
    }
    mustThrow([] { SimulatedSensor invalid({"north", {2.0}, -1, 150}); },
              "negative first-delivery timestamp rejected");
    for (long long interval : {0LL, -1LL}) {
        mustThrow([&] { SimulatedSensor invalid({"north", {2.0}, 0, interval}); },
                  "nonpositive simulated sample interval rejected");
    }
    mustThrow([] { SimulatedSensor invalid({"", {}, 0, 1}); },
              "empty sequence still requires a valid sensor identity");
    mustThrow([] { SimulatedSensor invalid({"empty", {}, -1, 1}); },
              "empty sequence still requires a nonnegative first timestamp");
    mustThrow([] { SimulatedSensor invalid({"empty", {}, 0, 0}); },
              "empty sequence still requires a positive delivery interval");

    SimulatedSensor empty({"empty", {}, 0, 1});
    check(empty.finished() && !empty.poll(0) && !empty.poll(500),
          "empty scenario finishes immediately and never invents a reading");
    mustThrow([&] { empty.poll(499); }, "empty scenario still enforces the session clock");

    // Fault values pass through the adapter; the monitoring engine decides validity.
    const std::vector<double> faultDistances{
        129.0, std::numeric_limits<double>::quiet_NaN(),
        std::numeric_limits<double>::infinity(), -std::numeric_limits<double>::infinity(), 2.0
    };
    SimulatedSensor faults({"faulty", faultDistances, 0, 10});
    Monitor monitor;
    monitor.registerSensor({faults.sensorId(), MonitorConfig{}});
    for (std::size_t index = 0; index < faultDistances.size(); ++index) {
        const auto timestamp = static_cast<long long>(index) * 10;
        reading = faults.poll(timestamp);
        check(reading && reading->sensorId == "faulty" && reading->timestampMs == timestamp &&
                  reading->validity == ReadingValidity::Unknown,
              "raw simulated fault readings keep their identity, timestamp and unknown validity");
        const double expectedDistance = faultDistances[index];
        check(std::isnan(expectedDistance) ? std::isnan(reading->distanceMeters)
                                          : reading->distanceMeters == expectedDistance,
              "adapter does not discard or replace invalid numeric distances");
        const auto events = monitor.process(*reading);
        if (index + 1 < faultDistances.size()) {
            const auto expectedValidity = index == 0 ? ReadingValidity::OutOfRange : ReadingValidity::NonFinite;
            check(events.size() == 1 && events[0].type == EventType::SensorError &&
                      events[0].validity == expectedValidity && events[0].health == SensorHealth::Invalid,
                  "monitor classifies raw simulated faults");
        } else {
            check(events.size() == 2 && events[0].type == EventType::SensorRecovered &&
                      events[1].type == EventType::Outside,
                  "a valid adapter reading restores health after simulated faults");
        }
    }
    check(faults.finished(), "fault readings count toward delivery completion");
}

void runMultipleSimulatedSensorTests() {
    SimulatedSensor north;
    SimulatedSensor south({"south", {2.5, 2.4, 2.3, 2.2, 2.1, 2.0, 2.2, 2.4}, 0, 250});
    Monitor monitor;
    monitor.registerSensor({north.sensorId(), MonitorConfig{}});
    monitor.registerSensor({south.sensorId(), MonitorConfig{}});
    std::vector<MonitorEvent> recorded;
    for (long long time : {0LL, 250LL, 500LL, 750LL, 999LL, 1000LL, 1199LL, 1200LL,
                           1250LL, 1349LL, 1350LL, 1499LL, 1500LL, 1649LL, 1650LL, 1749LL, 1750LL}) {
        const auto tickEvents = monitor.advanceTime(time);
        recorded.insert(recorded.end(), tickEvents.begin(), tickEvents.end());
        for (SimulatedSensor* source : {&north, &south}) {
            if (const auto reading = source->poll(time)) {
                const auto events = monitor.process(*reading);
                recorded.insert(recorded.end(), events.begin(), events.end());
            }
        }
        if (time == 1650) {
            check(north.finished() && !south.finished(),
                  "north completing its scenario cannot prematurely complete south");
        }
    }

    struct ExpectedEvent {
        long long timestampMs;
        EventType type;
    };
    const std::vector<ExpectedEvent> expectedNorth{
        {1000, EventType::SensorMissing}, {1200, EventType::SensorRecovered},
        {1200, EventType::Checking}, {1350, EventType::Checking},
        {1500, EventType::AlertStarted}, {1650, EventType::AlertCleared}
    };
    std::size_t northEvents = 0;
    long long southEvents = 0;
    for (const auto& event : recorded) {
        if (event.sensorId == "north") {
            check(northEvents < expectedNorth.size() &&
                      event.timestampMs == expectedNorth[northEvents].timestampMs &&
                      event.type == expectedNorth[northEvents].type,
                  "north retains its own silence, recovery and alert transitions alongside south");
            ++northEvents;
        } else {
            check(event.sensorId == "south" && event.type == EventType::Outside &&
                      event.timestampMs == southEvents * 250 && event.health == SensorHealth::Healthy &&
                      event.zone == ZoneStatus::Outside && !event.alertActive,
                  "south remains healthy and outside while north goes missing and alerts");
            ++southEvents;
        }
    }
    check(northEvents == expectedNorth.size() && southEvents == 8,
          "shared-clock polling preserves every event from both independent sources");
    const auto* northState = monitor.stateFor("north");
    const auto* southState = monitor.stateFor("south");
    check(north.finished() && south.finished() && northState && southState &&
              northState->lastReadingMs == 1650 && southState->lastReadingMs == 1750 &&
              northState->health == SensorHealth::Healthy && southState->health == SensorHealth::Healthy &&
              northState->zone == ZoneStatus::Outside && southState->zone == ZoneStatus::Outside &&
              !northState->alertActive && !southState->alertActive,
          "both adapters finish with separate final timestamps and clear monitor states");

    // Exhausting a finite source does not stop the monitor's silence clock.
    for (long long time : {1800LL, 2000LL, 2150LL, 2151LL, 2250LL, 2251LL,
                           2500LL, 2649LL, 2650LL, 2749LL, 2750LL, 2800LL, 3000LL}) {
        const auto events = monitor.advanceTime(time);
        check(!north.poll(time) && !south.poll(time) && north.finished() && south.finished(),
              "polling exhausted adapters creates no further measurements");
        if (time == 2650 || time == 2750) {
            const string expectedId = time == 2650 ? "north" : "south";
            check(events.size() == 1 && events[0].sensorId == expectedId &&
                      events[0].timestampMs == time && events[0].type == EventType::SensorMissing &&
                      events[0].health == SensorHealth::Missing && events[0].zone == ZoneStatus::Unknown &&
                      !events[0].distanceMeters && events[0].validity == ReadingValidity::Unknown &&
                      !events[0].alertActive,
                  "each exhausted source becomes missing at its own deadline without an invented distance");
        } else {
            check(events.empty(), "post-completion silence emits no early or duplicate missing events");
        }
        check(northState->lastReadingMs == 1650 && southState->lastReadingMs == 1750,
              "empty adapter polls never refresh the monitor's last measurement timestamps");
        check(northState->zone == (time <= 2150 ? ZoneStatus::Outside : ZoneStatus::Unknown) &&
                  southState->zone == (time <= 2250 ? ZoneStatus::Outside : ZoneStatus::Unknown),
              "each exhausted sensor loses zone certainty only after its own maximum sample gap");
        check(northState->health == (time < 2650 ? SensorHealth::Healthy : SensorHealth::Missing) &&
                  southState->health == (time < 2750 ? SensorHealth::Healthy : SensorHealth::Missing) &&
                  !northState->alertActive && !southState->alertActive,
              "exhaustion preserves health until each timeout and never creates an alert");
    }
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

void runLW20Tests() {
    LW20AsciiDecoder decoder("lw20");
    check(!decoder.feed("ldf,0:0.", 0), "partial LW20 reply is not a measurement");
    const auto first = decoder.feed("80\r\n", 100);
    check(first && first->sensorId == "lw20" && first->timestampMs == 100 &&
              first->distanceMeters == 0.8 && first->validity == ReadingValidity::Unknown,
          "complete LW20 reply uses actual receipt time and meters");
    const auto latest = decoder.feed("ldf,0:0.70\r\nldf,0:0.60\r\n", 200);
    check(latest && latest->distanceMeters == 0.6,
          "a coalesced read supplies only the latest complete distance");
    check(!decoder.feed("ldf,0:nan\r\nldf,0:1\nwrong:2\r\n", 300),
          "malformed, unterminated and unrelated replies produce no reading");
    check(!decoder.feed("ldf,0:0.", 350), "a disconnected fragment waits");
    decoder.discardPartial();
    check(!decoder.feed("80\r\n", 400), "a reconnect cannot complete a stale fragment");
    check(!decoder.feed(string(70, 'x') + "\r\n", 450), "oversized reply is discarded");
    mustThrow([&] { decoder.feed("ldf,0:1\r\n", 449); }, "backward receipt time rejected");
    const auto lost = decoder.feed("ldf,0:230\r\n", 500);
    check(lost && lost->distanceMeters == -1 && decoder.rejectedLines() == 6,
          "device lost-signal marker cannot become a valid distance in a wider monitor range");
    mustThrow([&] { LW20AsciiDecoder invalid("bad id"); }, "LW20 identity validation");

    std::istringstream mock("0 6c64662c303a322e30300d0a\nDISCONNECT 5\nTICK 10\n");
    const auto records = loadLW20Mock(mock);
    check(records.size() == 3 && records[0].bytes == "ldf,0:2.00\r\n" &&
              records[1].kind == LW20MockKind::Disconnect && records[2].timestampMs == 10,
          "mock file preserves raw byte fragments and session ticks");
    for (const string& contents : {"5 00\n4 00\n", "0 x1\n", "0 0\n", "TICK -1\n",
                                  "DISCONNECT 1 extra\n", "3600001 ff\n"}) {
        mustThrow([&] { std::istringstream input(contents); loadLW20Mock(input); },
                  "invalid mock record rejected before execution");
    }

    // One virtual minute at 20 Hz: transport silence must become Missing once,
    // then recover without refreshing health from the clock alone.
    Monitor longRun;
    longRun.registerSensor({"lw20", MonitorConfig{}});
    LW20AsciiDecoder longDecoder("lw20");
    int missing = 0;
    int recovered = 0;
    int outside = 0;
    for (int sampleIndex = 0; sampleIndex < 1200; ++sampleIndex) {
        const long long now = sampleIndex * 50;
        for (const auto& event : longRun.advanceTime(now)) {
            if (event.type == EventType::SensorMissing) ++missing;
        }
        if (sampleIndex >= 400 && sampleIndex < 430) continue;
        const auto reading = longDecoder.feed("ldf,0:2.00\r\n", now);
        check(reading.has_value(), "long mock run decodes each complete reply");
        for (const auto& event : longRun.process(*reading)) {
            if (event.type == EventType::SensorRecovered) ++recovered;
            if (event.type == EventType::Outside) ++outside;
        }
    }
    check(missing == 1 && recovered == 1 && outside == 1170 &&
              longRun.stateFor("lw20")->lastReadingMs == 59950 &&
              longRun.stateFor("lw20")->health == SensorHealth::Healthy,
          "one-minute virtual run retains ordered input and one silence/recovery episode");
}
}

void runTests() {
    runLegacyTests();
    runDurationTests();
    runRegistrationTests();
    runSimulatedSensorTests();
    runSimulatedSensorConfigTests();
    runMultipleSimulatedSensorTests();
    runReplayTests();
    runLW20Tests();
    cout << "All monitor checks passed (legacy, duration, health, registration, adapter, replay, configuration, LW20 mock).\n";
}
