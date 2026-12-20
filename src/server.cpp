#include "relay/pool.hpp"
#include "relay/store.hpp"
#include "relay/transport.hpp"

#include <poll.h>
#include <sys/socket.h>
#include <algorithm>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <iostream>
#include <set>
#include <string_view>
#include <thread>

using namespace relay;

namespace {
static_assert(std::atomic<bool>::is_always_lock_free);
std::atomic<bool> stopping{false};
void request_stop(int) { stopping.store(true, std::memory_order_relaxed); }

class Sessions {
public:
    class Lease {
    public:
        Lease(Sessions& owner, std::string id) : owner_(owner), id_(std::move(id)) {
            const std::lock_guard<std::mutex> hold(owner_.mutex_);
            if (!owner_.active_.insert(id_).second) throw Error("busy");
        }
        ~Lease() {
            const std::lock_guard<std::mutex> hold(owner_.mutex_);
            owner_.active_.erase(id_);
        }
        Lease(const Lease&) = delete;
        Lease& operator=(const Lease&) = delete;
    private:
        Sessions& owner_;
        std::string id_;
    };
private:
    std::mutex mutex_;
    std::set<std::string> active_;
};

void session(int fd, SSL_CTX* context, const Options& options, Store& store, Sessions& sessions) {
    Channel channel(context, fd, true, options.timeout_ms);
    try {
        const auto meta = decode_meta(channel.receive({Type::begin}).body);
        const auto id = transfer_id(meta);
        Sessions::Lease lease(sessions, id);
        const auto ranges = store.begin(meta);
        channel.send(Type::state, encode_state(meta, ranges));
        for (;;) {
            const auto frame = channel.receive({Type::data, Type::finish}, options.read_delay_ms);
            if (frame.type == Type::finish) break;
            const auto offset = number(frame.body, 0, 8);
            const Bytes data(frame.body.begin() + 40, frame.body.end());
            store.put(meta, offset, data, decode_hash(frame.body, 8));
            if (options.delay_ms) {
                const auto end = std::chrono::steady_clock::now() + std::chrono::milliseconds(options.delay_ms);
                while (!stopping && std::chrono::steady_clock::now() < end)
                    std::this_thread::sleep_until(std::min(end, std::chrono::steady_clock::now() +
                                                                std::chrono::milliseconds(25)));
            }
            channel.send(Type::ack, encode_range({offset, static_cast<uint32_t>(data.size())}));
        }
        store.finish(meta);
        channel.send(Type::done, Bytes(meta.hash.begin(), meta.hash.end()));
        log("published", ",\"id\":" + quote(id) + ",\"name\":" + quote(meta.name));
        channel.goodbye();
    } catch (const Transient&) {
        throw;
    } catch (const Error& error) {
        const std::string message = std::string(error.what()).substr(0, 512);
        channel.send(Type::error, Bytes(message.begin(), message.end()));
        channel.goodbye();
        throw;
    }
}

void serve(const Options& options) {
    const auto context = tls_context(options, true);
    Store store(options.root);
    auto listener = listen_local(options.port, options.queue);
    Sessions sessions;
    Pool pool(options.workers, options.queue, [&](int fd) {
        session(fd, context.get(), options, store, sessions);
    });
    log("ready", ",\"port\":" + std::to_string(options.port));
    while (!stopping) {
        pollfd descriptor{listener.get(), POLLIN, 0};
        const int ready = poll(&descriptor, 1, 100);
        if (ready < 0 && errno != EINTR) throw Error("listener poll failed");
        if (ready <= 0 || stopping) continue;
        if (descriptor.revents & (POLLERR | POLLHUP | POLLNVAL)) throw Error("listener failed");
        Fd socket(accept4(listener.get(), nullptr, nullptr, SOCK_CLOEXEC | SOCK_NONBLOCK));
        if (socket.get() < 0) {
            if (errno == EAGAIN || errno == EINTR || errno == ECONNABORTED) continue;
            throw Error("could not accept client");
        }
        if (!pool.submit(std::move(socket))) log("queue_full");
    }
    listener = Fd();
    pool.stop();
    log("stopped");
}
} // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--help") {
        std::cout << "relay-server --root OUTPUT_DIR --certs CERT_DIR [--port 9443]\n"
                  << "  [--workers 4] [--queue 16] [--timeout-ms 15000]\n"
                  << "  Local lab controls: [--delay-ms 0] [--read-delay-ms 0]\n";
        return 0;
    }
    std::signal(SIGPIPE, SIG_IGN);
    std::signal(SIGINT, request_stop);
    std::signal(SIGTERM, request_stop);
    try {
        serve(parse(argc, argv, true));
        return 0;
    } catch (const std::exception& error) {
        log("failure", ",\"message\":" + quote(error.what()));
        return 1;
    }
}
