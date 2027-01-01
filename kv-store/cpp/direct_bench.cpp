// Times each store operation by calling the store directly, with no network.
// java/kv/DirectBench.java does exactly the same work. Keep the two in step.
//
// The store starts full, with N entries and a budget that holds exactly N. One round:
//   get_found    read all N
//   get_missing  look up N keys that are not there
//   set_replace  overwrite all N with values of the same size
//   set_evict    insert N other entries, each pushing out the oldest
//   del, set_new delete a tenth of the entries, insert as many new ones, and repeat ten times,
//                which brings back the original N
// The store stays at least 90% full, as a cache would. Every step visits its keys in a different random order.
#include <sys/resource.h>

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>
#include <string_view>
#include <utility>
#include <vector>
#if defined(__GLIBC__)
#include <malloc.h>
#endif

#include "standard_store.hpp"
#include "tuned_store.hpp"

namespace {

constexpr std::size_t kKeyBytes = 16;
constexpr std::size_t kValueOffsets = 4096;  // values start at varying points in a random buffer
constexpr std::size_t kBatches = 10;
constexpr int kSteps = 6;
const char* const kStepNames[kSteps] = {"get_found", "get_missing", "set_replace", "set_evict", "del", "set_new"};

struct Random {  // splitmix64
    std::uint64_t state;
    std::uint64_t next() {
        std::uint64_t z = (state += 0x9E3779B97F4A7C15u);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9u;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBu;
        return z ^ (z >> 31);
    }
};

// Keys first..first+n-1 in random order, packed together as the bytes of a request would be.
std::string shuffled_keys(std::size_t first, std::size_t n, std::uint64_t seed) {
    std::vector<std::uint32_t> order(n);
    for (std::size_t i = 0; i < n; ++i) order[i] = static_cast<std::uint32_t>(first + i);
    Random random{seed};
    for (std::size_t i = n - 1; i > 0; --i) std::swap(order[i], order[random.next() % (i + 1)]);
    std::string keys(n * kKeyBytes, '0');
    for (std::size_t i = 0; i < n; ++i) {
        char* key = &keys[i * kKeyBytes];
        std::memcpy(key, "key:", 4);
        std::uint32_t number = order[i];
        for (std::size_t digit = kKeyBytes - 1; number > 0; --digit, number /= 10) key[digit] = static_cast<char>('0' + number % 10);
    }
    return keys;
}

// Copies the value out, as a server would into its reply.
struct Reply {
    std::vector<char> buffer;
    std::size_t at = 0;
    std::uint64_t check = 0;
    void begin(std::size_t) { at = 0; }
    void append(const char* data, std::size_t n) {
        std::memcpy(buffer.data() + at, data, n);
        at += n;
        check += static_cast<unsigned char>(buffer[at - 1]);
    }
};

double wall_ns() {
    return std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

double cpu_ns() {
    rusage use{};
    getrusage(RUSAGE_SELF, &use);
    return (use.ru_utime.tv_sec + use.ru_stime.tv_sec) * 1e9 + (use.ru_utime.tv_usec + use.ru_stime.tv_usec) * 1e3;
}

void require(bool ok, const char* what) {
    if (ok) return;
    std::cerr << "wrong result: " << what << '\n';
    std::exit(1);
}

template <class Store>
class Bench {
public:
    Bench(Store& store, std::size_t n, std::size_t value_bytes)
        : store_(store), n_(n), value_bytes_(value_bytes),
          insert_(shuffled_keys(0, n, 1)), read_(shuffled_keys(0, n, 2)), missing_(shuffled_keys(n, n, 3)),
          replace_(shuffled_keys(0, n, 4)), other_(shuffled_keys(n, n, 5)), remove_(shuffled_keys(n, n, 6)),
          values_(kValueOffsets + value_bytes, '\0') {
        Random random{7};
        for (char& c : values_) c = static_cast<char>(random.next());
        reply_.buffer.resize(value_bytes + 1);
    }

    std::size_t set_all(const std::string& keys, std::size_t from, std::size_t to) {
        std::size_t done = 0;
        for (std::size_t i = from; i < to; ++i) done += store_.set(key(keys, i), value(i));
        return done;
    }
    std::size_t get_all(const std::string& keys) {
        std::size_t done = 0;
        for (std::size_t i = 0; i < n_; ++i) done += store_.get(key(keys, i), reply_);
        return done;
    }
    std::size_t del_all(const std::string& keys, std::size_t from, std::size_t to) {
        std::size_t done = 0;
        for (std::size_t i = from; i < to; ++i) done += store_.del(key(keys, i));
        return done;
    }

    void fill() { require(set_all(insert_, 0, n_) == n_ && store_.entries() == n_, "fill"); }

    void round(double (&spent)[kSteps]) {
        const std::uint64_t evicted = store_.evictions();
        double start = wall_ns();
        auto lap = [&](int step) {
            const double now = wall_ns();
            spent[step] += now - start;
            start = now;
        };
        const std::size_t found = get_all(read_);              lap(0);
        const std::size_t missing = get_all(missing_);         lap(1);
        const std::size_t replaced = set_all(replace_, 0, n_); lap(2);
        const std::size_t added = set_all(other_, 0, n_);      lap(3);
        std::size_t deleted = 0, inserted = 0;
        for (std::size_t batch = 0; batch < kBatches; ++batch) {
            const std::size_t from = n_ * batch / kBatches, to = n_ * (batch + 1) / kBatches;
            deleted += del_all(remove_, from, to);  lap(4);
            inserted += set_all(insert_, from, to); lap(5);
        }
        require(found == n_ && missing == 0 && replaced == n_ && added == n_ && deleted == n_ && inserted == n_,
                "operation count");
        require(store_.evictions() - evicted == n_ && store_.entries() == n_, "evictions");
    }

    void time(double warm_seconds, double seconds) {
        double spent[kSteps] = {};
        fill();
        const double warm_end = wall_ns() + warm_seconds * 1e9;
        for (int i = 0; i < 2 || wall_ns() < warm_end; ++i) round(spent);
        for (double& s : spent) s = 0;
        const double wall = wall_ns(), cpu = cpu_ns();
        std::size_t rounds = 0;
        while (rounds < 3 || wall_ns() - wall < seconds * 1e9) {
            round(spent);
            ++rounds;
        }
        const double ops = static_cast<double>(rounds) * n_, all_wall = wall_ns() - wall, all_cpu = cpu_ns() - cpu;
        for (int i = 0; i < kSteps; ++i) std::printf("%s %.2f\n", kStepNames[i], spent[i] / ops);
        std::printf("all %.2f\ncpu %.2f\n", all_wall / ops / kSteps, all_cpu / ops / kSteps);
    }

    // Lets the runner confirm that both languages use the same keys and values.
    std::uint64_t input_check() const {
        std::uint64_t h = 0;
        for (const std::string* s : {&insert_, &read_, &missing_, &replace_, &other_, &remove_, &values_})
            for (unsigned char c : *s) h = h * 31 + c;
        return h;
    }

private:
    static std::string_view key(const std::string& keys, std::size_t i) { return {keys.data() + i * kKeyBytes, kKeyBytes}; }
    std::string_view value(std::size_t i) const { return {values_.data() + i % kValueOffsets, value_bytes_}; }

    Store& store_;
    std::size_t n_, value_bytes_;
    std::string insert_, read_, missing_, replace_, other_, remove_, values_;
    Reply reply_;
};

std::uint64_t allocated_bytes() {
#if defined(__GLIBC__)
    const auto info = mallinfo2();
    return info.uordblks + info.hblkhd;
#else
    std::cerr << "memory mode needs glibc\n";
    std::exit(2);
#endif
}

template <class Store, class... Args>
void run(const std::string& mode, std::size_t n, std::size_t value_bytes, double warm, double seconds, Args... args) {
    const std::uint64_t before = allocated_bytes();
    Store store(args...);
    if (mode == "memory") {
        // Count the store alone: subtract whatever the benchmark itself allocates.
        const std::uint64_t empty = allocated_bytes();
        Bench<Store> bench(store, n, value_bytes);
        const std::uint64_t own = allocated_bytes() - empty;
        bench.fill();
        std::printf("bytes_per_entry %.1f\n", static_cast<double>(allocated_bytes() - own - before) / n);
    } else {
        Bench<Store> bench(store, n, value_bytes);
        std::printf("input %016llx\n", static_cast<unsigned long long>(bench.input_check()));
        bench.time(warm, seconds);
    }
}

}  // namespace

// direct_bench <time|memory> <standard|tuned> <entries> <value bytes> [warm-up seconds] [seconds]
int main(int argc, char** argv) {
    if (argc < 5) return 2;
    const std::string mode = argv[1], kind = argv[2];
    const std::size_t n = std::stoul(argv[3]), value_bytes = std::stoul(argv[4]);
    const double warm = argc > 5 ? std::stod(argv[5]) : 1.5, seconds = argc > 6 ? std::stod(argv[6]) : 1.5;
    const std::uint64_t entry = kKeyBytes + value_bytes, budget = n * entry;
    if (kind == "standard") {
        run<kv::StandardStore>(mode, n, value_bytes, warm, seconds, budget);
    } else {
        run<kv::TunedStore>(mode, n, value_bytes, warm, seconds, budget,
                            static_cast<std::uint32_t>(n), static_cast<std::uint32_t>(n),
                            static_cast<std::uint32_t>(kv::TunedStore::slot_bytes_for(entry)));
    }
}
