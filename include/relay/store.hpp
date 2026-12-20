#pragma once
#include "relay/common.hpp"
#include <memory>

namespace relay {
class Store {
public:
    explicit Store(const std::string& root);
    ~Store();
    std::vector<Range> begin(const Meta& meta);
    bool put(const Meta& meta, uint64_t offset, const Bytes& data, const Digest& expected);
    void finish(const Meta& meta);
private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};
} // namespace relay
