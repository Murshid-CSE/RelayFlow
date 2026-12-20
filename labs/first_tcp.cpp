// First milestone: one loopback TCP connection, one byte and an echo.
// This standalone exercise never accepts file names or reads any user data.
#include <arpa/inet.h>
#include <unistd.h>
#include <cstdio>
#include <cstdlib>
#include <thread>

void require(bool ok) {
    if (!ok) {
        std::perror("first_tcp");
        std::exit(1);
    }
}

int main() {
    int listener = socket(AF_INET, SOCK_STREAM, 0);
    require(listener >= 0);
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    auto* endpoint = reinterpret_cast<sockaddr*>(&address);
    socklen_t length = sizeof(address);
    require(bind(listener, endpoint, length) == 0);
    require(getsockname(listener, endpoint, &length) == 0);
    require(listen(listener, 1) == 0);
    std::thread server([&] {
        int peer = accept(listener, nullptr, nullptr);
        require(peer >= 0);
        unsigned char byte = 0;
        require(recv(peer, &byte, 1, 0) == 1);
        require(send(peer, &byte, 1, MSG_NOSIGNAL) == 1);
        close(peer);
    });
    int client = socket(AF_INET, SOCK_STREAM, 0);
    require(client >= 0 && connect(client, endpoint, length) == 0);
    unsigned char outgoing = 0xa5, reply = 0;
    require(send(client, &outgoing, 1, MSG_NOSIGNAL) == 1);
    require(recv(client, &reply, 1, 0) == 1 && reply == outgoing);
    close(client);
    server.join();
    close(listener);
    std::puts("loopback TCP echo passed");
}
