// Re-run the three original participants against the production release grid.
#include "m4_execution_watch.hpp"
#include <cstdint>
#include <iostream>

int main() {
    std::uint64_t origin, observed;
    if (!(std::cin >> origin >> observed)) return 1;
    stratadrive::simulation::M4ExecutionWatch watch(origin, origin + 26000000, 0xe0);
    unsigned owner, expected_slot;
    std::uint64_t start, end;
    unsigned calls = 0;
    while (std::cin >> owner >> expected_slot >> start >> end) {
        if (owner < 5 || owner > 7 || end < start || end > observed) return 2;
        const auto slot = watch.begin(owner, start, true);
        if (!slot || *slot != expected_slot) return 3;
        watch.finish(owner, slot, end, 0);
        ++calls;
    }
    const auto faults = watch.poll(9, observed);
    if (calls != 4 || faults[5] || !faults[6] || !faults[7]) return 4;
    unsigned missed = 0;
    for (const auto& row : watch.rows()) {
        if (row.detected_ns == 0) continue;
        if (row.slot != 0 || row.start_ns || row.end_ns || row.detected_ns != observed) return 5;
        ++missed;
    }
    if (missed != 2) return 6;
    std::cout << "Reproduced both missing jobs on the original deadline monitor.\n";
}
