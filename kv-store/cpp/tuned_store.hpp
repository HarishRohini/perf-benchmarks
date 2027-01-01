// The tuned C++ version: everything lives in one block of memory allocated at startup.
// java/kv/TunedStore.java uses the same layout and algorithms. Keep the two in step.
//
//   block:       [ index: one 4-byte slot number per cell ][ slots, all the same size ]
//
//   first slot:  next slot | newer entry | older entry | hash | value length | key length | payload
//                0           4             8             12     16             20           22
//   later slots: next slot | payload
//                0           4
//
// The key and then the value fill the payload bytes, running on into later slots if needed.
// The slot size is set at startup. It works best when a typical entry just fits in one slot: smaller slots
// split entries into pieces, and larger ones waste space. slot_bytes_for() picks that size.
// Slot numbers start at 1, so 0 means "none". The index uses open addressing with linear probing.
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <new>
#include <stdexcept>
#include <string>
#include <string_view>

namespace kv {

class TunedStore {
public:
    static constexpr std::size_t kMaxKeyBytes = 250;
    static constexpr std::size_t kCacheLine = 64;  // slot sizes are a multiple of this

    // budget: the most key and value bytes to hold before evicting.
    // slots and max_entries fix the size of the block. Running out of either also evicts.
    TunedStore(std::uint64_t budget, std::uint32_t slots, std::uint32_t max_entries, std::uint32_t slot_bytes)
        : budget_(budget), slots_(slots), max_entries_(max_entries), slot_bytes_(slot_bytes),
          cells_(std::uint64_t{max_entries} + max_entries / 3 + 1) {
        if (slots == 0 || max_entries == 0 || slots == std::numeric_limits<std::uint32_t>::max())
            throw std::invalid_argument("slots and max_entries must be positive");
        if (slot_bytes == 0 || slot_bytes % kCacheLine != 0)
            throw std::invalid_argument("slot_bytes must be a multiple of 64");
        slots_start_ = (cells_ * 4 + kCacheLine - 1) / kCacheLine * kCacheLine;
        block_.reset(static_cast<char*>(::operator new(memory_bytes(), std::align_val_t{kCacheLine})));
        std::memset(block_.get(), 0, slots_start_);
    }

    // Returns false, changing nothing, if the key is invalid or the entry could never fit.
    bool set(std::string_view key, std::string_view value) {
        const std::uint64_t size = key.size() + value.size();
        if (key.empty() || key.size() > kMaxKeyBytes || size > budget_) return false;
        const std::uint64_t needed = slots_for(size, slot_bytes_);
        if (needed > slots_) return false;

        const std::uint32_t hash = hash_of(key);
        std::uint32_t ref = find(key, hash);
        if (ref != 0) {
            const std::uint64_t old_size = size_of(ref);
            if (slots_for(old_size, slot_bytes_) == needed) {  // overwrite in place
                write(ref, key, value);
                data_bytes_ += size - old_size;
                move_to_front(ref);
                while (data_bytes_ > budget_) evict_oldest();
                return true;
            }
            remove(ref);
        }
        while (data_bytes_ + size > budget_ || used_slots_ + needed > slots_ || entries_ == max_entries_)
            evict_oldest();

        ref = allocate(needed);
        put32(ref, kHash, hash);
        write(ref, key, value);
        link_front(ref);
        std::uint64_t cell = home(hash);
        while (cell_at(cell) != 0) cell = next_cell(cell);
        set_cell(cell, ref);
        data_bytes_ += size;
        ++entries_;
        return true;
    }

    // If found, calls sink.begin(length), then sink.append(data, size) until the value is complete.
    template <class Sink>
    bool get(std::string_view key, Sink&& sink) {
        std::uint32_t ref = find(key, hash_of(key));
        if (ref == 0) return false;
        move_to_front(ref);

        std::size_t left = get32(ref, kValueLength);
        sink.begin(left);
        std::size_t skip = key.size(), start = kFirstStart, room = slot_bytes_ - kFirstStart;
        while (left > 0) {
            if (skip < room) {
                const std::size_t n = std::min(room - skip, left);
                sink.append(slot(ref) + start + skip, n);
                left -= n;
                skip = 0;
            } else {
                skip -= room;
            }
            ref = get32(ref, kNext);
            start = kNextStart;
            room = slot_bytes_ - kNextStart;
        }
        return true;
    }

    bool del(std::string_view key) {
        const std::uint32_t ref = find(key, hash_of(key));
        if (ref == 0) return false;
        remove(ref);
        return true;
    }

