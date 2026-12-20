#include "relay/pool.hpp"

#include <sys/socket.h>
#include <algorithm>
#include <chrono>

namespace relay {
Pool::Pool(size_t workers, size_t capacity, Handler handler) :
    capacity_(capacity), handler_(std::move(handler)) {
    active_.reserve(workers);
    threads_.reserve(workers);
    try {
        for (size_t i = 0; i < workers; ++i) threads_.emplace_back([this] { work(); });
    } catch (...) {
        stop();
        throw;
    }
}
Pool::~Pool() { stop(); }
bool Pool::submit(Fd socket) {
    std::unique_lock<std::mutex> lock(mutex_);
    if (!space_.wait_for(lock, std::chrono::milliseconds(100),
                         [this] { return stopped_ || waiting_.size() < capacity_; }) || stopped_)
        return false;
    waiting_.push_back(std::move(socket));
    ready_.notify_one();
    return true;
}
void Pool::stop() noexcept {
    {
        const std::lock_guard<std::mutex> lock(mutex_);
        stopped_ = true;
        waiting_.clear();
        for (int fd : active_) (void)shutdown(fd, SHUT_RDWR);
    }
    ready_.notify_all();
    space_.notify_all();
    for (auto& thread : threads_) if (thread.joinable()) thread.join();
}
void Pool::work() {
    for (;;) {
        Fd socket;
        {
            std::unique_lock<std::mutex> lock(mutex_);
            ready_.wait(lock, [this] { return stopped_ || !waiting_.empty(); });
            if (stopped_) return;
            socket = std::move(waiting_.front());
            waiting_.pop_front();
            active_.push_back(socket.get());
        }
        space_.notify_one();
        try {
            handler_(socket.get());
        } catch (const std::exception& error) {
            log("session_end", ",\"message\":" + quote(error.what()));
        }
        {
            const std::lock_guard<std::mutex> lock(mutex_);
            active_.erase(std::find(active_.begin(), active_.end(), socket.get()));
        }
    }
}
} // namespace relay
