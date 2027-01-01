// The C++ server: one thread, one epoll event loop. java/kv/Server.java works the same way.
//
//   server <port> standard <budget>
//   server <port> tuned <budget> <slots> <max entries> <slot bytes>
//
// Port 0 picks a free port. Prints "ready <port>" once it is accepting connections. Linux only.
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <string_view>
#include <vector>

#include "protocol.hpp"
#include "standard_store.hpp"
#include "tuned_store.hpp"

namespace {

constexpr std::size_t kInputBytes = 16 << 10;      // starting size of a connection's input buffer
constexpr std::size_t kKeepBytes = 64 << 10;       // idle buffers bigger than this are given back
constexpr std::size_t kMaxReplyBytes = 256 << 10;  // stop serving a client with this much still to read

[[noreturn]] void fail(const char* what) {
    std::perror(what);
    std::exit(1);
}

struct Connection {
    explicit Connection(int f) : fd(f) {}
    ~Connection() { close(fd); }
    Connection(const Connection&) = delete;
    Connection& operator=(const Connection&) = delete;

    int fd;
    std::unique_ptr<char[]> in;  // unserved input is in[in_start, in_end)
    std::size_t in_size = 0, in_start = 0, in_end = 0;
    std::size_t needed = 1;  // bytes of input worth trying to serve again with
    std::string out;         // unsent replies start at out_start
    std::size_t out_start = 0;
    bool writing = false;  // waiting to send replies, and so not reading
    bool broken = false;   // no longer serving requests: see Outcome::kBroken
    bool ended = false;    // the client will send nothing more
};

template <class Store>
class Server {
public:
    Server(Store& store, int port) : store_(store) {
        epoll_ = epoll_create1(0);
        listener_ = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK, 0);
        if (epoll_ < 0 || listener_ < 0) fail("socket");
        const int on = 1;
        setsockopt(listener_, SOL_SOCKET, SO_REUSEADDR, &on, sizeof on);
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_port = htons(static_cast<std::uint16_t>(port));
        socklen_t size = sizeof address;
        if (bind(listener_, reinterpret_cast<sockaddr*>(&address), size) != 0) fail("bind");
        if (listen(listener_, 1024) != 0) fail("listen");
        getsockname(listener_, reinterpret_cast<sockaddr*>(&address), &size);
        watch(listener_, EPOLLIN, EPOLL_CTL_ADD);
        std::printf("ready %d\n", ntohs(address.sin_port));
        std::fflush(stdout);
    }

    [[noreturn]] void run() {
        epoll_event events[256];
        for (;;) {
            const int count = epoll_wait(epoll_, events, 256, -1);
            if (count < 0 && errno != EINTR) fail("epoll_wait");
            for (int i = 0; i < count; ++i) {
                const int fd = events[i].data.fd;
                if (fd == listener_) accept_all();
                else if (!on_ready(*connections_[fd])) connections_[fd].reset();
            }
        }
    }

private:
    void watch(int fd, std::uint32_t events, int action) {
        epoll_event event{};
        event.events = events;
        event.data.fd = fd;
        if (epoll_ctl(epoll_, action, fd, &event) != 0) fail("epoll_ctl");
    }

