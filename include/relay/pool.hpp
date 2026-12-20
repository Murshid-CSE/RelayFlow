#pragma once
#include "relay/common.hpp"

#include <condition_variable>
#include <deque>
#include <functional>
#include <mutex>
#include <thread>

namespace relay {
class Pool {
public:
    using Handler = std::function<void(int)>;
    Pool(size_t workers, size_t capacity, Handler handler);
    ~Pool();
    bool submit(Fd socket);
    void stop() noexcept;
private:
    void work();
    const size_t capacity_;
    Handler handler_;
    std::mutex mutex_;
    std::condition_variable ready_, space_;
    std::deque<Fd> waiting_;
    std::vector<int> active_;
    std::vector<std::thread> threads_;
    bool stopped_ = false;
};
} // namespace relay
