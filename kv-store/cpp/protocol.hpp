// Turns request bytes into store calls and replies. java/kv/Protocol.java follows the same rules.
// The protocol is described in PLAN.md.
#pragma once

#include <algorithm>
#include <charconv>
#include <cstddef>
#include <cstring>
#include <string>
#include <string_view>

namespace kv {

inline constexpr std::size_t kMaxLineBytes = 512;
inline constexpr std::size_t kMaxValueBytes = 1 << 20;
inline constexpr std::size_t kLongestKey = 250;

enum class Outcome {
    kDone,      // one request served; `bytes` were used
    kNeedMore,  // the request is incomplete; `bytes` is the smallest size worth trying again with
    kBroken,    // the end of the request cannot be found, so the connection must close after the reply
};

struct Served {
    Outcome outcome;
    std::size_t bytes;
};

inline void append_number(std::string& out, std::size_t n) {
    char digits[20];
    out.append(digits, std::to_chars(digits, digits + sizeof digits, n).ptr);
}

struct ValueReply {
    std::string& out;
    void begin(std::size_t length) {
        out += "VALUE ";
        append_number(out, length);
        out += '\n';
    }
    void append(const char* data, std::size_t n) { out.append(data, n); }
};

// Serves the first request in `in`, adding the reply to `out`.
template <class Store>
Served serve_one(Store& store, std::string_view in, std::string& out) {
    const std::size_t line_end = in.substr(0, kMaxLineBytes).find('\n');
    if (line_end == std::string_view::npos) {
        if (in.size() < kMaxLineBytes) return {Outcome::kNeedMore, in.size() + 1};
        out += "ERROR line too long\n";
        return {Outcome::kBroken, 0};
    }
    const std::size_t used = line_end + 1;
    std::string_view line = in.substr(0, line_end);
    if (line.ends_with('\r')) line.remove_suffix(1);

    const std::size_t space = line.find(' ');
    const std::string_view command = line.substr(0, space);
    const bool has_arguments = space != std::string_view::npos;
    const std::string_view arguments = has_arguments ? line.substr(space + 1) : std::string_view{};

    if (command == "GET" || command == "DEL") {
        if (!has_arguments || arguments.find(' ') != std::string_view::npos) {
            out += "ERROR wrong number of arguments\n";
        } else if (arguments.empty() || arguments.size() > kLongestKey) {
            out += "ERROR key must be 1 to 250 bytes\n";
        } else if (command == "DEL") {
            out += store.del(arguments) ? "OK\n" : "NOT_FOUND\n";
        } else if (store.get(arguments, ValueReply{out})) {
            out += '\n';
        } else {
            out += "NOT_FOUND\n";
        }
        return {Outcome::kDone, used};
    }

    if (command == "SET") {
        const std::size_t split = arguments.find(' ');
        if (split == std::string_view::npos) {
            out += "ERROR wrong number of arguments\n";
            return {Outcome::kBroken, 0};
        }
        const std::string_view key = arguments.substr(0, split), digits = arguments.substr(split + 1);
        if (digits.empty() || !std::all_of(digits.begin(), digits.end(), [](char c) { return c >= '0' && c <= '9'; })) {
            out += "ERROR bad length\n";
            return {Outcome::kBroken, 0};
        }
        std::size_t length = 0;
        for (char c : digits) length = std::min(length * 10 + (c - '0'), kMaxValueBytes + 1);
        if (length > kMaxValueBytes) {
            out += "ERROR value too long\n";
            return {Outcome::kBroken, 0};
        }
        const std::size_t total = used + length + 1;
        if (in.size() < total) return {Outcome::kNeedMore, total};
        if (in[total - 1] != '\n') {
            out += "ERROR value must end with a line break\n";
            return {Outcome::kBroken, 0};
        }
        if (key.empty() || key.size() > kLongestKey) out += "ERROR key must be 1 to 250 bytes\n";
        else if (!store.set(key, in.substr(used, length))) out += "ERROR entry too big for this store\n";
        else out += "OK\n";
        return {Outcome::kDone, total};
    }

    if (command == "STATS" && !has_arguments) {
        out += "STATS entries=";
        append_number(out, store.entries());
        out += " data_bytes=";
        append_number(out, store.data_bytes());
        out += " evictions=";
        append_number(out, store.evictions());
        out += '\n';
    } else {
        out += "ERROR unknown command\n";
    }
    return {Outcome::kDone, used};
}

}  // namespace kv
