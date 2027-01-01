// Sends traffic to a server, checks every reply and times it. Prints one line of JSON.
//
//   load_client preload --port P --value BYTES --keys N
//       SETs keys 0 to N-1 once each, in a scattered order.
//   load_client run --port P --value BYTES --keys N --seconds S [options]
//       --connections C   default 50
//       --threads T       default 2
//       --pipeline D      requests in flight on each connection, default 1
//       --rate R          requests per second in total. Without it, sends as fast as the server answers.
//       --gets PERCENT    default 80. The rest are SETs.
//       --fill-misses     after a GET finds nothing, SET that key, as an application using a cache would
//       --seed N          default 1. The same seed sends exactly the same requests, so a warm-up needs its own.
//       --series MS       also report how many replies arrived in each period of this length
//
// --value mixed gives each SET a random size from 16 bytes to 4 KB.
//
// Some keys are far more popular than others (Zipf, exponent 0.99). With --rate, a request's time counts from
// when it was due to be sent, so a server that pauses is charged for every request held up behind the pause.
#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <bit>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <memory>
#include <numeric>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

namespace {

constexpr std::size_t kValueOffsets = 65536;
constexpr std::size_t kLongestMixed = 4096;
constexpr std::int64_t kDrainNs = 10'000'000'000;  // how long to wait for the last replies

std::int64_t now_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

[[noreturn]] void fail(const std::string& what) {
    std::fprintf(stderr, "load_client: %s\n", what.c_str());
    std::exit(2);
}

struct Random {  // splitmix64
    std::uint64_t state;
    std::uint64_t next() {
        std::uint64_t z = (state += 0x9E3779B97F4A7C15u);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9u;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBu;
        return z ^ (z >> 31);
    }
    double unit() { return static_cast<double>(next() >> 11) * 0x1p-53; }
};

// Gray et al., "Quickly generating billion-record synthetic databases". Rank 0 is the most popular.
class Zipf {
public:
    explicit Zipf(std::uint64_t n) : n_(n) {
        for (std::uint64_t i = 1; i <= n; ++i) zeta_ += std::pow(static_cast<double>(i), -kTheta);
        const double zeta2 = 1 + std::pow(2.0, -kTheta);
        eta_ = (1 - std::pow(2.0 / n, 1 - kTheta)) / (1 - zeta2 / zeta_);
    }
    std::uint64_t rank(Random& random) const {
        const double u = random.unit(), uz = u * zeta_;
        if (uz < 1) return 0;
        if (uz < 1 + std::pow(0.5, kTheta)) return std::min<std::uint64_t>(1, n_ - 1);
        return std::min(n_ - 1, static_cast<std::uint64_t>(n_ * std::pow(eta_ * u - eta_ + 1, 1 / (1 - kTheta))));
    }

private:
    static constexpr double kTheta = 0.99;
    std::uint64_t n_;
    double zeta_ = 0, eta_ = 0;
};

// Counts times in buckets about 1.5% wide.
class Histogram {
public:
    void add(std::int64_t ns) {
        const std::uint64_t v = std::max<std::int64_t>(ns, 0);
        ++counts_[bucket(v)];
        ++total_;
        max_ = std::max(max_, v);
    }
    void merge(const Histogram& other) {
        for (std::size_t i = 0; i < counts_.size(); ++i) counts_[i] += other.counts_[i];
        total_ += other.total_;
        max_ = std::max(max_, other.max_);
    }
    double microseconds(double fraction) const {
        const auto wanted = static_cast<std::uint64_t>(std::ceil(fraction * total_));
        std::uint64_t seen = 0;
        for (std::size_t i = 0; i < counts_.size(); ++i)
            if ((seen += counts_[i]) >= wanted && counts_[i] > 0) return std::min(top(i), max_) / 1000.0;
        return max_ / 1000.0;
    }

private:
    static constexpr int kBits = 6;
    static std::size_t bucket(std::uint64_t v) {
        if (v < (1u << kBits)) return v;
        const int shift = std::bit_width(v) - 1 - kBits;
        return ((shift + 1) << kBits) + ((v >> shift) - (1u << kBits));
    }
    static std::uint64_t top(std::size_t i) {
        if (i < (1u << kBits)) return i;
        const int shift = static_cast<int>(i >> kBits) - 1;
        return (((i & ((1u << kBits) - 1)) + (1u << kBits) + 1) << shift) - 1;
    }
    std::array<std::uint64_t, 4096> counts_{};
    std::uint64_t total_ = 0, max_ = 0;
};

struct Options {
    int port = 0, connections = 50, threads = 2, pipeline = 1, gets = 80, series_ms = 0;
    std::size_t value = 0;  // 0 means mixed
    std::uint64_t keys = 0, seed = 1;
    double seconds = 0, rate = 0;
    bool fill_misses = false, preload = false;
};

struct Totals {
    std::uint64_t replies = 0, gets = 0, hits = 0, wrong = 0, missing = 0;
    std::string first_problem;
    Histogram times;
    std::vector<std::uint64_t> series;
};

struct Request {
    std::uint64_t key;
    bool get;
    std::int64_t due;
};

struct Connection {
    int fd = -1;
    std::deque<Request> waiting;  // sent, in order, and not yet answered
    std::deque<std::uint64_t> fills;
    std::string out, in;
    std::size_t out_start = 0, in_start = 0;
    std::size_t in_needed = 1;
    bool watching_out = false;
};

class Worker {
public:
    Worker(const Options& options, const Zipf* zipf, const std::string& values, int index)
        : o_(options), zipf_(zipf), values_(values), random_{o_.seed * 1000 + static_cast<std::uint64_t>(index)}, index_(index) {
        // Spread popular ranks over the key space with a step that shares no factor with its size.
        step_ = static_cast<std::uint64_t>(o_.keys * 0.618) + 1;
        while (std::gcd(step_, o_.keys) != 1) ++step_;
        epoll_ = epoll_create1(0);
        const int count = o_.connections / o_.threads + (index < o_.connections % o_.threads);
        connections_ = std::vector<Connection>(count);
        for (int i = 0; i < count; ++i) open(i);
    }
    ~Worker() {
        for (Connection& c : connections_) close(c.fd);
        close(epoll_);
    }

