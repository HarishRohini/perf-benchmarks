// Test helper: reads store commands on stdin and prints each result.
// Keys and values are in hex, with "-" for empty. See tests/run.py.
#include <iostream>
#include <string>

#include "standard_store.hpp"
#include "tuned_store.hpp"

namespace {

std::string from_hex(const std::string& hex) {
    std::string out;
    if (hex != "-")
        for (std::size_t i = 0; i < hex.size(); i += 2) out += static_cast<char>(std::stoi(hex.substr(i, 2), nullptr, 16));
    return out;
}

std::string to_hex(const std::string& bytes) {
    if (bytes.empty()) return "-";
    std::string out;
    for (unsigned char c : bytes) {
        out += "0123456789abcdef"[c >> 4];
        out += "0123456789abcdef"[c & 15];
    }
    return out;
}

struct Collect {
    std::size_t length = 0;
    std::string value;
    void begin(std::size_t n) { length = n; }
    void append(const char* data, std::size_t n) { value.append(data, n); }
};

template <class Store>
void run(Store& store) {
    std::string command, key, value;
    while (std::cin >> command) {
        if (command == "SET") {
            std::cin >> key >> value;
            std::cout << (store.set(from_hex(key), from_hex(value)) ? "OK" : "REJECTED");
        } else if (command == "GET") {
            std::cin >> key;
            Collect found;
            if (!store.get(from_hex(key), found)) std::cout << "NOT_FOUND";
            else if (found.length != found.value.size()) std::cout << "WRONG_LENGTH";
            else std::cout << "VALUE " << to_hex(found.value);
        } else if (command == "DEL") {
            std::cin >> key;
            std::cout << (store.del(from_hex(key)) ? "OK" : "NOT_FOUND");
        } else if (command == "STATS") {
            std::cout << store.entries() << ' ' << store.data_bytes() << ' ' << store.evictions();
        } else if (command == "KEYS") {
            std::cout << "KEYS";
            store.visit_oldest_first([](const std::string& k) { std::cout << ' ' << to_hex(k); });
        } else {
            throw std::runtime_error("unknown command " + command);
        }
        std::cout << '\n';
    }
}

}  // namespace

// store_runner standard <budget>
// store_runner tuned <budget> <slots> <max entries> <slot bytes>
int main(int argc, char** argv) {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    const std::string kind = argc > 2 ? argv[1] : "";
    if (kind == "standard") {
        kv::StandardStore store(std::stoull(argv[2]));
        run(store);
    } else if (kind == "tuned" && argc == 6) {
        kv::TunedStore store(std::stoull(argv[2]), std::stoul(argv[3]), std::stoul(argv[4]),
                             std::stoul(argv[5]));
        run(store);
    } else {
        std::cerr << "usage: store_runner standard <budget> | tuned <budget> <slots> <max entries> <slot bytes>\n";
        return 2;
    }
}
