#include "relay/store.hpp"
#include "relay/protocol.hpp"

#include <sqlite3.h>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>
#include <cerrno>
#include <cstring>
#include <filesystem>
#include <mutex>

namespace relay {
namespace {
void require_system(int result, const char* operation) {
    if (result < 0) throw Error(std::string(operation) + ": " + std::strerror(errno));
}
void require_sql(int code, sqlite3* db) {
    if (code != SQLITE_OK) throw Error(std::string("checkpoint database: ") + sqlite3_errmsg(db));
}
void execute(sqlite3* db, const char* sql) {
    require_sql(sqlite3_exec(db, sql, nullptr, nullptr, nullptr), db);
}
class Statement {
public:
    Statement(sqlite3* db, const char* sql) : db_(db) {
        require_sql(sqlite3_prepare_v2(db, sql, -1, &statement_, nullptr), db);
    }
    ~Statement() { sqlite3_finalize(statement_); }
    Statement(const Statement&) = delete;
    Statement& operator=(const Statement&) = delete;
    void bind(int i, const std::string& value) {
        require_sql(sqlite3_bind_text(statement_, i, value.c_str(), -1, SQLITE_TRANSIENT), db_);
    }
    void bind(int i, uint64_t value) {
        require_sql(sqlite3_bind_int64(statement_, i, static_cast<sqlite3_int64>(value)), db_);
    }
    bool next() {
        const int code = sqlite3_step(statement_);
        if (code == SQLITE_DONE) return false;
        if (code == SQLITE_ROW) return true;
        require_sql(code, db_);
        return false;
    }
    uint64_t integer(int i) const { return sqlite3_column_int64(statement_, i); }
    std::string text(int i) const {
        const auto* value = sqlite3_column_text(statement_, i);
        if (!value) throw Error("checkpoint database returned a missing value");
        return reinterpret_cast<const char*>(value);
    }
private:
    sqlite3* db_;
    sqlite3_stmt* statement_ = nullptr;
};
class Transaction {
public:
    explicit Transaction(sqlite3* db) : db_(db) { execute(db_, "BEGIN IMMEDIATE"); }
    ~Transaction() { if (db_) sqlite3_exec(db_, "ROLLBACK", nullptr, nullptr, nullptr); }
    void commit() { execute(db_, "COMMIT"); db_ = nullptr; }
private:
    sqlite3* db_;
};
struct Checkpoint { Range range; std::string hash; };

struct stat file_status(int fd) {
    struct stat info{};
    require_system(fstat(fd, &info), "stat file");
    if (!S_ISREG(info.st_mode)) throw Error("expected regular file");
    return info;
}
struct stat directory_status(int fd) {
    struct stat info{};
    require_system(fstat(fd, &info), "stat directory");
    if (info.st_uid != geteuid() || (info.st_mode & 0022))
        throw Error("output and state directories must be owned by server user and writable only by owner");
    return info;
}
void write_at(int fd, uint64_t offset, const Bytes& data) {
    for (size_t done = 0; done < data.size();) {
        const auto n = pwrite(fd, data.data() + done, data.size() - done,
                              static_cast<off_t>(offset + done));
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) throw Error("staging file write failed");
        done += static_cast<size_t>(n);
    }
}
} // namespace

struct Store::Impl {
    Fd root, state, lock;
    std::unique_ptr<sqlite3, decltype(&sqlite3_close)> db{nullptr, sqlite3_close};
    std::mutex mutex;