    void run(std::int64_t start, std::int64_t end) {
        start_ = start;
        end_ = end;
        if (o_.series_ms > 0) totals.series.resize(static_cast<std::size_t>((end - start) / (o_.series_ms * 1'000'000LL)));
        while (now_ns() < start) {}
        if (o_.preload) next_ = index_;
        if (o_.rate > 0) paced();
        else {
            for (Connection& c : connections_) top_up(c);
            while (in_flight_ > 0 && ok()) poll(100);
        }
        totals.missing = in_flight_ + late_.size();
    }

    Totals totals;

private:
    void open(int i) {
        Connection& c = connections_[i];
        c.fd = socket(AF_INET, SOCK_STREAM, 0);
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_port = htons(static_cast<std::uint16_t>(o_.port));
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        if (connect(c.fd, reinterpret_cast<sockaddr*>(&address), sizeof address) != 0) fail("cannot connect");
        const int on = 1;
        setsockopt(c.fd, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on);
        epoll_event event{};
        event.events = EPOLLIN;
        event.data.u32 = i;
        epoll_ctl(epoll_, EPOLL_CTL_ADD, c.fd, &event);
    }

    // Requests fall due at even intervals and go to whichever connection is free.
    void paced() {
        const double gap = 1e9 * o_.threads / o_.rate;
        std::int64_t made = 0;
        const double first = start_ + gap * index_ / o_.threads;
        for (Connection& c : connections_) idle_.push_back(&c);
        for (;;) {
            const std::int64_t now = now_ns();
            for (std::int64_t due; (due = static_cast<std::int64_t>(first + gap * made)) <= now && due < end_; ++made) late_.push_back(due);
            while (!late_.empty() && !idle_.empty()) {
                Connection* c = idle_.front();
                idle_.pop_front();
                send_next(*c, late_.front());
                late_.pop_front();
                flush(*c);
            }
            if (!ok() || (now >= end_ && in_flight_ == 0 && late_.empty())) return;
            poll(0);  // this thread has a core to itself, and sleeping would make it late
        }
    }

    bool ok() const { return !broken_ && now_ns() < end_ + kDrainNs; }

    // As-fast-as-possible mode: keeps the connection's share of requests in flight.
    void top_up(Connection& c) {
        while (static_cast<int>(c.waiting.size()) < (o_.preload ? 64 : o_.pipeline)) {
            const std::int64_t now = now_ns();
            if (o_.preload ? next_ >= o_.keys : now >= end_) break;
            send_next(c, now);
        }
        flush(c);
    }

    void send_next(Connection& c, std::int64_t due) {
        std::uint64_t key;
        bool get = false;
        if (o_.preload) {
            key = scatter(next_);
            next_ += o_.threads;
        } else if (!c.fills.empty()) {
            key = c.fills.front();
            c.fills.pop_front();
        } else {
            key = scatter(zipf_->rank(random_));
            get = random_.next() % 100 < static_cast<std::uint64_t>(o_.gets);
        }
        append_request(c.out, key, get);
        c.waiting.push_back({key, get, due});
        ++in_flight_;
    }

