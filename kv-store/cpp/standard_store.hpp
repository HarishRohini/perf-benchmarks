// The ordinary C++ version: std::unordered_map for lookups, std::list for recency.
#pragma once

#include <cstddef>
#include <cstdint>
#include <list>
#include <string>
#include <string_view>
#include <unordered_map>

namespace kv {

inline constexpr std::size_t kMaxKeyBytes = 250;

class StandardStore {
public:
    // budget: the most key and value bytes to hold before evicting.
    explicit StandardStore(std::uint64_t budget) : budget_(budget) {}

    // The map's keys point into the list, so a copy would point at the original.
    StandardStore(const StandardStore&) = delete;
    StandardStore& operator=(const StandardStore&) = delete;

    // Returns false, changing nothing, if the key is invalid or the entry could never fit.
    bool set(std::string_view key, std::string_view value) {
        if (key.empty() || key.size() > kMaxKeyBytes || key.size() + value.size() > budget_) return false;
        if (auto found = index_.find(key); found != index_.end()) {
            Entry& entry = *found->second;
            data_bytes_ -= entry.value.size();
            // assign() alone never gives memory back, so a value that was once large would stay large.
            const std::size_t room = entry.value.capacity();
            if (value.size() > room || value.size() < room / 2) {
                entry.value = std::string(value);
            } else {
                entry.value.assign(value);
            }
            data_bytes_ += value.size();
            entries_.splice(entries_.begin(), entries_, found->second);
        } else {
            entries_.emplace_front(std::string(key), std::string(value));
            index_.emplace(entries_.front().key, entries_.begin());
            data_bytes_ += key.size() + value.size();
        }
        while (data_bytes_ > budget_) evict_oldest();
        return true;
    }

    // If found, calls sink.begin(length), then sink.append(data, size) until the value is complete.
    template <class Sink>
    bool get(std::string_view key, Sink&& sink) {
        auto found = index_.find(key);
        if (found == index_.end()) return false;
        entries_.splice(entries_.begin(), entries_, found->second);
        const std::string& value = found->second->value;
        sink.begin(value.size());
        sink.append(value.data(), value.size());
        return true;
    }

    bool del(std::string_view key) {
        auto found = index_.find(key);
        if (found == index_.end()) return false;
        auto entry = found->second;
        data_bytes_ -= entry->key.size() + entry->value.size();
        index_.erase(found);
        entries_.erase(entry);
        return true;
    }

    std::uint64_t entries() const { return entries_.size(); }
    std::uint64_t data_bytes() const { return data_bytes_; }
    std::uint64_t evictions() const { return evictions_; }

    // For tests: calls visit(key) from least to most recently used.
    template <class Visit>
    void visit_oldest_first(Visit&& visit) const {
        for (auto it = entries_.rbegin(); it != entries_.rend(); ++it) visit(std::string(it->key));
    }

private:
    struct Entry {
        Entry(std::string k, std::string v) : key(std::move(k)), value(std::move(v)) {}
        std::string key;
        std::string value;
    };

    void evict_oldest() {
        const Entry& oldest = entries_.back();
        data_bytes_ -= oldest.key.size() + oldest.value.size();
        index_.erase(oldest.key);
        entries_.pop_back();
        ++evictions_;
    }

    std::uint64_t budget_;
    std::uint64_t data_bytes_ = 0;
    std::uint64_t evictions_ = 0;
    std::list<Entry> entries_;  // most recently used first
    std::unordered_map<std::string_view, std::list<Entry>::iterator> index_;
};

}  // namespace kv
