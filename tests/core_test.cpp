#include "relay/protocol.hpp"
#include <gtest/gtest.h>

using namespace relay;
TEST(Framing, HeaderBigEndian) {
    EXPECT_EQ(header(Type::finish, 0), (Bytes{'R','L','F','1',1,5,0,0,0,0,0,0}));
    uint32_t length = 0;
    EXPECT_EQ(parse_header(header(Type::data, 65576), length), Type::data);
    EXPECT_EQ(length, 65576u);
}
TEST(Framing, RejectsMalformedFrames) {
    uint32_t length = 0;
    auto bytes = header(Type::finish, 0);
    bytes[6] = 1;
    EXPECT_THROW(parse_header(bytes, length), Error);
    bytes[6] = 0;
    bytes[8] = 0xff;
    EXPECT_THROW(parse_header(bytes, length), Error);
    EXPECT_THROW(header(Type::state, 33), Error);
    EXPECT_THROW(number(Bytes{1}, 0, 2), Error);
}
TEST(Identity, DigestAndMetadata) {
    EXPECT_EQ(hex(digest(Bytes{'a','b','c'})),
              "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    const Meta meta{"input.bin", 16389, digest({1, 2, 3})};
    EXPECT_EQ(decode_meta(encode_meta(meta)).hash, meta.hash);
    EXPECT_NE(transfer_id(meta), transfer_id({"other.bin", meta.size, meta.hash}));
    EXPECT_THROW(validate({"../input.bin", 0, {}}), Error);
    EXPECT_THROW(validate({"input.bin", max_file + 1, {}}), Error);
}
TEST(Checkpoint, FindsLargeAndDisjointGaps) {
    const Meta meta{"big", max_file, {}};
    EXPECT_EQ(holes(meta, {}).front().length, max_file);
    const Meta small{"data", 32771, {}};
    const auto state = encode_state(small, {{16384,16384}});
    const auto gaps = holes(small, decode_state(small, state));
    ASSERT_EQ(gaps.size(), 2u);
    EXPECT_EQ(gaps[0].length, 16384u);
    EXPECT_EQ(gaps[1].offset, 32768u);
    EXPECT_EQ(gaps[1].length, 3u);
    EXPECT_THROW(holes(small, {{16384,16384},{16384,16384}}), Error);
    EXPECT_THROW(check_chunk(small, 0, 3), Error);
}
TEST(Adaptive, GrowsAndShrinks) {
    ChunkSizer adaptive(65536, true), fixed(65536, false);
    adaptive.observe(3);
    EXPECT_EQ(adaptive.current(), 65536u);
    adaptive.observe(4);
    EXPECT_EQ(adaptive.current(), 131072u);
    for (int i = 0; i < 20; ++i) adaptive.observe(100);
    EXPECT_EQ(adaptive.current(), min_chunk);
    fixed.observe(100);
    EXPECT_EQ(fixed.current(), 65536u);
}
