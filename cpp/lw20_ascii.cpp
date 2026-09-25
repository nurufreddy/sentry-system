#include "lw20_ascii.h"

#include "monitor.h"

#include <cmath>
#include <locale>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>

namespace {
constexpr std::size_t maxReplyBytes = 64;
constexpr std::string_view replyPrefix = "ldf,0:";

std::optional<double> parseReply(const std::string& line) {
    if (line.compare(0, replyPrefix.size(), replyPrefix) != 0) return std::nullopt;
    const std::string value = line.substr(replyPrefix.size());
    if (value.empty()) return std::nullopt;
    std::size_t cursor = value[0] == '-' ? 1 : 0;
    bool digit = false;
    bool dot = false;
    for (; cursor < value.size(); ++cursor) {
        const char c = value[cursor];
        if (c >= '0' && c <= '9') digit = true;
        else if (c == '.' && !dot) dot = true;
        else return std::nullopt;
    }
    if (!digit) return std::nullopt;
    std::istringstream input(value);
    input.imbue(std::locale::classic());
    double distance = 0;
    if (input >> distance && input.peek() == std::char_traits<char>::eof() &&
        std::isfinite(distance)) {
        // The guide uses -1 or 230 m for lost signal. Normalize both to a
        // negative value so even a wider monitor range cannot accept 230 m.
        return distance == 230.0 ? -1.0 : distance;
    }
    return std::nullopt;
}
}

LW20AsciiDecoder::LW20AsciiDecoder(std::string sensorId) : sensorId_(std::move(sensorId)) {
    if (!validSensorId(sensorId_)) throw std::invalid_argument("Invalid LW20 sensor ID");
}

std::optional<SensorReading> LW20AsciiDecoder::feed(std::string_view bytes, long long elapsedMs) {
    if (elapsedMs < lastFeedMs_) throw std::invalid_argument("LW20 receipt time must not move backward");
    lastFeedMs_ = elapsedMs;
    std::optional<SensorReading> latest;
    for (const char byte : bytes) {
        if (byte == '\n') {
            if (!overlong_ && !pending_.empty() && pending_.back() == '\r') {
                pending_.pop_back();
                if (const auto distance = parseReply(pending_)) {
                    latest = SensorReading{sensorId_, elapsedMs, *distance};
                } else {
                    ++rejectedLines_;
                }
            } else {
                ++rejectedLines_;
            }
            pending_.clear();
            overlong_ = false;
        } else if (!overlong_) {
            if (pending_.size() < maxReplyBytes) pending_.push_back(byte);
            else {
                pending_.clear();
                overlong_ = true;
            }
        }
    }
    return latest;
}

void LW20AsciiDecoder::discardPartial() {
    if (!pending_.empty() || overlong_) ++rejectedLines_;
    pending_.clear();
    overlong_ = false;
}

std::size_t LW20AsciiDecoder::rejectedLines() const {
    return rejectedLines_;
}
