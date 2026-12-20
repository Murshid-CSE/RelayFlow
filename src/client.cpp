#include "relay/transport.hpp"

#include <fcntl.h>
#include <sys/stat.h>
#include <algorithm>
#include <chrono>
#include <csignal>
#include <iostream>
#include <string_view>
#include <thread>

using namespace relay;

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono;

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
    uint64_t sent = 0;
    uint64_t acknowledged = 0;
    const auto started = Clock::now();
    const auto identity = ",\"id\":" + quote(id) + amount("size", meta.size);
    for (int attempt = 0;; ++attempt) {
        try {
            const auto socket = connect_local(options.port, options.timeout_ms);
            Channel channel(context.get(), socket.get(), false, options.timeout_ms);
            channel.send(Type::begin, begin);
            const auto state = expect(channel, Type::state);
            const auto gaps = holes(meta, decode_state(meta, state.body));
            uint64_t verified = meta.size;
            for (const auto& gap : gaps) verified -= gap.length;
            log("resume", identity + amount("verified", verified) + amount("attempt", attempt) +
                          amount("sent", sent));
            for (const auto& gap : gaps) {
                for (uint64_t offset = gap.offset; offset < gap.offset + gap.length;) {
                    const auto size = std::min<uint64_t>(sizer.current(), gap.offset + gap.length - offset);
                    const auto bytes = read_at(file.get(), offset, size);
                    Bytes body;
                    body.reserve(40 + size);
                    append(body, offset, 8);
                    append(body, digest(bytes));
                    body.insert(body.end(), bytes.begin(), bytes.end());
                    const auto tick = Clock::now();
                    // Counts payload submitted to the transport, including interrupted attempts.
                    sent += size;
                    channel.send(Type::data, body);
                    const auto ack = expect(channel, Type::ack);
                    if (number(ack.body, 0, 8) != offset || number(ack.body, 8, 4) != size)
                        throw Error("ACK identifies a different range");
                    sizer.observe(duration<double, std::milli>(Clock::now() - tick).count());
                    offset += size;
                    verified += size;
                    acknowledged += size;
                    const double elapsed = duration<double>(Clock::now() - started).count();
                    const uint64_t speed = static_cast<uint64_t>(acknowledged / std::max(0.001, elapsed));
                    log("progress", identity + amount("verified", verified) + amount("attempt", attempt) +
                        amount("sent", sent) + amount("chunk", size) + amount("remaining", meta.size - verified) +
                        amount("speed_Bps", speed));
                    std::this_thread::sleep_for(milliseconds(options.pause_ms));
                }
            }
            channel.send(Type::finish);
            if (decode_hash(expect(channel, Type::done).body, 0) != meta.hash)
                throw Error("DONE has an unexpected hash");
            channel.goodbye();
            std::cout << "{\"event\":\"complete\"" << identity << amount("sent", sent)
                      << amount("retries", attempt) << ",\"sha256\":" << quote(hex(meta.hash)) << "}\n";
            return;
        } catch (const Transient& error) {
            if (attempt >= options.retries) throw;
            sizer.observe(100.0);
            const int wait = std::min(2000, 100 * (1 << std::min(attempt, 5)));
            log("retry", identity + amount("wait_ms", wait) + ",\"message\":" + quote(error.what()));
            std::this_thread::sleep_for(milliseconds(wait));
        }
    }
}
} // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--help") {
        std::cout << "relay-client --root INPUT_DIR --certs CERT_DIR --file BASENAME [--port 9443]\n"
                  << "  [--chunk 65536] [--adaptive] [--retries 4] [--timeout-ms 15000] [--pause-ms 0]\n";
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
