#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <numeric>
#include <stdexcept>
#include <vector>

namespace chaco {
struct Budget {
    double rain{}, infiltration{}, drain{}, boundary{};
};
struct Grid {
    int rows, cols;
    double dx, conductivity;  // m, m²/s
    std::vector<double> z, volume;
    // N, E, S, W. NaN means closed; finite values are exterior stages in m.
    std::array<double, 4> stage = {NAN, NAN, NAN, NAN};
    std::array<bool, 4> free_exit{}; // exterior stage assumed at local bed
    Grid(int r, int c, double cell, double k)
        : rows(r), cols(c), dx(cell), conductivity(k) {
        if (r < 1 || c < 1 || r > std::numeric_limits<int>::max()/c ||
            !std::isfinite(dx*dx) || dx <= 0 || !std::isfinite(k) || k <= 0)
            throw std::invalid_argument("invalid grid");
        z.resize(r*c);
        volume.resize(r*c);
    }
    int neighbor(int i, int d) const {
        switch (d) {
            case 0: return i >= cols ? i-cols : -1;
            case 1: return i%cols != cols-1 ? i+1 : -1;
            case 2: return i < (rows-1)*cols ? i+cols : -1;
            default: return i%cols ? i-1 : -1;
        }
    }
    double total() const { return std::accumulate(volume.begin(), volume.end(), 0.0); }
};
struct Indicators {
    // Integrals over the current output interval, plus event transit.
    std::vector<double> east, north, activity, transit, peak, peak_time, arrival, duration;
    Indicators(const Grid& g, bool vectors, bool flow, bool temporal) {
        const auto n = g.z.size();
        if (vectors) { east.resize(n); north.resize(n); activity.resize(n); }
        if (flow) transit.resize(n);
        if (temporal) {
            peak.resize(n); peak_time.resize(n); arrival.assign(n, NAN); duration.resize(n);
            for (size_t i=0; i<n; ++i) {
                peak[i] = g.volume[i]/(g.dx*g.dx);
                if (peak[i] >= .05) arrival[i] = 0;
            }
        }
    }
};

struct Sources {
    // 0: highlands, 1: urban, 2: other rain, 3: initial water.
    using Components = std::array<double,4>;
    std::array<std::vector<double>,4> volume, fraction, upper, lower;
    Components boundary{}, loss{}, rain{}, initial{};
    double max_error{};
    explicit Sources(const Grid& g, bool distributed) {
        for (int s=0; s<4; ++s) {
            volume[s].resize(g.z.size()); fraction[s].resize(g.z.size());
            if (distributed) { upper[s].resize(g.cols); lower[s].resize(g.cols); }
        }
        volume[3] = g.volume;
        initial[3] = g.total();
    }
};

// Row halos. A missing neighbor represents a physical edge, never a rank edge.
struct RowHalos {
    bool north, south;
    std::vector<double> z_n, z_s, wet_n, wet_s, in_n, in_s, send_n, send_s;
    double crossing{};
    RowHalos(int c, bool n, bool s) : north(n), south(s), z_n(c), z_s(c),
        wet_n(c), wet_s(c), in_n(c), in_s(c), send_n(c), send_s(c) {}
    virtual ~RowHalos() = default;
    virtual void exchange(const double* first, const double* last,
                          double* above, double* below) = 0;
};

struct PostSurface {
    virtual ~PostSurface() = default;
    virtual void apply(double dt, double time, std::vector<double>& next, Sources* source) = 0;
};

class Solver {
    Grid& grid;
    std::vector<double> available, next;
    std::vector<Budget> ledger;
    std::vector<std::array<double, 4>> outgoing;
    RowHalos* halos;
    int halo_side(int d) const {
        if (halos && d == 0 && halos->north) return 0;
        if (halos && d == 2 && halos->south) return 1;
        return -1;
    }
public:
    explicit Solver(Grid& g, RowHalos* h = nullptr) : grid(g), available(g.z.size()), next(g.z.size()),
                              ledger(g.z.size()), outgoing(g.z.size()), halos(h) {
        if (halos) halos->exchange(grid.z.data(), grid.z.data()+grid.z.size()-grid.cols,
                                   halos->z_n.data(), halos->z_s.data());
    }
    void step(double dt, double rain = 0, double infiltration = 0, double drain = 0,
              const std::vector<unsigned char>* region = nullptr, int rain_region = -1,
              Indicators* metrics = nullptr, Sources* source = nullptr, double time = 0,
              PostSurface* intervention = nullptr) {
        const double a = grid.dx*grid.dx, k = grid.conductivity;
        if (!std::isfinite(dt) || dt <= 0 || dt > a/(4*k) ||
            !std::isfinite(rain) || rain < 0 || !std::isfinite(infiltration) || infiltration < 0 ||
            !std::isfinite(drain) || drain < 0 || (source && (drain || infiltration > rain)))
            throw std::invalid_argument("invalid step or forcing");
        const int n = static_cast<int>(available.size());
        double gross[3]{}, losses[3]{};
#ifdef _OPENMP
#pragma omp parallel for schedule(static) reduction(+:gross[:3],losses[:3])
#endif
        for (int i=0; i<n; ++i) {
            if (!std::isfinite(grid.z[i])) { available[i] = 0; continue; }
            const int label = region ? (*region)[i] : 2;
            const bool exposed = rain_region < 0 || label == rain_region;
            const double rainfall = exposed ? a*rain*dt : 0.;
            const double wet = grid.volume[i] + rainfall;
            const double inf = std::min(wet, exposed ? a*infiltration*dt : 0.);
            const double out = std::min(wet-inf, drain*dt);
            available[i] = wet-inf-out;
            ledger[i].rain += rainfall;
            ledger[i].infiltration += inf;
            ledger[i].drain += out;
            if (source) {
                gross[label] += rainfall; losses[label] += inf;
                for (int s=0; s<4; ++s) {
                    const double vs = source->volume[s][i]+(s == label ? rainfall-inf : 0.);
                    source->fraction[s][i] = available[i] > 0 ? vs/available[i] : 0.;
                }
            }
        }
        if (halos) halos->exchange(available.data(), available.data()+n-grid.cols,
                                   halos->wet_n.data(), halos->wet_s.data());
#ifdef _OPENMP
#pragma omp parallel for schedule(static)
#endif
        for (int i=0; i<n; ++i) {
            auto& face = outgoing[i];
            face.fill(0);
            if (available[i] == 0) continue;
            const double h = available[i]/a;
            double want = 0;
            for (int d=0; d<4; ++d) {
                const int j = grid.neighbor(i, d);
                double head;
                if (j >= 0) {
                    if (!std::isfinite(grid.z[j])) continue;
                    head = (grid.z[i]-grid.z[j])+(h-available[j]/a);
                } else if (const int side = halo_side(d); side >= 0) {
                    const int c = i%grid.cols;
                    const double z = side ? halos->z_s[c] : halos->z_n[c];
                    if (!std::isfinite(z)) continue;
                    const double wet = side ? halos->wet_s[c] : halos->wet_n[c];
                    head = (grid.z[i]-z)+(h-wet/a);
                } else if (grid.free_exit[d]) head = h;
                else if (std::isfinite(grid.stage[d]))
                    head = h+std::min(0., grid.z[i]-grid.stage[d]);
                else continue;
                face[d] = dt*k*std::max(0., head);
                want += face[d];
            }
            const double scale = want > available[i] ? available[i]/want : 1.;
            // Keep the proportional limiter. Cap the final rounding of each
            // face by the same running remainder used during the update.
            double remaining = available[i];
            for (double& f : face) {
                f = std::min(f*scale, remaining);
                remaining -= f;
            }
        }
        if (halos) {
            for (int c=0; c<grid.cols; ++c) {
                halos->send_n[c] = halos->north ? outgoing[c][0] : 0;
                halos->send_s[c] = halos->south ? outgoing[n-grid.cols+c][2] : 0;
                halos->crossing += halos->send_n[c]+halos->send_s[c];
            }
            halos->exchange(halos->send_n.data(), halos->send_s.data(),
                            halos->in_n.data(), halos->in_s.data());
            if (source) for (int s=0; s<4; ++s) {
                const auto* weights = source->fraction[s].data();
                halos->exchange(weights, weights+n-grid.cols, source->upper[s].data(), source->lower[s].data());
            }
        }
        const bool track_flow = metrics && (!metrics->east.empty() || !metrics->transit.empty());
        double escaped[4]{}, error = 0., relative = 0.;
        int invalid = 0;
#ifdef _OPENMP
#pragma omp parallel for schedule(static) reduction(+:escaped[:4]) reduction(max:error,relative,invalid)
#endif
        for (int i=0; i<n; ++i) {
            double left = available[i], incoming = 0;
            double in[4]{}, external = 0;
            int donor[4], side[4];
            for (int d=0; d<4; ++d) {
                const double f = outgoing[i][d];
                left -= f;
                const int j = grid.neighbor(i, d);
                donor[d] = j;
                side[d] = j < 0 ? halo_side(d) : -1;
                if (j >= 0) in[d] = outgoing[j][(d+2)%4];
                else if (side[d] >= 0) in[d] = side[d] ? halos->in_s[i%grid.cols] : halos->in_n[i%grid.cols];
                else { ledger[i].boundary += f; external += f; }
                incoming += in[d];
            }
            next[i] = left+incoming;
            if (track_flow) {
                const auto& f = outgoing[i];
                const double gross_flow = .5*(f[0]+f[1]+f[2]+f[3]+incoming);
                if (!metrics->east.empty()) {
                    metrics->east[i] += .5*((f[1]-in[1])-(f[3]-in[3]));
                    metrics->north[i] += .5*((f[0]-in[0])-(f[2]-in[2]));
                    metrics->activity[i] += gross_flow;
                }
                if (!metrics->transit.empty()) metrics->transit[i] += gross_flow;
            }
            if (source) {
                double sum = 0.;
                for (int s=0; s<4; ++s) {
                    const auto& weight = source->fraction[s];
                    // The hydraulic remainder times the donor fraction is equivalent to
                    // subtracting all proportional sends, without cancellation near zero.
                    double vs = left*weight[i];
                    escaped[s] += external*weight[i];
                    for (int d=0; d<4; ++d) if (in[d] > 0) {
                        const double fs = donor[d] >= 0 ? weight[donor[d]] :
                            (side[d] ? source->lower[s] : source->upper[s])[i%grid.cols];
                        vs += in[d]*fs;
                    }
                    if (!std::isfinite(vs) || vs < 0) invalid = 1;
                    source->volume[s][i] = vs;
                    sum += vs;
                }
                const double delta = std::abs(sum-next[i]);
                // Near-dry cells can lose a sub-ULP contribution in wet minus loss.
                error = std::max(error, delta);
                relative = std::max(relative, delta/std::max(1.,next[i]));
            }
        }
        if (source) {
            if (invalid || relative > 1e-9) throw std::runtime_error("source cell balance outside tolerance");
            source->max_error = std::max(source->max_error,error);
            for (int s=0; s<4; ++s) {
                source->boundary[s] += escaped[s];
                if (s < 3) { source->rain[s] += gross[s]; source->loss[s] += losses[s]; }
            }
        }
        if (intervention) intervention->apply(dt, time, next, source);
        if (metrics && !metrics->peak.empty()) {
#ifdef _OPENMP
#pragma omp parallel for schedule(static)
#endif
            for (int i=0; i<n; ++i) if (std::isfinite(grid.z[i])) {
                const double before = grid.volume[i]/a, after = next[i]/a;
                if (after > metrics->peak[i]) { metrics->peak[i] = after; metrics->peak_time[i] = time+dt; }
                if (after >= .05 && std::isnan(metrics->arrival[i])) metrics->arrival[i] = time+dt;
                if (before >= .05 && after >= .05) metrics->duration[i] += dt;
                else if (before >= .05 || after >= .05)
                    metrics->duration[i] += dt*((std::max(before,after)-.05)/std::abs(after-before));
            }
        }
        grid.volume.swap(next);
    }
    Budget budget() const {
        Budget b;
        for (const auto& x : ledger) {
            b.rain += x.rain; b.infiltration += x.infiltration;
            b.drain += x.drain; b.boundary += x.boundary;
        }
        return b;
    }
};
} // namespace chaco
