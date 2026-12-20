#include "relay/common.hpp"
#include "relay/protocol.hpp"

#include <openssl/evp.h>
#include <unistd.h>
#include <algorithm>
#include <cerrno>
#include <charconv>
#include <iomanip>
#include <iostream>
#include <memory>
#include <mutex>
#include <set>
#include <sstream>
#include <string_view>
#include <utility>

namespace relay {
Fd::~Fd() { if (value_ >= 0) close(value_); }
Fd::Fd(Fd&& other) noexcept : value_(std::exchange(other.value_, -1)) {}
Fd& Fd::operator=(Fd&& other) noexcept {
    if (this != &other) {
        if (value_ >= 0) close(value_);
        value_ = std::exchange(other.value_, -1);
    }
    return *this;
}

namespace {
class Sha256 {
public:
    Sha256() {
        if (!ctx_ || EVP_DigestInit_ex(ctx_.get(), EVP_sha256(), nullptr) != 1)
            throw Error("could not initialize SHA-256");
    }
    void update(const Bytes& bytes) {
        if (EVP_DigestUpdate(ctx_.get(), bytes.data(), bytes.size()) != 1)
            throw Error("could not update SHA-256");
    }
    Digest finish() {
        Digest result{};
        unsigned size = 0;
        if (EVP_DigestFinal_ex(ctx_.get(), result.data(), &size) != 1 || size != result.size())
            throw Error("could not finish SHA-256");
        return result;
    }
private:
    std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> ctx_{EVP_MD_CTX_new(), EVP_MD_CTX_free};
};

bool alnum(char ch) {
    return (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9');
}

int integer(std::string_view value, int minimum, int maximum) {
    int result = 0;
    const auto parsed = std::from_chars(value.data(), value.data() + value.size(), result);
    if (parsed.ec != std::errc{} || parsed.ptr != value.data() + value.size() ||
        result < minimum || result > maximum)
        throw Error("numeric option outside allowed range");
    return result;
}
} // namespace

Digest digest(const Bytes& data) {
    Sha256 sha;
    sha.update(data);
    return sha.finish();
}
Digest hash_file(int fd, uint64_t size) {
    Sha256 sha;
    for (uint64_t offset = 0; offset < size;) {
        const auto data = read_at(fd, offset, std::min<uint64_t>(max_chunk, size - offset));
        sha.update(data);
        offset += data.size();
    }
    return sha.finish();
}
std::string hex(const Digest& hash) {
    std::ostringstream result;
    for (auto byte : hash) result << std::hex << std::setfill('0') << std::setw(2) << unsigned(byte);
    return result.str();
}
std::string transfer_id(const Meta& meta) { return hex(digest(encode_meta(meta))); }
void validate(const Meta& meta) {
    if (meta.name.empty() || meta.name.size() > 128 || !alnum(meta.name.front()))
        throw Error("invalid basename");
    for (const auto ch : meta.name)
        if (!alnum(ch) && ch != '.' && ch != '_' && ch != '-') throw Error("invalid basename");
    if (meta.size > max_file) throw Error("file exceeds 8 GiB");
}
void check_chunk(const Meta& meta, uint64_t offset, size_t length) {
    if (!length || length > max_chunk || offset > meta.size || length > meta.size - offset ||
        offset % min_chunk || (length % min_chunk && offset + length != meta.size))
        throw Error("invalid chunk range");
}
Bytes read_at(int fd, uint64_t offset, size_t length) {
    Bytes bytes(length);
    for (size_t done = 0; done < length;) {
        const auto n = pread(fd, bytes.data() + done, length - done, static_cast<off_t>(offset + done));
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) throw Error("file read failed or file is shorter than expected");
        done += static_cast<size_t>(n);
    }
    return bytes;
}
std::string quote(const std::string& value) {
    std::ostringstream out;
    out << '"';
    for (unsigned char ch : value) {
        if (ch == '\\' || ch == '"') out << '\\' << static_cast<char>(ch);
        else if (ch < 32 || ch >= 127) out << "\\u00" << std::hex << std::setfill('0')
                                         << std::setw(2) << unsigned(ch);
        else out << static_cast<char>(ch);
    }
    out << '"';
    return out.str();
}
void log(const std::string& event, const std::string& fields) {
    static std::mutex mutex;
    const std::lock_guard<std::mutex> hold(mutex);
    std::cerr << "{\"event\":" << quote(event) << fields << "}\n" << std::flush;
}
Options parse(int argc, char** argv, bool server) {
    Options options;
    std::set<std::string> seen;
    for (int i = 1; i < argc; ++i) {
        const std::string flag = argv[i];
        if (!seen.insert(flag).second) throw Error("repeated option: " + flag);
        if (!server && flag == "--adaptive") {
            options.adaptive = true;
            continue;
        }
        if (i + 1 == argc) throw Error("missing value: " + flag);
        const std::string value = argv[++i];
        if (flag == "--root") options.root = value;
        else if (flag == "--certs") options.certs = value;
        else if (flag == "--port") options.port = integer(value, 1, 65535);
        else if (flag == "--timeout-ms") options.timeout_ms = integer(value, 100, 120000);
        else if (server && flag == "--workers") options.workers = integer(value, 1, 64);
        else if (server && flag == "--queue") options.queue = integer(value, 1, 256);
        else if (server && flag == "--delay-ms") options.delay_ms = integer(value, 0, 5000);
        else if (server && flag == "--read-delay-ms") options.read_delay_ms = integer(value, 0, 100);
        else if (!server && flag == "--pause-ms") options.pause_ms = integer(value, 0, 5000);
        else if (!server && flag == "--retries") options.retries = integer(value, 0, 12);
        else if (!server && flag == "--window") options.window = integer(value, 1, max_window);
        else if (!server && flag == "--chunk") options.chunk = integer(value, min_chunk, max_chunk);
        else if (!server && flag == "--file") options.file = value;
        else throw Error("unknown option: " + flag);
    }
    if (options.root.empty() || options.certs.empty() || (!server && options.file.empty()))
        throw Error("specify --root, --certs and (client only) --file. See --help");
    if (options.chunk % min_chunk) throw Error("--chunk must be a multiple of 16384");
    return options;
}
} // namespace relay
