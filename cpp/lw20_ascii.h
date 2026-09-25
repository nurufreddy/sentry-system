#ifndef SENTRY_LW20_ASCII_H
#define SENTRY_LW20_ASCII_H

#include "sensor_reading.h"

#include <optional>
#include <string>
#include <string_view>

// Decodes LW20/C ?LDF replies ("ldf,0:<meters>\r\n") from arbitrary byte chunks.
// This is a protocol decoder, not a serial-port driver. The caller owns the clock.
class LW20AsciiDecoder {
public:
    explicit LW20AsciiDecoder(std::string sensorId);

    // A chunk can contain fragments or multiple replies. At most its latest valid
    // measurement is returned, stamped at receipt time; no backdated samples.
    std::optional<SensorReading> feed(std::string_view bytes, long long elapsedMs);
    // A disconnected transport must not join an old partial reply to new bytes.
    void discardPartial();
    std::size_t rejectedLines() const;

private:
    std::string sensorId_;
    std::string pending_;
    bool overlong_ = false;
    std::size_t rejectedLines_ = 0;
    long long lastFeedMs_ = 0;
};

#endif
