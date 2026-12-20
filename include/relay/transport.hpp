#pragma once
#include "relay/protocol.hpp"

#include <openssl/ssl.h>
#include <chrono>
#include <initializer_list>
#include <memory>

namespace relay {
using TlsContext = std::unique_ptr<SSL_CTX, decltype(&SSL_CTX_free)>;
TlsContext tls_context(const Options& options, bool server);
Fd connect_local(int port, int timeout_ms);
Fd listen_local(int port, int backlog);

class Channel {
public:
    Channel(SSL_CTX* context, int fd, bool server, int timeout_ms);
    void send(Type type, const Bytes& body = {});
    Frame receive(std::initializer_list<Type> allowed, int read_delay_ms = 0);
    void goodbye() noexcept;
private:
    using Deadline = std::chrono::steady_clock::time_point;
    void wait_for_tls(int result, Deadline deadline);
    void read_exact(Bytes& bytes, Deadline deadline, int read_delay_ms = 0);
    void write_all(const Bytes& bytes, Deadline deadline);
    Deadline deadline() const;
    int fd_;
    int timeout_ms_;
    std::unique_ptr<SSL, decltype(&SSL_free)> ssl_;
};
} // namespace relay
