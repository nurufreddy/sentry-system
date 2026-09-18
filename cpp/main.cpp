#include <iostream>
#include <string>
#include <cassert>

using std::cin;
using std::cout;
using std::string;
using std::to_string;

string processReading(
    double distanceMeters,
    int& consecutiveNearReadings,
    bool& alertActive
) {
    const double minDistanceMeters = 0.02;
    const double maxDistanceMeters = 4.0;
    const double alertDistanceMeters = 1.0;
    const int requiredNearReadings = 3;

    if (distanceMeters < minDistanceMeters ||
        distanceMeters > maxDistanceMeters) {

        consecutiveNearReadings = 0;
        return "SENSOR ERROR: Zone status unknown";
    }

    if (distanceMeters < alertDistanceMeters) {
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

void runTests() {
    int count = 0;
    bool active = false;
    string result;

    // One nearby reading must not start an alert.
    processReading(0.8, count, active);
    assert(count == 1);
    assert(active == false);

    // An outside reading must reset the count.
    processReading(2.0, count, active);
    assert(count == 0);
    assert(active == false);

    // Two nearby readings must still leave the alert off.
    processReading(0.8, count, active);
    processReading(0.7, count, active);
    assert(count == 2);
    assert(active == false);

    // The third nearby reading must start the alert.
    result = processReading(0.6, count, active);
    assert(count == 3);
    assert(active == true);
    assert(result == "ALERT STARTED: Sustained nearby detection");

    // Further nearby readings must not restart the alert.
    result = processReading(0.5, count, active);
    assert(count == 3);
    assert(active == true);
    assert(result == "Object remains inside monitoring zone");

    // An invalid reading must not clear an existing alert.
    result = processReading(129.0, count, active);
    assert(count == 0);
    assert(active == true);
    assert(result == "SENSOR ERROR: Zone status unknown");

    // A valid outside reading must clear the alert.
    result = processReading(2.0, count, active);
    assert(count == 0);
    assert(active == false);
    assert(result == "ALERT CLEARED: Object outside monitoring zone");

    // Exactly 1 meter is outside our alert zone.
    result = processReading(1.0, count, active);
    assert(count == 0);
    assert(active == false);
    assert(result == "Object outside monitoring zone");

    cout << "All monitor checks passed.\n";
}

int main(int argc, char* argv[]) {
    if (argc == 2 && string(argv[1]) == "--test") {
        runTests();
        return 0;
    }
    double distanceMeters = 0.0;
    int consecutiveNearReadings = 0;
    bool alertActive = false;

    cout << "Sentry system started\n";
    cout << "Enter distances in meters. Type q to quit.\n";

    while (cin >> distanceMeters) {
        string status = processReading(
            distanceMeters,
            consecutiveNearReadings,
            alertActive
        );

        cout << "Distance: " << distanceMeters << " meters\n";
        cout << status << "\n\n";
    }

    cout << "Input ended. Sentry system stopped.\n";

    return 0;
}