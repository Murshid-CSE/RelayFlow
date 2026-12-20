#include "relay/transport.hpp"

#include <openssl/err.h>
#include <openssl/x509v3.h>
#include <arpa/inet.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <algorithm>
#include <cerrno>
#include <thread>

namespace relay {
namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono;

void check_time(Clock::time_point deadline) {
    if (Clock::now() >= deadline) throw Transient("network deadline exceeded");
}
void wait_socket(int fd, short events, Clock::time_point deadline) {
    pollfd descriptor{fd, events, 0};
    for (;;) {
        // A negative poll timeout waits forever. Derive both the expiration
        // check and the timeout argument from the same clock reading.
        const auto remaining = deadline - Clock::now();
        if (remaining <= Clock::duration::zero()) throw Transient("network deadline exceeded");
        const auto duration = ceil<milliseconds>(remaining);
        const int result = poll(&descriptor, 1, static_cast<int>(duration.count()));
        if (result > 0) return; // Let connect or OpenSSL interpret errors and EOF.
        if (result == 0) throw Transient("network deadline exceeded");
        if (errno != EINTR) throw Transient("socket poll failed");
    }
}
sockaddr_in local_address(int port) {
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(static_cast<uint16_t>(port));
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    return address;
}
Fd tcp_socket() {
    Fd socket_fd(socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, IPPROTO_TCP));
    if (socket_fd.get() < 0) throw Error("could not create TCP socket");
    return socket_fd;
}
void check_tls(int result, const char* message) {
    if (result != 1) throw Error(message);
}
} // namespace

TlsContext tls_context(const Options& options, bool server) {
    TlsContext context(SSL_CTX_new(server ? TLS_server_method() : TLS_client_method()), SSL_CTX_free);
    if (!context) throw Error("could not allocate TLS context");
    check_tls(SSL_CTX_set_min_proto_version(context.get(), TLS1_3_VERSION), "TLS 1.3 unavailable");
    const auto role = options.certs + (server ? "/server" : "/client");
    check_tls(SSL_CTX_load_verify_locations(context.get(), (options.certs + "/ca.crt").c_str(), nullptr),
              "could not load trusted CA");
    check_tls(SSL_CTX_use_certificate_chain_file(context.get(), (role + ".crt").c_str()),
              "could not load local certificate");
    check_tls(SSL_CTX_use_PrivateKey_file(context.get(), (role + ".key").c_str(), SSL_FILETYPE_PEM),
              "could not load local private key");
    check_tls(SSL_CTX_check_private_key(context.get()), "certificate and private key do not match");
    SSL_CTX_set_verify(context.get(), SSL_VERIFY_PEER | SSL_VERIFY_FAIL_IF_NO_PEER_CERT, nullptr);
    SSL_CTX_set_mode(context.get(), SSL_MODE_ENABLE_PARTIAL_WRITE);
    SSL_CTX_set_session_cache_mode(context.get(), SSL_SESS_CACHE_OFF);
    SSL_CTX_set_num_tickets(context.get(), 0);
    return context;
}

Fd connect_local(int port, int timeout_ms) {
    const auto address = local_address(port);
    auto fd = tcp_socket();
    if (connect(fd.get(), reinterpret_cast<const sockaddr*>(&address), sizeof(address)) != 0) {
        if (errno != EINPROGRESS) throw Transient("could not connect to loopback server");
        wait_socket(fd.get(), POLLOUT, Clock::now() + milliseconds(timeout_ms));
        int error = 0;
        socklen_t length = sizeof(error);
        if (getsockopt(fd.get(), SOL_SOCKET, SO_ERROR, &error, &length) != 0 || error)
            throw Transient("could not connect to loopback server");
    }
    return fd;
}
Fd listen_local(int port, int backlog) {
    auto fd = tcp_socket();
    const auto address = local_address(port);
    const int enable = 1;
    if (setsockopt(fd.get(), SOL_SOCKET, SO_REUSEADDR, &enable, sizeof(enable)) != 0 ||
        bind(fd.get(), reinterpret_cast<const sockaddr*>(&address), sizeof(address)) != 0 ||
        listen(fd.get(), backlog) != 0) throw Error("could not listen on specified loopback port");
    return fd;
}

