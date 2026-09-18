#include <iostream>

using std::cin;
using std::cout;

int main() {
    const double minDistanceMeters = 0.02;
    const double maxDistanceMeters = 4.0;
    const double alertDistanceMeters = 1.0;
    const int requiredNearReadings = 3;

    double distanceMeters = 0.0;
    int consecutiveNearReadings = 0;
    bool alertActive = false;

    cout << "Sentry system started\n";
    cout << "Enter distances in meters. Type q to quit.\n";
    cout << "Enter distance: ";

    while (cin >> distanceMeters) {
        cout << "Distance: " << distanceMeters << " meters\n";

        if (distanceMeters < minDistanceMeters ||
            distanceMeters > maxDistanceMeters) {

            consecutiveNearReadings = 0;
            cout << "SENSOR ERROR: Zone status unknown\n";

        } else if (distanceMeters < alertDistanceMeters) {

            if (consecutiveNearReadings < requiredNearReadings) {
                ++consecutiveNearReadings;
            }

            if (!alertActive &&
                consecutiveNearReadings >= requiredNearReadings) {

                alertActive = true;
                cout << "ALERT STARTED: Sustained nearby detection\n";

            } else if (alertActive) {

                cout << "Object remains inside monitoring zone\n";

            } else {

                cout << "Checking: " << consecutiveNearReadings
                     << "/" << requiredNearReadings
                     << " nearby readings\n";
            }

        } else {

            consecutiveNearReadings = 0;

            if (alertActive) {
                alertActive = false;
                cout << "ALERT CLEARED: Object outside monitoring zone\n";
            } else {
                cout << "Object outside monitoring zone\n";
            }
        }

        cout << "\nEnter next distance, or q to quit: ";
    }

    cout << "\nInput ended. Sentry system stopped.\n";

    return 0;
}