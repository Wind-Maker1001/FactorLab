#include <cfloat>
#include <cmath>

static_assert(LDBL_MAX_EXP >= 2048, "rolling covariance requires extended-range accumulators");
#include <cstdint>
#include <vector>

// Prefix snapshots avoid subtracting an expired observation's central moment.
struct Moment {
    std::int64_t n = 0;
    long double ox = 0, oy = 0, mx = 0, my = 0, co = 0;

    void add(double x, double y) {
        if (!std::isfinite(x) || !std::isfinite(y)) return;
        if (n == 0) { ox = x; oy = y; n = 1; return; }
        const long double sx = static_cast<long double>(x) - ox;
        const long double sy = static_cast<long double>(y) - oy;
        const long double dx = sx - mx;
        const long double dy = sy - my;
        ++n;
        mx += dx / n;
        my += dy / n;
        co += dx * (sy - my);
    }
};

static long double combined(const Moment& a, const Moment& b) {
    if (!a.n) return b.co;
    if (!b.n) return a.co;
    const long double dx = (b.ox - a.ox) + (b.mx - a.mx);
    const long double dy = (b.oy - a.oy) + (b.my - a.my);
    return a.co + b.co + dx * dy * (static_cast<long double>(a.n) * b.n / (a.n + b.n));
}

#ifdef _WIN32
#define EXPORT extern "C" __declspec(dllexport)
#else
#define EXPORT extern "C"
#endif

EXPORT void rolling_covariance(const double* x, const double* y, std::int64_t rows,
                               std::int64_t columns, std::int64_t window, double* out) {
    // Reused per column: O(window) scratch, independent of history/asset count.
    std::vector<Moment> front(static_cast<std::size_t>(window));
    for (std::int64_t j = 0; j < columns; ++j) {
        Moment back;
        std::int64_t back_start = 0, front_size = 0;
        for (std::int64_t i = 0; i < rows; ++i) {
            if (i >= window) {
                if (!front_size) {
                    Moment prefix;
                    for (std::int64_t k = i - 1; k >= back_start; --k) {
                        prefix.add(x[k * columns + j], y[k]);
                        front[static_cast<std::size_t>(front_size++)] = prefix;
                    }
                    back = Moment{};
                    back_start = i;
                }
                --front_size;
            }
            back.add(x[i * columns + j], y[i]);
            const Moment empty;
            const Moment& head = front_size ? front[static_cast<std::size_t>(front_size - 1)] : empty;
            const auto count = head.n + back.n;
            out[i * columns + j] = (i + 1 >= window && count == window && count > 1)
                ? static_cast<double>(combined(head, back) / (count - 1)) : NAN;
        }
    }
}
