#ifndef SENTRY_EVENT_CSV_LOG_H
#define SENTRY_EVENT_CSV_LOG_H

#include "replay.h"

#include <cerrno>
#include <sstream>
#include <string>
#include <system_error>
#include <utility>

#include <fcntl.h>
#include <unistd.h>

// Creates a new event history without following or replacing an existing path.
// A failed write leaves the partial file for inspection.
class EventCsvLog {
public:
    explicit EventCsvLog(const std::string& path) : path_(path) {
        descriptor_ = ::open(path.c_str(), O_WRONLY | O_CREAT | O_EXCL, 0666);
        if (descriptor_ < 0) {
            throw std::system_error(errno, std::generic_category(),
                                    "Cannot create event file: " + path_);
        }
    }

    EventCsvLog(const EventCsvLog&) = delete;
    EventCsvLog& operator=(const EventCsvLog&) = delete;
    ~EventCsvLog() {
        if (descriptor_ >= 0) ::close(descriptor_);
    }

    void writeHeader() {
        std::ostringstream row;
        writeEventHeader(row);
        write(row.str());
    }

    void append(const MonitorEvent& event) {
        std::ostringstream row;
        writeEventCsv(row, event);
        write(row.str());
    }

    void finish() {
        const int descriptor = std::exchange(descriptor_, -1);
        if (::close(descriptor) < 0) {
            throw std::system_error(errno, std::generic_category(),
                                    "Cannot close event file: " + path_);
        }
    }

private:
    void write(const std::string& row) {
        std::size_t offset = 0;
        while (offset < row.size()) {
            const auto written = ::write(descriptor_, row.data() + offset, row.size() - offset);
            if (written < 0 && errno == EINTR) continue;
            if (written <= 0) {
                const int error = written < 0 ? errno : EIO;
                throw std::system_error(error, std::generic_category(),
                                        "Cannot write event file: " + path_);
            }
            offset += static_cast<std::size_t>(written);
        }
    }

    std::string path_;
    int descriptor_ = -1;
};

#endif