    void append_request(std::string& out, std::uint64_t key, bool get) {
        char line[64];
        if (get) {
            out.append(line, std::snprintf(line, sizeof line, "GET key:%012llu\n", static_cast<unsigned long long>(key)));
            return;
        }
        // From 16 bytes to 4 KB, with each doubling equally likely.
        const std::size_t size = o_.value ? o_.value : static_cast<std::size_t>(16 * std::pow(2.0, 8 * random_.unit()));
        out.append(line, std::snprintf(line, sizeof line, "SET key:%012llu %zu\n", static_cast<unsigned long long>(key), size));
        out.append(values_, offset(key), size);
        out += '\n';
    }

    std::uint64_t scatter(std::uint64_t rank) const { return rank * step_ % o_.keys; }
    static std::size_t offset(std::uint64_t key) { return key * 2654435761u % kValueOffsets; }

    void flush(Connection& c) {
        while (c.out_start < c.out.size()) {
            const ssize_t n = send(c.fd, c.out.data() + c.out_start, c.out.size() - c.out_start, MSG_NOSIGNAL | MSG_DONTWAIT);
            if (n < 0) {
                if (errno == EINTR) continue;
                if (errno != EAGAIN) return problem("lost connection while sending");
                watch_out(c, true);
                return;
            }
            c.out_start += n;
        }
        c.out.clear();
        c.out_start = 0;
        watch_out(c, false);
    }

    void watch_out(Connection& c, bool on) {
        if (c.watching_out == on) return;
        c.watching_out = on;
        epoll_event event{};
        event.events = on ? EPOLLIN | EPOLLOUT : EPOLLIN;
        event.data.u32 = static_cast<std::uint32_t>(&c - connections_.data());
        epoll_ctl(epoll_, EPOLL_CTL_MOD, c.fd, &event);
    }

    void poll(int timeout_ms) {
        epoll_event events[128];
        const int count = epoll_wait(epoll_, events, 128, timeout_ms);
        for (int i = 0; i < count && !broken_; ++i) {
            Connection& c = connections_[events[i].data.u32];
            if (events[i].events & EPOLLOUT) flush(c);
            if (events[i].events & ~EPOLLOUT) receive(c);
        }
    }

    void receive(Connection& c) {
        const ssize_t n = recv(c.fd, buffer_.data(), buffer_.size(), MSG_DONTWAIT);
        if (n < 0 && (errno == EAGAIN || errno == EINTR)) return;
        if (n <= 0) return problem("server closed the connection");
        const std::int64_t now = now_ns();
        c.in.append(buffer_.data(), n);
        bool answered = false;
        while (!broken_ && c.in.size() - c.in_start >= c.in_needed && take_reply(c, now)) answered = true;
        if (c.in_start == c.in.size()) {
            c.in.clear();
            c.in_start = 0;
        } else if (c.in_start > 65536) {
            c.in.erase(0, c.in_start);
            c.in_start = 0;
        }
        if (!answered || broken_) return;
        if (o_.rate > 0) idle_.push_back(&c);
        else top_up(c);
    }

    bool take_reply(Connection& c, std::int64_t now) {
        const std::string_view in = std::string_view(c.in).substr(c.in_start);
        const std::size_t line_end = in.find('\n');
        if (line_end == std::string_view::npos) return false;
        const std::string_view line = in.substr(0, line_end);
        if (c.waiting.empty()) return problem("reply without a request"), false;
        const Request& request = c.waiting.front();
        std::size_t used = line_end + 1;
        bool good, hit = false;
        if (request.get && line.starts_with("VALUE ")) {
            const std::size_t size = std::strtoul(line.data() + 6, nullptr, 10);
            if (in.size() < used + size + 1) {
                c.in_needed = used + size + 1;
                return false;
            }
            hit = true;
            good = (o_.value ? size == o_.value : size >= 16 && size <= kLongestMixed) &&
                   std::memcmp(in.data() + used, values_.data() + offset(request.key), size) == 0 && in[used + size] == '\n';
            used += size + 1;
        } else {
            good = line == (request.get ? "NOT_FOUND" : "OK");
        }
        c.in_needed = 1;
        if (!good) {
            ++totals.wrong;
            if (totals.first_problem.empty()) totals.first_problem = "wrong reply: " + std::string(line.substr(0, 60));
            if (!hit) return problem(""), false;
        }
        ++totals.replies;
        totals.gets += request.get;
        totals.hits += hit;
        totals.times.add(now - request.due);
        if (const auto at = o_.series_ms ? static_cast<std::size_t>((now - start_) / (o_.series_ms * 1'000'000LL)) : 0; at < totals.series.size())
            ++totals.series[at];
        if (request.get && !hit && o_.fill_misses) c.fills.push_back(request.key);
        c.waiting.pop_front();
        --in_flight_;
        c.in_start += used;
        return true;
    }

    void problem(const char* what) {
        broken_ = true;
        if (totals.first_problem.empty()) totals.first_problem = what;
    }

