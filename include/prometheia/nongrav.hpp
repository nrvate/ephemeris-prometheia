// SPDX-License-Identifier: GPL-2.0-or-later
//
// Non-gravitational acceleration, the model JPL's orbit solutions use
// (Marsden, Sekanina & Yeomans 1973; the offset DT, Yeomans & Chodas 1989).
// A comet's outgassing and an asteroid's Yarkovsky drift are the same three
// numbers under two laws:
//
//   a = g(r) (A1 r^ + A2 t^ + A3 n^)
//   g(r) = ALN (r/R0)^-NM (1 + (r/R0)^NN)^-NK
//
// r^ points from the Sun to the body, n^ along the orbit's angular momentum
// and t^ = n^ x r^, in the plane and forward. With DT, g is taken at the
// heliocentric distance the body had DT days earlier on its osculating
// orbit: a comet brightest after perihelion has DT > 0.
#ifndef PROMETHEIA_NONGRAV_HPP
#define PROMETHEIA_NONGRAV_HPP

#include <cmath>

#include <prometheia/kepler.hpp>

namespace prometheia {

struct NonGrav {
    double a1 = 0.0, a2 = 0.0, a3 = 0.0; // radial, transverse, normal, AU/day^2 at g = 1
    double dt = 0.0;                     // days
    // The law's constants; these are SBDB's defaults, water ice's. An
    // asteroid's inverse square is ALN 1, NK 0, NM 2, R0 1.
    double aln = 0.1112620426, nk = 4.6142, nm = 2.15, nn = 5.093, r0 = 2.808;

    bool any() const { return a1 != 0.0 || a2 != 0.0 || a3 != 0.0; }

    bool finite() const {
        for (double v : {a1, a2, a3, dt, aln, nk, nm, nn, r0})
            if (!std::isfinite(v))
                return false;
        return r0 > 0.0;
    }

    double g(double r_au) const {
        const double x = r_au / r0;
        const double fall = nm == 2.0 ? 1.0 / (x * x) : std::pow(x, -nm);
        return nk == 0.0 ? aln * fall : aln * fall * std::pow(1.0 + std::pow(x, nn), -nk);
    }

    // Adds the acceleration at heliocentric position r and velocity v (AU,
    // AU/day) to acc; mu is the Sun's GM, which only DT needs.
    void add(const double r[3], const double v[3], double mu, double acc[3]) const {
        const double h[3] = {r[1] * v[2] - r[2] * v[1], r[2] * v[0] - r[0] * v[2],
                             r[0] * v[1] - r[1] * v[0]};
        const double rr = std::sqrt(r[0] * r[0] + r[1] * r[1] + r[2] * r[2]);
        const double hh = std::sqrt(h[0] * h[0] + h[1] * h[1] + h[2] * h[2]);
        if (!(rr > 0.0) || !(hh > 0.0))
            return; // no orbital plane to resolve them in
        double at = rr;
        if (dt != 0.0) {
            const auto then = kepler_propagate(
                mu, State{Vec3(r[0], r[1], r[2]), Vec3(v[0], v[1], v[2])}, 0.0, -dt);
            if (then.ok() && std::isfinite(then.value().pos.x))
                at = norm(then.value().pos);
        }
        const double scale = g(at);
        const double cr = scale * a1 / rr, ct = scale * a2 / (hh * rr), cn = scale * a3 / hh;
        const double t[3] = {h[1] * r[2] - h[2] * r[1], h[2] * r[0] - h[0] * r[2],
                             h[0] * r[1] - h[1] * r[0]};
        for (int i = 0; i < 3; ++i)
            acc[i] += cr * r[i] + ct * t[i] + cn * h[i];
    }
};

} // namespace prometheia

#endif // PROMETHEIA_NONGRAV_HPP