    explicit Impl(const std::string& path) :
        root(open(path.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)) {
        require_system(root.get(), "open output directory");
        directory_status(root.get());
        if (mkdirat(root.get(), ".relayflow", 0700) < 0 && errno != EEXIST)
            require_system(-1, "create checkpoint directory");
        state = Fd(openat(root.get(), ".relayflow", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
        require_system(state.get(), "open checkpoint directory");
        if (directory_status(state.get()).st_mode & 0077) throw Error("checkpoint directory must be private");
        require_system(fsync(root.get()), "sync output directory");

        lock = Fd(openat(state.get(), "lock", O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600));
        require_system(lock.get(), "open server lock");
        file_status(lock.get());
        require_system(flock(lock.get(), LOCK_EX | LOCK_NB), "lock checkpoint directory");
        // SQLite resolves its own sidecar paths. Use the canonical, owner-controlled
        // directory and require its inode to match the opened directory.
        const auto state_path = std::filesystem::canonical(path) / ".relayflow";
        struct stat named{};
        require_system(lstat(state_path.c_str(), &named), "check named checkpoint directory");
        const auto opened = directory_status(state.get());
        if (named.st_dev != opened.st_dev || named.st_ino != opened.st_ino)
            throw Error("checkpoint directory changed during startup");
        const auto db_path = state_path / "state.sqlite3";
        sqlite3* raw = nullptr;
        const int result = sqlite3_open_v2(db_path.c_str(), &raw,
            SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_NOFOLLOW, nullptr);
        db.reset(raw);
        if (!raw) throw Error("could not allocate checkpoint database");
        require_sql(result, raw);
        {
            Statement mode(raw, "PRAGMA journal_mode=WAL");
            if (!mode.next() || mode.text(0) != "wal")
                throw Error("checkpoint database could not enable WAL mode");
        }
        execute(raw, R"SQL(
            PRAGMA foreign_keys=ON;
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS transfers(
                id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                size INTEGER NOT NULL CHECK(size >= 0),
                complete INTEGER NOT NULL DEFAULT 0 CHECK(complete IN (0,1))
            );
            CREATE TABLE IF NOT EXISTS chunks(
                id TEXT NOT NULL REFERENCES transfers(id),
                offset INTEGER NOT NULL CHECK(offset >= 0),
                length INTEGER NOT NULL CHECK(length > 0),
                digest TEXT NOT NULL,
                PRIMARY KEY(id, offset)
            );
        )SQL");
    }
    bool completed(const std::string& id) const {
        Statement statement(db.get(), "SELECT complete FROM transfers WHERE id=?");
        statement.bind(1, id);
        if (!statement.next()) throw Error("transfer has no BEGIN record");
        return statement.integer(0) != 0;
    }
    std::vector<Checkpoint> checkpoints(const std::string& id) const {
        Statement statement(db.get(), "SELECT offset,length,digest FROM chunks WHERE id=? ORDER BY offset");
        statement.bind(1, id);
        std::vector<Checkpoint> records;
        while (statement.next()) {
            if (statement.integer(1) > max_chunk) throw Error("invalid checkpoint in database");
            records.push_back({{statement.integer(0), static_cast<uint32_t>(statement.integer(1))},
                               statement.text(2)});
        }
        return records;
    }
    Fd stage(const std::string& id, bool create) const {
        const int flags = O_RDWR | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK;
        const auto name = id + ".part";
        Fd fd(openat(state.get(), name.c_str(), flags));
        if (fd.get() < 0 && errno == ENOENT && create) {
            fd = Fd(openat(state.get(), name.c_str(), flags | O_CREAT | O_EXCL, 0600));
            require_system(fd.get(), "create staging file");
            require_system(fsync(state.get()), "sync checkpoint directory");
        }
        require_system(fd.get(), "open staging file");
        file_status(fd.get());
        return fd;
    }
    void verify_final(const Meta& meta) const {
        Fd fd(openat(root.get(), meta.name.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK));
        require_system(fd.get(), "open completed file");
        if (static_cast<uint64_t>(file_status(fd.get()).st_size) != meta.size ||
            hash_file(fd.get(), meta.size) != meta.hash)
            throw Error("completed file has changed");
    }
    void require_unpublished(const Meta& meta, const char* message) const {
        struct stat output{};
        if (fstatat(root.get(), meta.name.c_str(), &output, AT_SYMLINK_NOFOLLOW) == 0)
            throw Error(message);
        if (errno != ENOENT) require_system(-1, "check destination before recovery");
    }
    void clean_stage(const std::string& id) const {
        if (unlinkat(state.get(), (id + ".part").c_str(), 0) < 0 && errno != ENOENT)
            require_system(-1, "remove staging name");
        require_system(fsync(state.get()), "sync staging name removal");
    }
};

Store::Store(const std::string& root) : impl_(std::make_unique<Impl>(root)) {}
Store::~Store() = default;

std::vector<Range> Store::begin(const Meta& meta) {
    const auto id = transfer_id(meta);
    const std::lock_guard<std::mutex> hold(impl_->mutex);
    auto* db = impl_->db.get();
    {
        Statement found(db, "SELECT id FROM transfers WHERE name=?");
        found.bind(1, meta.name);
        if (found.next()) {
            if (found.text(0) != id) throw Error("name reserved for different content");
        } else {
            struct stat info{};
            if (fstatat(impl_->root.get(), meta.name.c_str(), &info, AT_SYMLINK_NOFOLLOW) == 0)
                throw Error("destination already exists");
            if (errno != ENOENT) require_system(-1, "check destination");
            Statement totals(db, "SELECT count(*),coalesce(sum(size),0) FROM transfers");
            if (!totals.next() || totals.integer(0) >= 4096 ||
                totals.integer(1) + meta.size > 64ULL * 1024 * 1024 * 1024)
                throw Error("store capacity exceeded");
            Statement create(db, "INSERT INTO transfers(id,name,size) VALUES(?,?,?)");
            create.bind(1, id);
            create.bind(2, meta.name);
            create.bind(3, meta.size);
            create.next();
        }
    }
    const auto records = impl_->checkpoints(id);
    std::vector<Range> verified;
    if (impl_->completed(id)) {
        impl_->verify_final(meta);
        impl_->clean_stage(id);
        for (const auto& record : records) verified.push_back(record.range);
    } else {
        const auto fd = impl_->stage(id, true);
        const auto size = static_cast<uint64_t>(file_status(fd.get()).st_size);
        Transaction transaction(db);
        for (const auto& record : records) {
            const auto [offset, length] = record.range;
            check_chunk(meta, offset, length);
            if (offset + length <= size && hex(digest(read_at(fd.get(), offset, length))) == record.hash)
                verified.push_back(record.range);
            else {
                // If publication already started, recovery must preserve the visible file.
                impl_->require_unpublished(meta, "published file failed checkpoint verification");
                Statement remove(db, "DELETE FROM chunks WHERE id=? AND offset=?");
                remove.bind(1, id);
                remove.bind(2, offset);
                remove.next();
            }
        }
        transaction.commit();
    }
    (void)holes(meta, verified);
    return verified;
}

bool Store::put(const Meta& meta, uint64_t offset, const Bytes& data, const Digest& expected) {
    check_chunk(meta, offset, data.size());
    if (digest(data) != expected) throw Error("chunk hash mismatch");
    const auto id = transfer_id(meta);
    const std::lock_guard<std::mutex> hold(impl_->mutex);
    auto* db = impl_->db.get();
    const bool complete = impl_->completed(id);
    const auto end = offset + data.size();
    {
        // Only the latest range starting before end can overlap a well-formed ledger.
        Statement overlap(db, "SELECT offset,length,digest FROM chunks WHERE id=? AND offset<? "
                              "ORDER BY offset DESC LIMIT 1");
        overlap.bind(1, id);
        overlap.bind(2, end);
        if (overlap.next() && overlap.integer(0) + overlap.integer(1) > offset) {
            if (overlap.integer(0) == offset && overlap.integer(1) == data.size() &&
                overlap.text(2) == hex(expected)) return false;
            throw Error("chunk overlaps verified bytes");
        }
    }
    if (complete) throw Error("transfer already completed");
    const auto fd = impl_->stage(id, false);
    write_at(fd.get(), offset, data);
    require_system(fdatasync(fd.get()), "sync received chunk");
    Statement insert(db, "INSERT INTO chunks(id,offset,length,digest) VALUES(?,?,?,?)");
    insert.bind(1, id);
    insert.bind(2, offset);
    insert.bind(3, data.size());
    insert.bind(4, hex(expected));
    insert.next();
    return true;
}

void Store::finish(const Meta& meta) {
    const auto id = transfer_id(meta);
    const std::lock_guard<std::mutex> hold(impl_->mutex);
    if (impl_->completed(id)) {
        impl_->verify_final(meta);
        impl_->clean_stage(id);
        return;
    }
    std::vector<Range> ranges;
    for (const auto& record : impl_->checkpoints(id)) ranges.push_back(record.range);
    if (!holes(meta, ranges).empty()) throw Error("transfer still has missing bytes");

    const auto staging_name = id + ".part";
    const auto fd = impl_->stage(id, false);
    const auto info = file_status(fd.get());
    if (static_cast<uint64_t>(info.st_size) != meta.size || hash_file(fd.get(), meta.size) != meta.hash) {
        impl_->require_unpublished(meta, "whole-file hash mismatch for a visible output file");
        // Individual digests can all match while the assembled file is wrong.
        // If a crash interrupts the reset, BEGIN rechecks every surviving row.
        require_system(ftruncate(fd.get(), 0), "reset invalid staged file");
        require_system(fdatasync(fd.get()), "sync reset staged file");
        Statement reset(impl_->db.get(), "DELETE FROM chunks WHERE id=?");
        reset.bind(1, id);
        reset.next();
        throw Error("whole-file hash mismatch. Checkpoints cleared. Rerun with the original contents.");
    }
    require_system(fdatasync(fd.get()), "sync completed contents");
    if (linkat(impl_->state.get(), staging_name.c_str(), impl_->root.get(), meta.name.c_str(), 0) < 0) {
        if (errno != EEXIST) require_system(-1, "publish file");
        struct stat output{};
        require_system(fstatat(impl_->root.get(), meta.name.c_str(), &output, AT_SYMLINK_NOFOLLOW),
                       "check published name");
        if (output.st_dev != info.st_dev || output.st_ino != info.st_ino)
            throw Error("destination already exists");
    }
    require_system(fsync(impl_->root.get()), "sync published name");
    Statement finish(impl_->db.get(), "UPDATE transfers SET complete=1 WHERE id=?");
    finish.bind(1, id);
    finish.next();
    impl_->clean_stage(id);
}
} // namespace relay