    void accept_all() {
        for (;;) {
            const int fd = accept4(listener_, nullptr, nullptr, SOCK_NONBLOCK);
            if (fd < 0) {
                if (errno == EINTR || errno == ECONNABORTED) continue;
                if (errno != EAGAIN) std::perror("accept");
                return;
            }
            const int on = 1;
            setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on);
            if (connections_.size() <= static_cast<std::size_t>(fd)) connections_.resize(fd + 1);
            connections_[fd] = std::make_unique<Connection>(fd);
            watch(fd, EPOLLIN, EPOLL_CTL_ADD);
        }
    }

    // Returns false when the connection is finished with.
    bool on_ready(Connection& c) {
        if (!c.writing && !read_some(c)) return false;
        for (;;) {
            const bool waiting_for_input = serve(c);
            if (!send_replies(c)) return false;
            if (c.out_start < c.out.size()) {  // the client is slow to read: wait for it
                if (!c.writing) watch(c.fd, EPOLLOUT, EPOLL_CTL_MOD);
                c.writing = true;
                return true;
            }
            if (waiting_for_input) break;
        }
        if (c.ended) return false;
        if (c.writing) watch(c.fd, EPOLLIN, EPOLL_CTL_MOD);
        c.writing = false;
        // Closing at once could destroy the error reply on its way, so wait for the client to close.
        if (c.broken) shutdown(c.fd, SHUT_WR);
        if (c.out.capacity() > kKeepBytes) c.out = std::string();
        if (c.in_start == c.in_end && c.in_size > kKeepBytes) {
            c.in.reset();
            c.in_size = 0;
        }
        return true;
    }

    bool read_some(Connection& c) {
        if (c.broken) c.in_start = c.in_end;  // discard it
        const std::size_t held = c.in_end - c.in_start;
        if (c.in_size < std::max(c.needed, held + 1)) {
            const std::size_t size = std::max({c.needed, held + 1, kInputBytes});
            auto bigger = std::make_unique_for_overwrite<char[]>(size);
            if (held > 0) std::memcpy(bigger.get(), c.in.get() + c.in_start, held);
            c.in = std::move(bigger);
            c.in_size = size;
        } else if (c.in_start > 0 && held > 0) {
            std::memmove(c.in.get(), c.in.get() + c.in_start, held);
        }
        c.in_start = 0;
        c.in_end = held;
        const ssize_t n = recv(c.fd, c.in.get() + held, c.in_size - held, 0);
        if (n < 0) return errno == EAGAIN || errno == EINTR;
        if (n == 0) c.ended = true;
        c.in_end += n;
        return true;
    }

    // Serves complete requests. Returns false if it stopped because too many replies are waiting.
    bool serve(Connection& c) {
        while (!c.broken) {
            if (c.out.size() - c.out_start >= kMaxReplyBytes) return false;
            const std::string_view input(c.in.get() + c.in_start, c.in_end - c.in_start);
            if (input.size() < c.needed) return true;
            const kv::Served served = kv::serve_one(store_, input, c.out);
            if (served.outcome == kv::Outcome::kNeedMore) {
                c.needed = served.bytes;
                return true;
            }
            c.broken = served.outcome == kv::Outcome::kBroken;
            c.in_start += served.bytes;
            c.needed = 1;
        }
        return true;
    }

    bool send_replies(Connection& c) {
        while (c.out_start < c.out.size()) {
            const ssize_t n = send(c.fd, c.out.data() + c.out_start, c.out.size() - c.out_start, MSG_NOSIGNAL);
            if (n < 0) {
                if (errno == EINTR) continue;
                return errno == EAGAIN;
            }
            c.out_start += n;
        }
        c.out.clear();
        c.out_start = 0;
        return true;
    }

    Store& store_;
    int epoll_ = -1, listener_ = -1;
    std::vector<std::unique_ptr<Connection>> connections_;  // by file descriptor
};

template <class Store>
void run(Store&& store, int port) {
    Server(store, port).run();
}

}  // namespace

int main(int argc, char** argv) {
    // As a container's first process, nothing else would stop it on request.
    for (int signal : {SIGINT, SIGTERM}) std::signal(signal, [](int) { _exit(0); });
    const std::string kind = argc > 3 ? argv[2] : "";
    if (kind == "standard" && argc == 4) {
        run(kv::StandardStore(std::stoull(argv[3])), std::stoi(argv[1]));
    } else if (kind == "tuned" && argc == 7) {
        run(kv::TunedStore(std::stoull(argv[3]), std::stoul(argv[4]), std::stoul(argv[5]), std::stoul(argv[6])),
            std::stoi(argv[1]));
    }
    std::fprintf(stderr, "usage: server <port> standard <budget>\n"
                         "       server <port> tuned <budget> <slots> <max entries> <slot bytes>\n");
    return 2;
}