    std::uint64_t entries() const { return entries_; }
    std::uint64_t data_bytes() const { return data_bytes_; }
    std::uint64_t evictions() const { return evictions_; }
    std::uint64_t memory_bytes() const { return slots_start_ + std::uint64_t{slots_} * slot_bytes_; }

    // The smallest slot that holds an entry of this size (key plus value) whole.
    static constexpr std::uint64_t slot_bytes_for(std::uint64_t size) {
        return (kFirstStart + size + kCacheLine - 1) / kCacheLine * kCacheLine;
    }

    static constexpr std::uint64_t slots_for(std::uint64_t size, std::uint64_t slot_bytes) {
        const std::uint64_t first = slot_bytes - kFirstStart, next = slot_bytes - kNextStart;
        return size <= first ? 1 : 1 + (size - first + next - 1) / next;
    }

    // For tests: calls visit(key) from least to most recently used, and throws if the
    // links, index or slot counts disagree with each other.
    template <class Visit>
    void visit_oldest_first(Visit&& visit) const {
        std::uint64_t seen = 0, data = 0, used = 0, filled = 0, free = 0;
        std::uint32_t older = 0;
        for (std::uint32_t ref = oldest_; ref != 0; older = ref, ref = get32(ref, kNewer)) {
            const std::string key = key_of(ref);
            if (get32(ref, kOlder) != older || find(key, hash_of(key)) != ref || ++seen > entries_)
                throw std::logic_error("links or index are broken");
            for (std::uint32_t s = ref; s != 0; s = get32(s, kNext)) ++used;
            data += size_of(ref);
            visit(key);
        }
        for (std::uint64_t cell = 0; cell < cells_; ++cell) filled += cell_at(cell) != 0;
        for (std::uint32_t s = free_; s != 0; s = get32(s, kNext)) ++free;
        if (older != newest_ || seen != entries_ || filled != entries_ || data != data_bytes_ ||
            used != used_slots_ || used + free != touched_slots_)
            throw std::logic_error("counts are broken");
    }

private:
    static constexpr std::size_t kNext = 0, kNewer = 4, kOlder = 8, kHash = 12, kValueLength = 16,
                                 kKeyLength = 20, kFirstStart = 22, kNextStart = 4;

    struct Free {
        void operator()(char* p) const { ::operator delete(p, std::align_val_t{kCacheLine}); }
    };

    char* slot(std::uint32_t ref) const { return block_.get() + slots_start_ + std::uint64_t{ref - 1} * slot_bytes_; }

    std::uint32_t get32(std::uint32_t ref, std::size_t field) const {
        std::uint32_t v;
        std::memcpy(&v, slot(ref) + field, 4);
        return v;
    }
    void put32(std::uint32_t ref, std::size_t field, std::uint32_t v) { std::memcpy(slot(ref) + field, &v, 4); }

    std::uint32_t cell_at(std::uint64_t cell) const {
        std::uint32_t v;
        std::memcpy(&v, block_.get() + cell * 4, 4);
        return v;
    }
    void set_cell(std::uint64_t cell, std::uint32_t ref) { std::memcpy(block_.get() + cell * 4, &ref, 4); }
    std::uint64_t next_cell(std::uint64_t cell) const { return cell + 1 == cells_ ? 0 : cell + 1; }
    std::uint64_t home(std::uint32_t hash) const { return hash * cells_ >> 32; }

    std::size_t key_length(std::uint32_t ref) const { return static_cast<unsigned char>(slot(ref)[kKeyLength]); }
    std::uint64_t size_of(std::uint32_t ref) const { return key_length(ref) + std::uint64_t{get32(ref, kValueLength)}; }

    // Eight bytes at a time. Assumes a little-endian CPU, as on every current PC and Mac.
    static std::uint32_t hash_of(std::string_view key) {
        constexpr std::uint64_t kMultiplier = 0x9E3779B97F4A7C15u;
        std::uint64_t h = key.size() * kMultiplier;
        const char* p = key.data();
        std::size_t left = key.size();
        for (; left > 0; ) {
            std::uint64_t word = 0;
            const std::size_t n = std::min<std::size_t>(left, 8);
            if (n == 8) std::memcpy(&word, p, 8);
            else for (std::size_t i = 0; i < n; ++i) word |= std::uint64_t{static_cast<unsigned char>(p[i])} << (8 * i);
            h = (h ^ word) * kMultiplier;
            h ^= h >> 32;
            p += n;
            left -= n;
        }
        return static_cast<std::uint32_t>(h * kMultiplier >> 32);
    }

    std::uint32_t find(std::string_view key, std::uint32_t hash) const {
        for (std::uint64_t cell = home(hash);; cell = next_cell(cell)) {
            const std::uint32_t ref = cell_at(cell);
            if (ref == 0) return 0;
            if (get32(ref, kHash) == hash && key_matches(ref, key)) return ref;
        }
    }

