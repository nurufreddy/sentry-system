#ifndef SENTRY_LW20_MOCK_H
#define SENTRY_LW20_MOCK_H

#include <iosfwd>
#include <string>
#include <vector>

enum class LW20MockKind { Bytes, Tick, Disconnect };

struct LW20MockRecord {
    long long timestampMs = 0;
    LW20MockKind kind = LW20MockKind::Tick;
    std::string bytes;
};

// Fixture rows: "timestamp_ms HEX_BYTES", "TICK timestamp_ms", or
// "DISCONNECT timestamp_ms". All times are simulated session milliseconds.
std::vector<LW20MockRecord> loadLW20Mock(std::istream& input);

#endif
