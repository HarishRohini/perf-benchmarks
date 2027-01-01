// Linked into build/server_counting only. Counts every byte the server asks for, and prints the total on SIGUSR1.
#include <unistd.h>

#include <csignal>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <new>

namespace {

unsigned long long asked_for = 0;  // the server has one thread

void* take(std::size_t size, std::size_t align) {
    asked_for += size;
    void* p = align > alignof(std::max_align_t) ? std::aligned_alloc(align, (size + align - 1) / align * align)
                                                : std::malloc(size ? size : 1);
    if (!p) throw std::bad_alloc();
    return p;
}

[[gnu::constructor]] void listen_for_signal() {
    std::signal(SIGUSR1, [](int) {
        char line[48];
        const int n = std::snprintf(line, sizeof line, "allocated %llu\n", asked_for);
        if (write(2, line, n) != n) _exit(1);
    });
}

}  // namespace

void* operator new(std::size_t size) { return take(size, 0); }
void* operator new(std::size_t size, std::align_val_t align) { return take(size, static_cast<std::size_t>(align)); }
void* operator new[](std::size_t size) { return take(size, 0); }
void operator delete(void* p) noexcept { std::free(p); }
void operator delete(void* p, std::size_t) noexcept { std::free(p); }
void operator delete(void* p, std::align_val_t) noexcept { std::free(p); }
void operator delete(void* p, std::size_t, std::align_val_t) noexcept { std::free(p); }
void operator delete[](void* p) noexcept { std::free(p); }
void operator delete[](void* p, std::size_t) noexcept { std::free(p); }
