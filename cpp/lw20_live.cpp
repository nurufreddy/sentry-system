#include "event_csv_log.h"
#include "lw20_ascii.h"
#include "monitor.h"
#include "replay.h"

#include <cerrno>
#include <chrono>
#include <csignal>
#include <fstream>
#include <iostream>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <system_error>

#include <fcntl.h>
#include <poll.h>
#include <termios.h>
#include <unistd.h>

namespace {
using Clock = std::chrono::steady_clock;
using std::chrono::milliseconds;
constexpr long long queryIntervalMs = 100;
constexpr long long reconnectIntervalMs = 250;
constexpr long long maxDurationMs = 3600000;
volatile std::sig_atomic_t stopSignal = 0;

void requestStop(int signal) { stopSignal = signal; }

struct Options {
    std::string port;
    std::string configPath;
    std::string eventPath;
    long long durationMs = 30000;
};

class SerialPort {
public:
    explicit SerialPort(const std::string& path) {
        descriptor_ = ::open(path.c_str(), O_RDWR | O_NOCTTY | O_NONBLOCK);
        if (descriptor_ < 0) throw std::system_error(errno, std::generic_category(), "Cannot open serial port: " + path);
        try {
            if (!::isatty(descriptor_)) throw std::runtime_error("Serial path is not a TTY: " + path);
            termios settings{};
            if (::tcgetattr(descriptor_, &settings) < 0) throw std::system_error(errno, std::generic_category(), "Cannot read serial settings");
            ::cfmakeraw(&settings);
            settings.c_cflag |= CLOCAL | CREAD;
            settings.c_cflag &= static_cast<tcflag_t>(~(PARENB | CSTOPB | CSIZE));
            settings.c_cflag |= CS8;
#ifdef CRTSCTS
            settings.c_cflag &= static_cast<tcflag_t>(~CRTSCTS);
#endif
            if (::cfsetispeed(&settings, B115200) < 0 || ::cfsetospeed(&settings, B115200) < 0 ||
                ::tcsetattr(descriptor_, TCSANOW, &settings) < 0) {
                throw std::system_error(errno, std::generic_category(), "Cannot configure 115200 8N1 serial port");
            }
        } catch (...) {
            ::close(descriptor_);
            throw;
        }
    }

    SerialPort(const SerialPort&) = delete;
    SerialPort& operator=(const SerialPort&) = delete;
    ~SerialPort() { ::close(descriptor_); }
    int descriptor() const { return descriptor_; }