Channel::Channel(SSL_CTX* context, int fd, bool server, int timeout_ms) :
    fd_(fd), timeout_ms_(timeout_ms), ssl_(SSL_new(context), SSL_free) {
    if (!ssl_) throw Error("could not allocate TLS session");
    const int enable = 1;
    if (setsockopt(fd_, IPPROTO_TCP, TCP_NODELAY, &enable, sizeof(enable)) != 0)
        throw Transient("could not set TCP_NODELAY");
    check_tls(SSL_set_fd(ssl_.get(), fd_), "could not attach TLS socket");
    // Require the configured name in subjectAltName.
    SSL_set_hostflags(ssl_.get(), X509_CHECK_FLAG_NEVER_CHECK_SUBJECT | X509_CHECK_FLAG_NO_WILDCARDS);
    check_tls(SSL_set1_host(ssl_.get(), server ? "relay-client" : "localhost"),
              "could not set expected certificate identity");
    if (server) SSL_set_accept_state(ssl_.get());
    else SSL_set_connect_state(ssl_.get());
    const auto end = deadline();
    for (;;) {
        check_time(end);
        ERR_clear_error();
        const int result = SSL_do_handshake(ssl_.get());
        if (result == 1) break;
        wait_for_tls(result, end);
    }
}
Channel::Deadline Channel::deadline() const {
    return Clock::now() + milliseconds(timeout_ms_);
}
void Channel::wait_for_tls(int result, Deadline end) {
    const int code = SSL_get_error(ssl_.get(), result);
    if (code == SSL_ERROR_WANT_READ || code == SSL_ERROR_WANT_WRITE) {
        wait_socket(fd_, code == SSL_ERROR_WANT_READ ? POLLIN : POLLOUT, end);
        return;
    }
    if (code == SSL_ERROR_ZERO_RETURN || code == SSL_ERROR_SYSCALL ||
        ERR_GET_REASON(ERR_peek_last_error()) == SSL_R_UNEXPECTED_EOF_WHILE_READING)
        throw Transient("peer disconnected during transfer");
    throw Error("TLS handshake, authentication or record validation failed");
}
void Channel::read_exact(Bytes& bytes, Deadline end, int read_delay_ms) {
    size_t offset = 0;
    while (offset < bytes.size()) {
        if (read_delay_ms) std::this_thread::sleep_until(std::min(end, Clock::now() + milliseconds(read_delay_ms)));
        check_time(end);
        const size_t limit = read_delay_ms ? std::min<size_t>(16384, bytes.size() - offset) : bytes.size() - offset;
        size_t count = 0;
        ERR_clear_error();
        const int result = SSL_read_ex(ssl_.get(), bytes.data() + offset, limit, &count);
        if (result == 1) offset += count;
        else wait_for_tls(result, end);
    }
}
void Channel::write_all(const Bytes& bytes, Deadline end) {
    size_t offset = 0;
    while (offset < bytes.size()) {
        check_time(end);
        size_t count = 0;
        ERR_clear_error();
        const int result = SSL_write_ex(ssl_.get(), bytes.data() + offset, bytes.size() - offset, &count);
        if (result == 1) offset += count;
        else wait_for_tls(result, end);
    }
}
void Channel::send(Type type, const Bytes& body) {
    const auto end = deadline();
    write_all(header(type, body.size()), end);
    write_all(body, end);
}
Frame Channel::receive(std::initializer_list<Type> allowed, int read_delay_ms) {
    const auto end = deadline();
    Bytes bytes(12);
    read_exact(bytes, end);
    uint32_t length = 0;
    const auto type = parse_header(bytes, length);
    if (std::find(allowed.begin(), allowed.end(), type) == allowed.end())
        throw Error("unexpected frame type");
    Bytes body(length);
    read_exact(body, end, type == Type::data ? read_delay_ms : 0);
    return {type, std::move(body)};
}
void Channel::goodbye() noexcept { (void)SSL_shutdown(ssl_.get()); }
} // namespace relay