    bool key_matches(std::uint32_t ref, std::string_view key) const {
        if (key_length(ref) != key.size()) return false;
        std::size_t start = kFirstStart, room = slot_bytes_ - kFirstStart;
        for (;;) {
            const std::size_t n = std::min(room, key.size());
            if (std::memcmp(slot(ref) + start, key.data(), n) != 0) return false;
            key.remove_prefix(n);
            if (key.empty()) return true;
            ref = get32(ref, kNext);
            start = kNextStart;
            room = slot_bytes_ - kNextStart;
        }
    }

    std::string key_of(std::uint32_t ref) const {
        std::string key;
        std::size_t left = key_length(ref), start = kFirstStart, room = slot_bytes_ - kFirstStart;
        while (left > 0) {
            const std::size_t n = std::min(room, left);
            key.append(slot(ref) + start, n);
            left -= n;
            ref = get32(ref, kNext);
            start = kNextStart;
            room = slot_bytes_ - kNextStart;
        }
        return key;
    }

    // Fills a chain that already has the right number of slots.
    void write(std::uint32_t ref, std::string_view key, std::string_view value) {
        put32(ref, kValueLength, static_cast<std::uint32_t>(value.size()));
        slot(ref)[kKeyLength] = static_cast<char>(key.size());
        std::size_t at = kFirstStart;
        for (std::string_view part : {key, value}) {
            while (!part.empty()) {
                if (at == slot_bytes_) {
                    ref = get32(ref, kNext);
                    at = kNextStart;
                }
                const std::size_t n = std::min(slot_bytes_ - at, part.size());
                std::memcpy(slot(ref) + at, part.data(), n);
                part.remove_prefix(n);
                at += n;
            }
        }
    }

    // Returns a chain of slots. The caller has checked that enough are free.
    std::uint32_t allocate(std::uint64_t count) {
        std::uint32_t chain = 0;
        used_slots_ += count;
        for (; count > 0; --count) {
            std::uint32_t ref = free_;
            if (ref != 0) free_ = get32(ref, kNext);
            else ref = ++touched_slots_;
            put32(ref, kNext, chain);
            chain = ref;
        }
        return chain;
    }

    void link_front(std::uint32_t ref) {
        put32(ref, kNewer, 0);
        put32(ref, kOlder, newest_);
        if (newest_ != 0) put32(newest_, kNewer, ref);
        else oldest_ = ref;
        newest_ = ref;
    }

    void unlink(std::uint32_t ref) {
        const std::uint32_t newer = get32(ref, kNewer), older = get32(ref, kOlder);
        if (newer != 0) put32(newer, kOlder, older);
        else newest_ = older;
        if (older != 0) put32(older, kNewer, newer);
        else oldest_ = newer;
    }

    void move_to_front(std::uint32_t ref) {
        if (ref == newest_) return;
        unlink(ref);
        link_front(ref);
    }

    void evict_oldest() {
        remove(oldest_);
        ++evictions_;
    }

    void remove(std::uint32_t ref) {
        // Find its index cell, then shift later cells back so that no lookup meets a gap.
        std::uint64_t gap = home(get32(ref, kHash));
        while (cell_at(gap) != ref) gap = next_cell(gap);
        for (std::uint64_t cell = next_cell(gap); cell_at(cell) != 0; cell = next_cell(cell)) {
            const std::uint64_t start = home(get32(cell_at(cell), kHash));
            if (distance(start, cell) >= distance(gap, cell)) {
                set_cell(gap, cell_at(cell));
                gap = cell;
            }
        }
        set_cell(gap, 0);

        unlink(ref);
        data_bytes_ -= size_of(ref);
        --entries_;
        while (ref != 0) {
            const std::uint32_t next = get32(ref, kNext);
            put32(ref, kNext, free_);
            free_ = ref;
            --used_slots_;
            ref = next;
        }
    }

    std::uint64_t distance(std::uint64_t from, std::uint64_t to) const {
        return to >= from ? to - from : to + cells_ - from;
    }

    std::uint64_t budget_;
    std::uint32_t slots_, max_entries_;
    std::size_t slot_bytes_;
    std::uint64_t cells_, slots_start_ = 0;
    std::unique_ptr<char, Free> block_;
    std::uint64_t data_bytes_ = 0, entries_ = 0, evictions_ = 0, used_slots_ = 0;
    std::uint32_t touched_slots_ = 0;  // slots handed out at least once
    std::uint32_t free_ = 0, newest_ = 0, oldest_ = 0;
};

}  // namespace kv
