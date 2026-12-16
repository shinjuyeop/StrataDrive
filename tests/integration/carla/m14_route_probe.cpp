// Offline only. Exercise the actual constructor and footprint geometry separately.
// No plan, command, clock or simulator is created.
#include "classical_planner.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <vector>

using namespace stratadrive::central;

int main() {
    try {
        double speed, first, last, advance;
        unsigned count;
        if (!(std::cin >> speed >> first >> last >> advance >> count) ||
            !(speed > 0 && first >= 0 && last > first && advance > 0) ||
            !std::isfinite(speed) || !std::isfinite(last) || !std::isfinite(advance) ||
            count < 2 || count > 2001)
            throw std::invalid_argument("expected speed, interval, advance and point count");

        std::vector<RoutePoint> points(count);
        for (auto& p : points)
            if (!(std::cin >> p.x_m >> p.y_m)) throw std::invalid_argument("incomplete route");
        if (!(std::cin >> std::ws).eof()) throw std::invalid_argument("trailing input");

        PlannerRouteConfig config;
        config.mass_kg = 1696;
        config.closed_fixture_near_field = true;
        // Validate the same geometry at the original cap before attributing a
        // constructor rejection to speed. Never raise the cap on the test route.
        const PlanningRoute geometry(points, config);
        auto candidate = config;
        candidate.speed_cap_mps = speed;
        bool accepted = true;
        try {
            const PlanningRoute checked(points, candidate);
        } catch (const std::invalid_argument&) {
            accepted = false;
        }

        // Favourable limit: straight sensor corridor, no occlusion, no
        // registration uncertainty, capture at the exact centreline pose.
        MetricScene scene{};
        const double camera = MetricCalibration{}.mount.x;
        scene.corridor.near_blind_m = camera + 2;
        scene.corridor.clear_to_m = camera + 25;
        LocalizationSnapshot pose{};
        const AvailableForce force{};
        const PlanningInput input{0, pose, scene, pose, force};
        double arc = 0;
        double min_front = 0, max_front = 0;
        unsigned sampled = 0, outside_route = 0, standard = 0, wide = 0;
        for (unsigned i = 1; i < count; ++i) {
            const auto& a = points[i - 1];
            const auto& b = points[i];
            const double dx = b.x_m - a.x_m, dy = b.y_m - a.y_m;
            const double length = std::hypot(dx, dy);
            const double s = arc + length / 2;
            arc += length;
            if (s < first || s >= last) continue;
            ++sampled;
            pose.state = {a.x_m + dx / 2, a.y_m + dy / 2, std::atan2(dy, dx), 0, 0};
            // point() alone would silently clamp a target beyond route end.
            if (!geometry.lookahead(pose, s, advance)) {
                ++outside_route;
                continue;
            }
            const auto stop = geometry.point(pose, s, advance);
            // Transverse extent of the two front corners, including the 1 m
            // longitudinal reserve but *before* the checker's registration buffer.
            const double extent = std::abs(stop.y_m + (config.front_m + 1.) * std::sin(stop.yaw_rad))
                                + config.half_width_m * std::abs(std::cos(stop.yaw_rad));
            if (sampled - outside_route == 1) min_front = extent;
            min_front = std::min(min_front, extent);
            max_front = std::max(max_front, extent);
            scene.corridor.half_width_m = 1.25;
            standard += geometry.footprint_supported(input, stop, 1.);
            scene.corridor.half_width_m = 1.45;
            wide += geometry.footprint_supported(input, stop, 1.);
        }
        std::cout << std::boolalpha << std::setprecision(15)
                  << "{\"route_cap_accepted\":" << accepted
                  << ",\"camera_from_rear_m\":" << camera
                  << ",\"front_from_rear_m\":" << config.front_m
                  << ",\"sampled\":" << sampled << ",\"outside_route\":" << outside_route
                  << ",\"standard_supported\":" << standard << ",\"wide_supported\":" << wide
                  << ",\"front_lateral_extent_m\":";
        if (sampled > outside_route) std::cout << '[' << min_front << ',' << max_front << ']';
        else std::cout << "null";
        std::cout << "}\n";
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
