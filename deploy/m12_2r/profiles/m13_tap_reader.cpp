// One ordered inbox for the isolated Learned SIL profile. Keep the receive
// clock independent of Python callbacks. The consumer still gates each slot.
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <poll.h>
#include <sys/socket.h>
#include <time.h>

extern "C" int m13_receive_tap(int tap, int writer) noexcept {
    pollfd inputs[] = {{tap, POLLIN, 0}, {writer, POLLIN, 0}};
    for (;;) {
        if (::poll(inputs, 2, -1) < 0) {
            if (errno == EINTR) continue;
            return errno;
        }
        // The consumer signals shutdown with shutdown(SHUT_WR).
        if (inputs[1].revents & POLLIN) return 0;
        if (inputs[1].revents || !(inputs[0].revents & POLLIN)) return EIO;
        constexpr auto prefix = sizeof(std::uint64_t);
        unsigned char message[prefix + 128];
        const auto size = ::recv(tap, message + prefix, 128, MSG_TRUNC | MSG_DONTWAIT);
        if (size < 0) {
            if (errno == EINTR || errno == EAGAIN) continue;
            return errno;
        }
        if (size < 8 || size > 128) return EMSGSIZE;
        timespec ts{};
        if (::clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return errno;
        const std::uint64_t received = ts.tv_sec * 1'000'000'000ULL + ts.tv_nsec;
        std::memcpy(message, &received, prefix);
        const auto count = size + static_cast<ssize_t>(prefix);
        const auto sent = ::send(writer, message, count, MSG_DONTWAIT | MSG_NOSIGNAL);
        if (sent != count) return sent < 0 ? errno : EIO;
    }
}
