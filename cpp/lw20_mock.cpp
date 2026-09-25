#include "lw20_mock.h"

#include <charconv>
#include <istream>
#include <sstream>
#include <stdexcept>

namespace {
long long timestamp(const std::string& text) {
    long long value = 0;
    const auto parsed = std::from_chars(text.data(), text.data() + text.size(), value);
    if (text.empty() || parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size() || value < 0) {
        throw std::invalid_argument("Expected a nonnegative integer timestamp in milliseconds");
    }
    return value;
}

int nibble(char value) {
    if (value >= '0' && value <= '9') return value - '0';
    if (value >= 'a' && value <= 'f') return value - 'a' + 10;
    if (value >= 'A' && value <= 'F') return value - 'A' + 10;
    return -1;
}

std::string decodeHex(const std::string& text) {
    if (text.empty() || text.size() % 2 != 0 || text.size() > 512) {
        throw std::invalid_argument("Expected 1-256 bytes encoded as hex pairs");
    }
    std::string bytes;
    bytes.reserve(text.size() / 2);
    for (std::size_t i = 0; i < text.size(); i += 2) {
        const int high = nibble(text[i]);
        const int low = nibble(text[i + 1]);
        if (high < 0 || low < 0) throw std::invalid_argument("Invalid hex byte");
        bytes.push_back(static_cast<char>((high << 4) | low));
    }
    return bytes;
}
}

std::vector<LW20MockRecord> loadLW20Mock(std::istream& input) {
    std::vector<LW20MockRecord> records;
    std::string line;
    std::size_t lineNumber = 0;
    std::size_t totalBytes = 0;
    long long previousMs = 0;
    while (std::getline(input, line)) {
        ++lineNumber;
        totalBytes += line.size() + 1;
        if (totalBytes > 65536) throw std::invalid_argument("LW20 mock file exceeds 64 KiB");
        std::istringstream fields(line.substr(0, line.find('#')));
        std::string first, second, extra;
        if (!(fields >> first)) continue;
        try {
            if (!(fields >> second) || (fields >> extra)) throw std::invalid_argument("Expected exactly two fields");
            LW20MockRecord record;
            if (first == "TICK" || first == "DISCONNECT") {
                record.timestampMs = timestamp(second);
                record.kind = first == "TICK" ? LW20MockKind::Tick : LW20MockKind::Disconnect;
            } else {
                record.timestampMs = timestamp(first);
                record.kind = LW20MockKind::Bytes;
                record.bytes = decodeHex(second);
            }
            if (record.timestampMs < previousMs) throw std::invalid_argument("Session time moved backward");
            if (record.timestampMs > 3600000) throw std::invalid_argument("Mock session exceeds one hour");
            if (records.size() >= 4096) throw std::invalid_argument("Too many mock records");
            previousMs = record.timestampMs;
            records.push_back(std::move(record));
        } catch (const std::exception& error) {
            throw std::invalid_argument("LW20 mock line " + std::to_string(lineNumber) + ": " + error.what());
        }
    }
    if (input.bad()) throw std::runtime_error("Failed to read LW20 mock input");
    return records;
}
