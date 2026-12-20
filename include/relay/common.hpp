#pragma once

#include <array>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <vector>

namespace relay {
using Bytes = std::vector<unsigned char>;
using Digest = std::array<unsigned char, 32>;
constexpr uint64_t max_file = 8ULL * 1024 * 1024 * 1024;
constexpr uint32_t min_chunk = 16384;
constexpr uint32_t max_chunk = 1048576;
constexpr int max_window = 8;

struct Meta {
    std::string name;
    uint64_t size;
    Digest hash;
};

struct Range {
    uint64_t offset;
    uint32_t length;
};

class Error : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

class Transient : public Error {
public:
    using Error::Error;
};

class Fd {
public:
    explicit Fd(int value = -1) noexcept : value_(value) {}
    ~Fd();
    Fd(const Fd&) = delete;
    Fd& operator=(const Fd&) = delete;
    Fd(Fd&& other) noexcept;
    Fd& operator=(Fd&& other) noexcept;
    int get() const noexcept { return value_; }
private:
    int value_;
};

Digest digest(const Bytes& data);
Digest hash_file(int fd, uint64_t size);
std::string hex(const Digest& hash);
std::string transfer_id(const Meta& meta);
void validate(const Meta& meta);
void check_chunk(const Meta& meta, uint64_t offset, size_t length);
Bytes read_at(int fd, uint64_t offset, size_t length);
std::string quote(const std::string& text);
void log(const std::string& event, const std::string& fields = "");

struct Options {
    std::string root, certs, file;
    int port = 9443;
    int timeout_ms = 15000;
    int workers = 4;
    int queue = 16;
    int delay_ms = 0;
    int read_delay_ms = 0;
    int pause_ms = 0;
    int retries = 4;
    int window = 1;
    uint32_t chunk = 65536;
    bool adaptive = false;
};
Options parse(int argc, char** argv, bool server);
} // namespace relay