    void query() {
        static constexpr char command[] = "?LDF\r\n";
        const auto count = ::write(descriptor_, command, sizeof(command) - 1);
        if (count == static_cast<ssize_t>(sizeof(command) - 1)) return;
        if (count < 0 && (errno == EAGAIN || errno == EINTR)) return;
        throw std::system_error(count < 0 ? errno : EIO, std::generic_category(), "Serial query failed");
    }

private:
    int descriptor_ = -1;
};

long long parseDuration(const std::string& value) {
    std::size_t end = 0;
    long long duration = 0;
    try { duration = std::stoll(value, &end); }
    catch (const std::exception&) { throw std::invalid_argument("Invalid --duration-ms"); }
    if (end != value.size() || duration < 1 || duration > maxDurationMs) {
        throw std::invalid_argument("--duration-ms must be 1..3600000");
    }
    return duration;
}

Options parseOptions(int argc, char* argv[]) {
    Options options;
    bool durationSeen = false;
    for (int i = 1; i < argc; ++i) {
        const std::string option = argv[i];
        if (option != "--port" && option != "--config" && option != "--events" && option != "--duration-ms") {
            throw std::invalid_argument("Unknown option: " + option);
        }
        if (++i >= argc) throw std::invalid_argument("Missing value: " + option);
        const std::string value = argv[i];
        if (value.empty() || value.rfind("--", 0) == 0) throw std::invalid_argument("Missing value: " + option);
        if (option == "--port") {
            if (!options.port.empty()) throw std::invalid_argument("Duplicate --port");
            options.port = value;
        } else if (option == "--config") {
            if (!options.configPath.empty()) throw std::invalid_argument("Duplicate --config");
            options.configPath = value;
        } else if (option == "--events") {
            if (!options.eventPath.empty()) throw std::invalid_argument("Duplicate --events");
            options.eventPath = value;
        } else {
            if (durationSeen) throw std::invalid_argument("Duplicate --duration-ms");
            options.durationMs = parseDuration(value);
            durationSeen = true;
        }
    }
    if (options.port.empty()) throw std::invalid_argument("--port is required");
    return options;
}

long long elapsedMs(const Clock::time_point& start) {
    return std::chrono::duration_cast<milliseconds>(Clock::now() - start).count();
}

int run(const Options& options) {
    MonitorConfig config;
    if (!options.configPath.empty()) {
        std::ifstream file(options.configPath);
        if (!file) throw std::runtime_error("Cannot open config: " + options.configPath);
        config = loadConfig(file);
    }
    // Refuse a bad initial port before creating a history file.
    auto port = std::make_unique<SerialPort>(options.port);
    Monitor monitor(config);
    monitor.registerSensor({"lw20", config});
    LW20AsciiDecoder decoder("lw20");
    std::optional<EventCsvLog> log;
    if (!options.eventPath.empty()) {
        log.emplace(options.eventPath);
        log->writeHeader();
    }
    const auto emit = [&](const MonitorEvent& event) {
        printEvent(std::cout, event);
        if (log) log->append(event);
    };

    // Session milliseconds start after the port and log are ready. A reply is
    // stamped when its terminating byte is received, never when a query is sent.
    const auto start = Clock::now();
    long long nextQueryMs = 0;
    long long nextReconnectMs = 0;
    std::cout << "LW20/C serial session started; sensor lw20 registered at 0 ms. "
              << "Querying every " << queryIntervalMs << " ms at 115200 8N1.\n";
    std::cout.flush();
    while (!stopSignal) {
        pollfd descriptor{port ? port->descriptor() : -1, POLLIN, 0};
        const int ready = ::poll(&descriptor, 1, 20);
        if (ready < 0 && errno != EINTR) throw std::system_error(errno, std::generic_category(), "Serial poll failed");
        const long long now = elapsedMs(start);
        for (const auto& event : monitor.advanceTime(now)) emit(event);

        bool disconnected = false;
        if (port && ready > 0) {
            if (descriptor.revents & POLLIN) {
                char bytes[256];
                const auto count = ::read(port->descriptor(), bytes, sizeof(bytes));
                if (count > 0) {
                    if (const auto reading = decoder.feed(std::string_view(bytes, static_cast<std::size_t>(count)), now)) {
                        for (const auto& event : monitor.process(*reading)) emit(event);
                    }
                } else if (count == 0 || (errno != EAGAIN && errno != EINTR)) {
                    disconnected = true;
                }
            }
            if (descriptor.revents & (POLLHUP | POLLERR | POLLNVAL)) disconnected = true;
        }
        if (port && !disconnected && now >= nextQueryMs) {
            try { port->query(); }
            catch (const std::system_error&) { disconnected = true; }
            nextQueryMs = now + queryIntervalMs;
        }
        if (disconnected) {
            port.reset();
            decoder.discardPartial();
            nextReconnectMs = now + reconnectIntervalMs;
            std::cerr << "Serial connection lost at " << now << " ms; retrying.\n";
        }
        if (!port && now >= nextReconnectMs) {
            try {
                port = std::make_unique<SerialPort>(options.port);
                nextQueryMs = now;
                std::cerr << "Serial port reopened at " << now << " ms.\n";
            } catch (const std::exception&) {
                nextReconnectMs = now + reconnectIntervalMs;
            }
        }
        std::cout.flush();
        if (now >= options.durationMs) break;
    }
    decoder.discardPartial();
    if (log) log->finish();
    std::cout << "Serial session ended; rejected or incomplete replies: " << decoder.rejectedLines() << ".\n";
    return stopSignal ? 128 + stopSignal : 0;
}
}

int main(int argc, char* argv[]) {
    try {
        if (argc == 2 && std::string(argv[1]) == "--help") {
            std::cout << "Usage: lw20_live --port DEVICE [--config FILE] [--duration-ms 1..3600000] [--events NEW_CSV]\n"
                      << "Read LW20/C ?LDF ASCII replies over a 115200 8N1 serial port.\n"
                      << "Default duration is 30000 ms. Use Ctrl+C to stop early.\n"
                      << "Timestamps are monotonic elapsed session milliseconds, not wall-clock dates.\n";
            return 0;
        }
        const Options options = parseOptions(argc, argv);
        if (std::signal(SIGTERM, requestStop) == SIG_ERR || std::signal(SIGINT, requestStop) == SIG_ERR) {
            throw std::runtime_error("Cannot install shutdown handlers");
        }
        return run(options);
    } catch (const std::exception& error) {
        std::cerr << "lw20_live: " << error.what() << '\n';
        return 1;
    }
}