    const Options& o_;
    const Zipf* zipf_;
    const std::string& values_;
    Random random_;
    int index_, epoll_;
    std::uint64_t step_ = 1, next_ = 0, in_flight_ = 0;
    std::int64_t start_ = 0, end_ = 0;
    std::vector<Connection> connections_;
    std::deque<Connection*> idle_;
    std::deque<std::int64_t> late_;  // due, but every connection is busy
    std::vector<char> buffer_ = std::vector<char>(1 << 18);
    bool broken_ = false;
};

Options parse(int argc, char** argv) {
    Options o;
    const std::string mode = argc > 1 ? argv[1] : "";
    if (mode != "preload" && mode != "run") fail("first argument must be preload or run");
    o.preload = mode == "preload";
    for (int i = 2; i < argc; ++i) {
        const std::string name = argv[i];
        if (name == "--fill-misses") {
            o.fill_misses = true;
            continue;
        }
        if (++i == argc) fail(name + " needs a value");
        const std::string v = argv[i];
        if (name == "--port") o.port = std::stoi(v);
        else if (name == "--value") o.value = v == "mixed" ? 0 : std::stoul(v);
        else if (name == "--keys") o.keys = std::stoull(v);
        else if (name == "--seed") o.seed = std::stoull(v);
        else if (name == "--seconds") o.seconds = std::stod(v);
        else if (name == "--connections") o.connections = std::stoi(v);
        else if (name == "--threads") o.threads = std::stoi(v);
        else if (name == "--pipeline") o.pipeline = std::stoi(v);
        else if (name == "--rate") o.rate = std::stod(v);
        else if (name == "--gets") o.gets = std::stoi(v);
        else if (name == "--series") o.series_ms = std::stoi(v);
        else fail("unknown option " + name);
    }
    if (o.preload) o.connections = o.threads = 2;
    o.threads = std::min(o.threads, o.connections);
    if (o.port == 0 || o.keys == 0 || o.connections < 1 || (!o.preload && o.seconds <= 0)) fail("missing options");
    return o;
}

}  // namespace

int main(int argc, char** argv) {
    const Options o = parse(argc, argv);
    Random random{7};
    std::string values(kValueOffsets + std::max(o.value, kLongestMixed), '\0');
    for (char& c : values) c = static_cast<char>(random.next());
    std::unique_ptr<Zipf> zipf;
    if (!o.preload) zipf = std::make_unique<Zipf>(o.keys);

    std::vector<std::unique_ptr<Worker>> workers;
    for (int i = 0; i < o.threads; ++i) workers.push_back(std::make_unique<Worker>(o, zipf.get(), values, i));
    const std::int64_t start = now_ns() + 5'000'000;
    const std::int64_t end = start + static_cast<std::int64_t>((o.preload ? 60 : o.seconds) * 1e9);
    std::vector<std::thread> threads;
    for (auto& worker : workers) threads.emplace_back([&worker, start, end] { worker->run(start, end); });
    for (std::thread& thread : threads) thread.join();
    const double took = (now_ns() - start) / 1e9;

    Totals all;
    for (auto& worker : workers) {
        const Totals& t = worker->totals;
        all.replies += t.replies;
        all.gets += t.gets;
        all.hits += t.hits;
        all.wrong += t.wrong;
        all.missing += t.missing;
        all.times.merge(t.times);
        if (all.first_problem.empty()) all.first_problem = t.first_problem;
        all.series.resize(std::max(all.series.size(), t.series.size()));
        for (std::size_t i = 0; i < t.series.size(); ++i) all.series[i] += t.series[i];
    }
    std::printf("{\"replies\": %llu, \"seconds\": %.4f, \"per_second\": %.1f, \"gets\": %llu, \"hits\": %llu, "
                "\"wrong\": %llu, \"missing\": %llu, \"problem\": \"%s\", \"us\": {",
                static_cast<unsigned long long>(all.replies), took, all.replies / took,
                static_cast<unsigned long long>(all.gets), static_cast<unsigned long long>(all.hits),
                static_cast<unsigned long long>(all.wrong), static_cast<unsigned long long>(all.missing),
                all.first_problem.c_str());
    for (auto [name, fraction] : std::initializer_list<std::pair<const char*, double>>{
             {"p50", .5}, {"p90", .9}, {"p99", .99}, {"p99.9", .999}, {"p99.99", .9999}, {"max", 1}})
        std::printf("%s\"%s\": %.1f", name == std::string("p50") ? "" : ", ", name, all.times.microseconds(fraction));
    std::printf("}, \"series\": [");
    for (std::size_t i = 0; i < all.series.size(); ++i)
        std::printf("%s%llu", i ? ", " : "", static_cast<unsigned long long>(all.series[i]));
    std::printf("]}\n");
    return all.wrong || all.missing || !all.first_problem.empty();
}
