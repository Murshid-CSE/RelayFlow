#pragma once

#include "relay/common.hpp"

namespace relay {
enum class Type : uint8_t {
    begin = 1, state, data, ack, finish, done, error
};
struct Frame {
    Type type;
    Bytes body;
};

void append(Bytes& bytes, uint64_t value, unsigned count);
void append(Bytes& bytes, const Digest& hash);
uint64_t number(const Bytes& data, size_t start, unsigned count);
Digest decode_hash(const Bytes& data, size_t start);
Bytes header(Type type, size_t length);
Type parse_header(const Bytes& bytes, uint32_t& length);
Bytes encode_meta(const Meta& meta);
Meta decode_meta(const Bytes& body);
Bytes encode_state(const Meta& meta, const std::vector<Range>& ranges);
std::vector<Range> decode_state(const Meta& meta, const Bytes& body);
Bytes encode_range(Range range);
struct Gap { uint64_t offset, length; };
std::vector<Gap> holes(const Meta& meta, const std::vector<Range>& saved);

class ChunkSizer {
public:
    ChunkSizer(uint32_t initial, bool adaptive) : bytes_(initial), adaptive_(adaptive) {}
    uint32_t current() const { return bytes_; }
    void observe(double milliseconds);
private:
    uint32_t bytes_;
    bool adaptive_;
    unsigned fast_ = 0;
};
} // namespace relay
