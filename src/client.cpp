#include "relay/transport.hpp"

#include <fcntl.h>
#include <sys/stat.h>
#include <algorithm>
#include <chrono>
#include <csignal>
#include <deque>
#include <iostream>
#include <string_view>
#include <thread>

using namespace relay;

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono;
constexpr uint64_t max_in_flight_bytes = 4ULL * 1024 * 1024;
static_assert(max_chunk <= max_in_flight_bytes);

Frame expect(Channel& channel, Type type) {
    auto frame = channel.receive({type, Type::error});
    if (frame.type == Type::error) {
        const std::string reason(frame.body.begin(), frame.body.end());
        if (reason == "busy") throw Transient("server has an active session for this transfer");
        throw Error("server: " + reason);
    }
    return frame;
}
std::string amount(const char* key, uint64_t value) {
    return ",\"" + std::string(key) + "\":" + std::to_string(value);
}
struct Progress {
    uint64_t size;
    std::string identity;
    Clock::time_point started = Clock::now();
    uint64_t sent = 0;
    uint64_t acknowledged = 0;
    size_t peak_chunks = 0;
    uint64_t peak_bytes = 0;

    std::string fields(uint64_t verified, int attempt) const {
        return identity + amount("verified", verified) + amount("attempt", attempt) + amount("sent", sent);
    }
};

struct Outstanding {
    Range range;
    Clock::time_point started;
};

void send_missing(Channel& channel, int file, const std::vector<Gap>& gaps, const Options& options,
                  ChunkSizer& sizer, Progress& progress, int attempt) {
    uint64_t verified = progress.size;
    for (const auto& gap : gaps) verified -= gap.length;
    log("resume", progress.fields(verified, attempt));

    // A reconnect creates a new window from the server's durable STATE.
    // The queue stores range metadata. Payload buffers can be freed after each write.
    std::deque<Outstanding> pending;
    uint64_t pending_bytes = 0;
    size_t gap_index = 0;
    uint64_t gap_bytes_sent = 0;
    const auto flight_fields = [&] {
        return amount("in_flight_chunks", pending.size()) + amount("in_flight_bytes", pending_bytes);
    };
    while (gap_index < gaps.size() || !pending.empty()) {
        while (gap_index < gaps.size() && pending.size() < static_cast<size_t>(options.window)) {
            const auto& gap = gaps[gap_index];
            const auto length = static_cast<uint32_t>(
                std::min<uint64_t>(sizer.current(), gap.length - gap_bytes_sent));
            if (length > max_in_flight_bytes - pending_bytes) break;
            const Range range{gap.offset + gap_bytes_sent, length};
            const auto bytes = read_at(file, range.offset, range.length);
            Bytes body;
            body.reserve(40 + range.length);
            append(body, range.offset, 8);
            append(body, digest(bytes));
            body.insert(body.end(), bytes.begin(), bytes.end());
            const auto started = Clock::now();
            // The sent counter counts payload offered to TLS, including interrupted writes.
            progress.sent += range.length;
            channel.send(Type::data, body);
            pending.push_back({range, started});
            pending_bytes += range.length;
            progress.peak_chunks = std::max(progress.peak_chunks, pending.size());
            progress.peak_bytes = std::max(progress.peak_bytes, pending_bytes);
            log("queued", progress.fields(verified, attempt) + amount("offset", range.offset) +
                          amount("chunk", range.length) + flight_fields());

            gap_bytes_sent += range.length;
            if (gap_bytes_sent == gap.length) {
                ++gap_index;
                gap_bytes_sent = 0;
            }
        }

        // The server processes DATA in arrival order and ACKs it after the durable write.
        const auto [range, started] = pending.front();
        const auto ack = expect(channel, Type::ack);
        if (number(ack.body, 0, 8) != range.offset || number(ack.body, 8, 4) != range.length)
            throw Error("ACK identifies a different range");
        sizer.observe(duration<double, std::milli>(Clock::now() - started).count());
        pending.pop_front();
        pending_bytes -= range.length;
        verified += range.length;
        progress.acknowledged += range.length;
        const double elapsed = duration<double>(Clock::now() - progress.started).count();
        const uint64_t speed = static_cast<uint64_t>(progress.acknowledged / std::max(0.001, elapsed));
        log("progress", progress.fields(verified, attempt) + amount("chunk", range.length) +
                        amount("remaining", progress.size - verified) + amount("speed_Bps", speed) +
                        flight_fields());
        if (options.pause_ms) std::this_thread::sleep_for(milliseconds(options.pause_ms));
    }
}

void upload(const Options& options) {
    Meta meta{options.file, 0, {}};
    validate(meta);
    const Fd root(open(options.root.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC));
    if (root.get() < 0) throw Error("could not open source directory");
    const Fd file(openat(root.get(), meta.name.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK));
    struct stat info{};
    if (file.get() < 0 || fstat(file.get(), &info) < 0 || !S_ISREG(info.st_mode))
        throw Error("source must be a regular file inside --root");
    meta.size = static_cast<uint64_t>(info.st_size);
    validate(meta);
    meta.hash = hash_file(file.get(), meta.size);
    const auto begin = encode_meta(meta);
    const auto id = transfer_id(meta);
    const auto context = tls_context(options, false);
    ChunkSizer sizer(options.chunk, options.adaptive);
    Progress progress{meta.size, ",\"id\":" + quote(id) + amount("size", meta.size) +
                                  amount("window", options.window)};
    for (int attempt = 0;; ++attempt) {
        try {
            const auto socket = connect_local(options.port, options.timeout_ms);
            Channel channel(context.get(), socket.get(), false, options.timeout_ms);
            channel.send(Type::begin, begin);
            const auto state = expect(channel, Type::state);
            const auto gaps = holes(meta, decode_state(meta, state.body));
            send_missing(channel, file.get(), gaps, options, sizer, progress, attempt);
            channel.send(Type::finish);
            if (decode_hash(expect(channel, Type::done).body, 0) != meta.hash)
                throw Error("DONE has an unexpected hash");
            channel.goodbye();
            std::cout << "{\"event\":\"complete\"" << progress.identity << amount("sent", progress.sent)
                      << amount("retries", attempt) << amount("peak_in_flight_chunks", progress.peak_chunks)
                      << amount("peak_in_flight_bytes", progress.peak_bytes)
                      << ",\"sha256\":" << quote(hex(meta.hash)) << "}\n";
            return;
        } catch (const Transient& error) {
            if (attempt >= options.retries) throw;
            sizer.observe(100.0);
            const int wait = std::min(2000, 100 * (1 << std::min(attempt, 5)));
            log("retry", progress.identity + amount("wait_ms", wait) + ",\"message\":" + quote(error.what()));
            std::this_thread::sleep_for(milliseconds(wait));
        }
    }
}
} // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--help") {
        std::cout << "relay-client --root INPUT_DIR --certs CERT_DIR --file BASENAME [--port 9443]\n"
                  << "  [--window 1] [--chunk 65536] [--adaptive] [--retries 4] [--timeout-ms 15000] [--pause-ms 0]\n"
                  << "  Window range: 1 to 8 chunks, up to 4 MiB unacknowledged payload.\n";
        return 0;
    }
    std::signal(SIGPIPE, SIG_IGN);
    try {
        upload(parse(argc, argv, false));
        return 0;
    } catch (const std::exception& error) {
        log("failure", ",\"message\":" + quote(error.what()));
        return 1;
    }
}
