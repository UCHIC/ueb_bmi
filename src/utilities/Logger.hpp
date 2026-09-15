#ifndef UEB_LOGGER_HPP
#define UEB_LOGGER_HPP

#ifdef UEB_USE_EWTS

// Log through EWTS (NWM's internal Error, Warning and Trapping System).
#include "ewts/logger.hpp"
#include "ewts/module_constants.hpp"

using ewts::EwtsInit;
using ewts::LogLevel;

// Provide the constant in the global namespace:
inline constexpr const char* EWTS_ID_UEB = ewts::modules::EWTS_ID_UEB;

#else

// Stdout fallback logger, used when EWTS is not available
// (configure with -DUSE_EWTS=OFF).
#include <iostream>
#include <string>

namespace ueb_log {

enum class LogLevel { DEBUG, INFO, WARNING, SEVERE };

inline const char* toString(LogLevel level) {
    switch (level) {
        case LogLevel::DEBUG:   return "DEBUG";
        case LogLevel::INFO:    return "INFO";
        case LogLevel::WARNING: return "WARNING";
        case LogLevel::SEVERE:  return "SEVERE";
    }
    return "UNKNOWN";
}

// No-op stand-in for ewts::EwtsInit.
inline void EwtsInit(const char* /*moduleId*/, bool /*useNgenBridge*/) {}

inline void logImpl(const std::string& msg, LogLevel level) {
    std::ostream& os = (level == LogLevel::WARNING || level == LogLevel::SEVERE)
                           ? std::cerr
                           : std::cout;
    os << "[" << toString(level) << "] " << msg;
    if (msg.empty() || msg.back() != '\n') {
        os << '\n';
    }
    os.flush();
}

// Call sites use both argument orders: LOG(msg, level) and LOG(level, msg).
inline void log(const std::string& msg, LogLevel level) { logImpl(msg, level); }
inline void log(LogLevel level, const std::string& msg) { logImpl(msg, level); }

} // namespace ueb_log

using ueb_log::EwtsInit;
using ueb_log::LogLevel;

// Provide the constant in the global namespace:
inline constexpr const char* EWTS_ID_UEB = "UEB";

#define LOG(...) ::ueb_log::log(__VA_ARGS__)

#endif // UEB_USE_EWTS

#endif /* UEB_LOGGER_HPP */
