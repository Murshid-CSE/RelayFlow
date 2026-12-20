#include "relay/protocol.hpp"

#include <algorithm>

namespace relay {
namespace {
constexpr unsigned char magic[] = {'R', 'L', 'F', '1', 1};
void validate_length(Type type, size_t length) {
    bool valid = false;
    switch (type) {
    case Type::begin: valid = length >= 41 && length <= 168; break;
    case Type::state: valid = length >= 32 && length <= 32 + 12 * (max_file / min_chunk)
                              && (length - 32) % 12 == 0; break;
    case Type::data: valid = length >= 41 && length <= 40 + max_chunk; break;
    case Type::ack: valid = length == 12; break;
    case Type::finish: valid = length == 0; break;
    case Type::done: valid = length == 32; break;
    case Type::error: valid = length >= 1 && length <= 512; break;
    }
    if (!valid) throw Error("invalid type or frame length");
}
} // namespace

void append(Bytes& bytes, uint64_t value, unsigned count) {
    if (count > 8) throw Error("invalid integer width");
    while (count) bytes.push_back(static_cast<unsigned char>(value >> (8 * --count)));
}
void append(Bytes& bytes, const Digest& hash) { bytes.insert(bytes.end(), hash.begin(), hash.end()); }
uint64_t number(const Bytes& data, size_t start, unsigned count) {
    if (count > 8 || start > data.size() || count > data.size() - start)
        throw Error("truncated integer field");
    uint64_t value = 0;
    for (unsigned i = 0; i < count; ++i) value = (value << 8) | data[start + i];
    return value;
}
Digest decode_hash(const Bytes& data, size_t start) {
    Digest hash{};
    if (start > data.size() || hash.size() > data.size() - start)
        throw Error("truncated digest field");
    std::copy_n(data.begin() + start, hash.size(), hash.begin());
    return hash;
}
Bytes header(Type type, size_t length) {
    validate_length(type, length);
    Bytes bytes(std::begin(magic), std::end(magic));
    bytes.push_back(static_cast<uint8_t>(type));
    append(bytes, 0, 2);
    append(bytes, length, 4);
    return bytes;
}
Type parse_header(const Bytes& bytes, uint32_t& length) {
    if (bytes.size() != 12 || !std::equal(std::begin(magic), std::end(magic), bytes.begin()) ||
        bytes[6] || bytes[7]) throw Error("invalid frame header");
    const auto type = static_cast<Type>(bytes[5]);
    length = static_cast<uint32_t>(number(bytes, 8, 4));
    validate_length(type, length);
    return type;
}
Bytes encode_meta(const Meta& meta) {
    validate(meta);
    Bytes bytes;
    append(bytes, meta.size, 8);
    append(bytes, meta.hash);
    bytes.insert(bytes.end(), meta.name.begin(), meta.name.end());
    return bytes;
}
Meta decode_meta(const Bytes& body) {
    validate_length(Type::begin, body.size());
    Meta meta{std::string(body.begin() + 40, body.end()), number(body, 0, 8), decode_hash(body, 8)};
    validate(meta);
    return meta;
}
Bytes encode_range(Range range) {
    Bytes bytes;
    append(bytes, range.offset, 8);
    append(bytes, range.length, 4);
    return bytes;
}
Bytes encode_state(const Meta& meta, const std::vector<Range>& ranges) {
    Bytes bytes;
    bytes.reserve(32 + 12 * ranges.size());
    append(bytes, digest(encode_meta(meta)));
    for (const auto& range : ranges) {
        append(bytes, range.offset, 8);
        append(bytes, range.length, 4);
    }
    return bytes;
}
std::vector<Range> decode_state(const Meta& meta, const Bytes& body) {
    validate_length(Type::state, body.size());
    if (decode_hash(body, 0) != digest(encode_meta(meta))) throw Error("unexpected transfer ID");
    std::vector<Range> saved;
    saved.reserve((body.size() - 32) / 12);
    for (size_t i = 32; i < body.size(); i += 12)
        saved.push_back({number(body, i, 8), static_cast<uint32_t>(number(body, i + 8, 4))});
    return saved;
}
std::vector<Gap> holes(const Meta& meta, const std::vector<Range>& saved) {
    std::vector<Gap> gaps;
    uint64_t end = 0;
    for (const auto& range : saved) {
        check_chunk(meta, range.offset, range.length);
        if (range.offset < end) throw Error("unsorted or overlapping checkpoints");
        if (range.offset > end) gaps.push_back({end, range.offset - end});
        end = range.offset + range.length;
    }
    if (end < meta.size) gaps.push_back({end, meta.size - end});
    return gaps;
}
void ChunkSizer::observe(double milliseconds) {
    if (!adaptive_) return;
    if (milliseconds > 80) {
        // Round down to an aligned step when the initial size isn't a power of two.
        bytes_ = std::max(min_chunk, (bytes_ / min_chunk / 2) * min_chunk);
        fast_ = 0;
    } else if (milliseconds < 20) {
        if (++fast_ == 2) {
            bytes_ = std::min(max_chunk, 2 * bytes_);
            fast_ = 0;
        }
    } else {
        fast_ = 0;
    }
}
} // namespace relay
