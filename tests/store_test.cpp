#include "relay/store.hpp"
#include <gtest/gtest.h>
#include <filesystem>
#include <fstream>
#include <unistd.h>

using namespace relay;
namespace fs = std::filesystem;
namespace {
class DiskTest : public testing::Test {
protected:
    void SetUp() override {
        char name[] = "/tmp/relay-store-XXXXXX";
        const auto result = mkdtemp(name);
        ASSERT_NE(result, nullptr);
        root = result;
    }
    void TearDown() override { if (!root.empty()) fs::remove_all(root); }
    fs::path root;
};
}
TEST_F(DiskTest, OutOfOrderDuplicateAndRestart) {
    Bytes first(min_chunk, 37), tail{0, 255};
    Bytes full = first;
    full.insert(full.end(), tail.begin(), tail.end());
    const Meta meta{"payload", full.size(), digest(full)};
    {
        Store store(root.string());
        EXPECT_TRUE(store.begin(meta).empty());
        EXPECT_TRUE(store.put(meta, min_chunk, tail, digest(tail)));
        EXPECT_FALSE(store.put(meta, min_chunk, tail, digest(tail)));
        EXPECT_THROW(store.put(meta, min_chunk, Bytes{1,2}, digest({1,2})), Error);
        EXPECT_THROW(store.finish(meta), Error);
    }
    Store store(root.string());
    const auto ranges = store.begin(meta);
    ASSERT_EQ(ranges.size(), 1u);
    EXPECT_EQ(ranges.front().offset, min_chunk);
    EXPECT_TRUE(store.put(meta, 0, first, digest(first)));
    store.finish(meta);
    store.finish(meta);
    std::ifstream input(root / meta.name, std::ios::binary);
    const Bytes actual{std::istreambuf_iterator<char>(input), {}};
    EXPECT_EQ(actual, full);
}
TEST_F(DiskTest, DropsDamagedCheckpoint) {
    const Bytes bytes(min_chunk, 9);
    const Meta meta{"data", bytes.size(), digest(bytes)};
    {
        Store store(root.string());
        store.begin(meta);
        store.put(meta, 0, bytes, digest(bytes));
    }
    {
        std::fstream stage(root / ".relayflow" / (transfer_id(meta) + ".part"),
                           std::ios::binary | std::ios::in | std::ios::out);
        stage.put('X');
        ASSERT_TRUE(stage.good());
    }
    Store store(root.string());
    EXPECT_TRUE(store.begin(meta).empty());
    store.put(meta, 0, bytes, digest(bytes));
    store.finish(meta);
}
TEST_F(DiskTest, ReservesNamesAndRejectsSymlinks) {
    Store store(root.string());
    EXPECT_THROW(Store(root.string()), Error);
    const Meta empty{"empty", 0, digest({})};
    fs::create_symlink(root / "missing", root / "link");
    EXPECT_THROW(store.begin({"link", 0, digest({})}), Error);
    store.begin(empty);
    EXPECT_THROW(store.begin({"empty", 1, digest({1})}), Error);
    store.finish(empty);
    EXPECT_EQ(fs::file_size(root / "empty"), 0u);
}
TEST_F(DiskTest, CompletesAfterPublicationBeforeDatabaseUpdate) {
    const Bytes bytes{1, 2, 3};
    const Meta meta{"replay", bytes.size(), digest(bytes)};
    {
        Store store(root.string());
        store.begin(meta);
        store.put(meta, 0, bytes, digest(bytes));
        fs::create_hard_link(root / ".relayflow" / (transfer_id(meta) + ".part"), root / meta.name);
    }
    Store store(root.string());
    EXPECT_EQ(store.begin(meta).size(), 1u);
    store.finish(meta);
    EXPECT_EQ(store.begin(meta).size(), 1u);
    EXPECT_FALSE(fs::exists(root / ".relayflow" / (transfer_id(meta) + ".part")));
}
