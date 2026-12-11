#include "runoff.hpp"

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <map>
#include <set>
#include <string>
#include <type_traits>
#include <sched.h>
#include <sys/resource.h>
#include <unistd.h>
#ifdef _OPENMP
#include <omp.h>
#endif
#ifdef CHACO_MPI
#include <mpi.h>
#endif

namespace fs = std::filesystem;
using chaco::Grid;
using Clock = std::chrono::steady_clock;
double now() { return std::chrono::duration<double>(Clock::now().time_since_epoch()).count(); }

// FastAPI supplies the CPU set of the service. Standalone MPI keeps its own host/binding policy.
void local_binding(int rank, int size, int threads) {
    const char* requested = std::getenv("CHACOFLOOD_LOCAL_CPUS");
    if (!requested) return;
    cpu_set_t mask;
    CPU_ZERO(&mask);
    std::istringstream values(requested);
    std::string item;
    std::vector<int> cpus;
    while (std::getline(values,item,',')) {
        const int cpu = std::stoi(item);
        if (cpu < 0 || cpu >= CPU_SETSIZE) throw std::runtime_error("CPU unavailable for local binding");
        cpus.push_back(cpu);
    }
    if (cpus.size() < static_cast<size_t>(size)*threads) throw std::runtime_error("not enough CPUs for local binding");
    if (size == 1) {
        for (int cpu : cpus) CPU_SET(cpu,&mask);
    } else {
        for (int i=0; i<threads; ++i) CPU_SET(cpus[rank*threads+i],&mask);
    }
    if (sched_setaffinity(0,sizeof(mask),&mask)!=0) throw std::runtime_error("could not apply local CPU affinity");
    cpu_set_t actual;
    if (sched_getaffinity(0,sizeof(actual),&actual)!=0 || !CPU_EQUAL(&mask,&actual))
        throw std::runtime_error("effective CPU affinity does not match the request");
}

std::string affinity() {
    cpu_set_t mask;
    if (sched_getaffinity(0,sizeof(mask),&mask)!=0) return {};
    std::string result;
    for (int i=0; i<CPU_SETSIZE; ++i) if (CPU_ISSET(i,&mask)) {
        if (!result.empty()) result += ';';
        result += std::to_string(i);
    }
    return result;
}

struct Runtime {
    int rank = 0, size = 1;
    Runtime(int& argc, char**& argv) {
#ifdef CHACO_MPI
        int provided;
        MPI_Init_thread(&argc, &argv, MPI_THREAD_FUNNELED, &provided);
        if (provided < MPI_THREAD_FUNNELED) MPI_Abort(MPI_COMM_WORLD, 2);
        MPI_Comm_rank(MPI_COMM_WORLD, &rank);
        MPI_Comm_size(MPI_COMM_WORLD, &size);
#else
        (void)argc; (void)argv;
#endif
    }
    ~Runtime() {
#ifdef CHACO_MPI
        MPI_Finalize();
#endif
    }
    double phase_start() const {
#ifdef CHACO_MPI
        MPI_Barrier(MPI_COMM_WORLD);
        return MPI_Wtime();
#else
        return now();
#endif
    }
    double phase_now() const {
#ifdef CHACO_MPI
        return MPI_Wtime();
#else
        return now();
#endif
    }
    std::vector<double> maxima(const std::vector<double>& local) const {
#ifdef CHACO_MPI
        std::vector<double> peak(local.size());
        MPI_Reduce(local.data(),peak.data(),static_cast<int>(local.size()),MPI_DOUBLE,MPI_MAX,0,MPI_COMM_WORLD);
        return peak;
#else
        return local;
#endif
    }
    template<class T> void scatter(const std::vector<T>& full, std::vector<T>& local,
                 const std::vector<int>& counts, const std::vector<int>& offsets) const {
#ifdef CHACO_MPI
        const auto type = std::is_same_v<T,double> ? MPI_DOUBLE : MPI_UNSIGNED_CHAR;
        MPI_Scatterv(full.data(), counts.data(), offsets.data(), type, local.data(),
                     counts[rank], type, 0, MPI_COMM_WORLD);
#else
        (void)counts; (void)offsets;
        local = full;
#endif
    }
    void gather(const std::vector<double>& local, std::vector<double>& full,
                const std::vector<int>& counts, const std::vector<int>& offsets) const {
#ifdef CHACO_MPI
        MPI_Gatherv(local.data(), counts[rank], MPI_DOUBLE, full.data(), counts.data(),
                    offsets.data(), MPI_DOUBLE, 0, MPI_COMM_WORLD);
#else
        (void)counts; (void)offsets;
        full = local;
#endif
    }
    template<size_t N> std::array<double,N> sum(const std::array<double,N>& local) const {
#ifdef CHACO_MPI
        std::array<double,N> result{};
        MPI_Reduce(local.data(), result.data(), N, MPI_DOUBLE, MPI_SUM, 0, MPI_COMM_WORLD);
        return result;
#else
        return local;
#endif
    }
    template<size_t N> std::vector<char> reports(const std::array<char,N>& local) const {
        std::vector<char> result(rank == 0 ? size*local.size() : 0);
#ifdef CHACO_MPI
        MPI_Gather(local.data(), local.size(), MPI_CHAR, result.data(), local.size(), MPI_CHAR, 0, MPI_COMM_WORLD);
#else
        std::copy(local.begin(), local.end(), result.begin());
#endif
        return result;
    }
};

#ifdef CHACO_MPI
struct MpiHalos : chaco::RowHalos {
    int up, down, cols;
    double communication{};
    MpiHalos(const Runtime& rt, int c) : RowHalos(c, rt.rank > 0, rt.rank+1 < rt.size),
        up(north ? rt.rank-1 : MPI_PROC_NULL), down(south ? rt.rank+1 : MPI_PROC_NULL), cols(c) {}
    void exchange(const double* first, const double* last, double* above, double* below) override {
        const double t = now();
        MPI_Sendrecv(first, cols, MPI_DOUBLE, up, 1, below, cols, MPI_DOUBLE, down, 1,
                     MPI_COMM_WORLD, MPI_STATUS_IGNORE);
        MPI_Sendrecv(last, cols, MPI_DOUBLE, down, 2, above, cols, MPI_DOUBLE, up, 2,
                     MPI_COMM_WORLD, MPI_STATUS_IGNORE);
        communication += now()-t;
    }
};
#endif

double number(const char* s, double min, double max) {
    size_t used;
    const double x = std::stod(s, &used);
    if (s[used] || !std::isfinite(x) || x < min || x > max) throw std::invalid_argument("invalid number");
    return x;
}
int integer(const char* s, int min, int max) {
    const double x = number(s, min, max);
    if (x != std::floor(x)) throw std::invalid_argument("expected integer");
    return static_cast<int>(x);
}

std::ofstream output(const fs::path& path, bool binary = false) {
    std::ofstream file;
    file.exceptions(std::ios::failbit | std::ios::badbit);
    file.open(path, binary ? std::ios::binary : std::ios::out);
    file << std::setprecision(17);
    return file;
}

struct Drainage : chaco::PostSurface {
    int outlet = -1;
    bool external = false;
    double capacity{}, captured{}, active_s{}, communication{};
    chaco::Sources::Components components{};
    std::vector<int> cells;
    std::ofstream series;

    Drainage(const Runtime& rt, const fs::path& input, const fs::path& dest,
             const std::vector<double>& z, int rows, int cols, int offset, int count) {
        int mode = 0, discharge = -1, n = 0;
        std::vector<int> indices;
        if (rt.rank == 0) {
            std::ifstream file(input);
            std::string version, type, extra;
            if (!(file >> version >> capacity >> type >> discharge >> n) || version != "CHACO-DRAIN-1" ||
                !std::isfinite(capacity) || capacity < 0 || capacity > 1e6 ||
                (type != "internal" && type != "external") || n < 1 || n >= rows*cols ||
                discharge < 0 || discharge >= rows*cols || !std::isfinite(z[discharge]))
                throw std::invalid_argument("invalid drainage configuration");
            mode = type == "external";
            const int r = discharge/cols, c = discharge%cols;
            if (mode && r != 0 && r != rows-1 && c != 0 && c != cols-1)
                throw std::invalid_argument("external drainage requires a perimeter cell");
            indices.resize(n);
            for (int& idx : indices) {
                if (!(file >> idx) || idx < 0 || idx >= rows*cols || idx == discharge || !std::isfinite(z[idx]))
                    throw std::invalid_argument("invalid drainage capture cell");
            }
            auto sorted = indices;
            std::sort(sorted.begin(), sorted.end());
            if (std::adjacent_find(sorted.begin(), sorted.end()) != sorted.end() || file >> extra)
                throw std::invalid_argument("duplicate capture cell or trailing drainage data");
            auto config = output(dest/"drainage.txt");
            config << version << '\n' << capacity << ' ' << type << ' ' << discharge << ' ' << n << '\n';
            for (int idx : indices) config << idx << '\n';
            config.close();
            series = output(dest/"drainage.csv");
            series << "from_s,to_s,captured_m3,flow_m3_s,cumulative_m3,internal_m3,external_m3,active_s,at_capacity,source0_m3,source1_m3,source2_m3,source3_m3\n";
        }
#ifdef CHACO_MPI
        if (rt.size > 1) {
            MPI_Bcast(&capacity, 1, MPI_DOUBLE, 0, MPI_COMM_WORLD);
            int config[]{mode,discharge,n};
            MPI_Bcast(config, 3, MPI_INT, 0, MPI_COMM_WORLD);
            mode = config[0]; discharge = config[1]; n = config[2];
            indices.resize(n);
            MPI_Bcast(indices.data(), n, MPI_INT, 0, MPI_COMM_WORLD);
        }
        distributed = rt.size > 1;
#endif
        external = mode;
        if (!external && discharge >= offset && discharge < offset+count) outlet = discharge-offset;
        for (int idx : indices) if (idx >= offset && idx < offset+count) cells.push_back(idx-offset);
    }

    void apply(double dt, double time, std::vector<double>& next, chaco::Sources* source) override {
        const double started=now();
        if (capacity == 0) {
            if (series.is_open()) series << time << ',' << time+dt << ",0,0,0,0,0,0,0,0,0,0,0\n";
            phase_s+=now()-started;
            return;
        }
        double available = 0;
        for (int i : cells) available += next[i];
        reduce(&available,1);
        const double limit = capacity*dt;
        const double fraction = available > limit ? limit/available : 1.;
        std::array<double,5> transfer{};
        if (available > 0) {
            for (int i : cells) {
                const double before = next[i];
                const double sent = before*fraction;
                next[i] -= sent;
                transfer[0] += sent;
                if (source) {
                    for (int s=0; s<4; ++s) {
                        double& value = source->volume[s][i];
                        const double part = value*fraction;
                        value -= part;
                        transfer[1+s] += part;
                    }
                    check(next[i], i, *source);
                }
            }
            if (!external && outlet<0) crossing_m3+=transfer[0];
            reduce(transfer.data(),source ? 5 : 1);
        }
        if (outlet >= 0) {
            next[outlet] += transfer[0];
            if (source) {
                for (int s=0; s<4; ++s) source->volume[s][outlet] += transfer[1+s];
                check(next[outlet], outlet, *source);
            }
        }
        captured += transfer[0];
        if (transfer[0] > 0) active_s += dt;
        for (int s=0; s<4; ++s) components[s] += transfer[1+s];
        if (series.is_open()) series << time << ',' << time+dt << ',' << transfer[0] << ',' << transfer[0]/dt << ','
            << captured << ',' << (external ? 0. : transfer[0]) << ',' << (external ? transfer[0] : 0.) << ','
            << active_s << ',' << (available >= limit) << ',' << transfer[1] << ',' << transfer[2] << ','
             << transfer[3] << ',' << transfer[4] << '\n';
        phase_s+=now()-started;
    }

    double crossing_m3{}, phase_s{};

private:
#ifdef CHACO_MPI
    bool distributed = false;
#endif
    void reduce(double* values, int n) {
#ifdef CHACO_MPI
        if (distributed) {
            const double start = now();
            MPI_Allreduce(MPI_IN_PLACE, values, n, MPI_DOUBLE, MPI_SUM, MPI_COMM_WORLD);
            communication += now()-start;
        }
#else
        (void)values; (void)n;
#endif
    }
    static void check(double volume, int i, chaco::Sources& source) {
        double sum = 0;
        for (const auto& component : source.volume) {
            const double value = component[i];
            if (!std::isfinite(value) || value < 0) throw std::runtime_error("invalid drainage source volume");
            sum += value;
        }
        const double error = std::abs(sum-volume);
        if (error > 1e-9*std::max(1.,volume)) throw std::runtime_error("drainage source cell balance outside tolerance");
        source.max_error = std::max(source.max_error,error);
    }
};

template<class T> void raster(const fs::path& path, const std::vector<double>& v,
                              const std::vector<double>& z, double a) {
    std::vector<T> values(v.size());
    for (size_t i=0; i<v.size(); ++i)
        values[i] = std::isfinite(z[i]) ? static_cast<T>(v[i]/a) : std::numeric_limits<T>::quiet_NaN();
    auto stream = output(path, true);
    stream.write(reinterpret_cast<const char*>(values.data()), values.size()*sizeof(T));
    stream.close();
}

#include "urban.hpp"

void simulate(const Runtime& rt, int argc, char** argv) {
    const double engine_start = rt.phase_start();
    const double start = now();
    if (argc < 16) throw std::invalid_argument(
        "Usage: simulate terrain.f32 out rows cols cell_m rain_mm_h rain_s total_s loss_pct initial_m k_m2_s dt_s save_s boundary threads [block_rows] [--mask FILE] [--region all|highlands|urban] [--vectors] [--transit] [--temporal] [--sources]\n"
        "boundary: closed, free, a stage in m, or four comma-separated faces N,E,S,W; save_s=0: final only; "
        "block_rows: comma-separated positive row counts in rank order; --drainage FILE: CHACO-DRAIN-1; "
        "--stormwater FILE: CHACO-STORMWATER-1 (urban network only)");
    const fs::path input = argv[1], dest = argv[2];
    const int rows = integer(argv[3], 1, 100000), cols = integer(argv[4], 1, 100000);
    if (rows < rt.size || rows > std::numeric_limits<int>::max()/cols)
        throw std::invalid_argument("invalid domain or more ranks than rows");
    const double dx = number(argv[5], .01, 10000), a = dx*dx;
    const double rain = number(argv[6], 0, 10000)/3600000.;
    const double rain_s = number(argv[7], 0, 1e8), total_s = number(argv[8], .001, 1e8);
    const double loss = number(argv[9], 0, 100)/100.;
    const double initial = number(argv[10], 0, 100), k = number(argv[11], .000001, 1e5);
    const double dt = number(argv[12], .001, 1e8), save = number(argv[13], 0, 1e8);
    const int threads = integer(argv[15], 1, 1024);
    local_binding(rt.rank,rt.size,threads);
    const auto binding = affinity();
    if (rain_s > total_s || total_s/dt > 1e7 || (save > 0 && (save < dt || total_s/save > 10000)))
        throw std::invalid_argument("invalid durations, step count or storage interval");
#ifdef _OPENMP
    omp_set_dynamic(0);
    omp_set_num_threads(threads);
    int actual_threads = 1;
#pragma omp parallel
    {
#pragma omp single
        actual_threads = omp_get_num_threads();
    }
#else
    if (threads != 1) throw std::invalid_argument("sequential binary requires one thread");
    const int actual_threads = 1;
#endif

    int arg = 16;
    std::vector<int> blocks;
    if (arg < argc && std::string(argv[arg]).rfind("--", 0) != 0) {
        const std::string list = argv[arg++];
        for (size_t begin=0, end; ; begin=end+1) {
            end = list.find(',', begin);
            blocks.push_back(integer(list.substr(begin,end-begin).c_str(),1,rows));
            if (end == std::string::npos) break;
        }
        if (blocks.size() != static_cast<size_t>(rt.size) || std::accumulate(blocks.begin(), blocks.end(), 0LL) != rows)
            throw std::invalid_argument("block_rows must specify one positive row count per rank and cover the grid");
    } else {
        for (int i=0; i<rt.size; ++i) blocks.push_back(rows/rt.size+(i<rows%rt.size));
    }
    bool vectors = false, transit = false, temporal = false, sources = false;
    fs::path mask, drainage, aoi_path, urban_path, stormwater;
    double dv=.5, exchange_k=2.;
    bool urban_bilinear=false, urban_limited=true, urban_no_faces=false;
    int region = -1;
    for (; arg < argc; ++arg) {
        const std::string flag = argv[arg];
        if (flag == "--vectors") vectors = true;
        else if (flag == "--transit") transit = true;
        else if (flag == "--temporal") temporal = true;
        else if (flag == "--sources") sources = true;
        else if (flag == "--urban-network" && arg+1<argc) urban_path=argv[++arg];
        else if (flag == "--urban-dv" && arg+1<argc) dv=number(argv[++arg],.001,10);
        else if (flag == "--urban-dx" && arg+1<argc) exchange_k=number(argv[++arg],.001,10);
        else if (flag == "--urban-bilinear") urban_bilinear=true;
        else if (flag == "--urban-open-contacts") urban_limited=false;
        else if (flag == "--urban-no-faces") urban_no_faces=true; // pilot equivalence only
        else if (flag == "--mask" && arg+1 < argc) mask = argv[++arg];
        else if (flag == "--drainage" && arg+1 < argc && drainage.empty()) drainage = argv[++arg];
        else if (flag == "--stormwater" && arg+1 < argc && stormwater.empty()) stormwater = argv[++arg];
        else if (flag == "--aoi-mask" && arg+1 < argc && aoi_path.empty()) aoi_path = argv[++arg];
        else if (flag == "--region" && arg+1 < argc) {
            const std::string label = argv[++arg];
            if (label == "all") region = -1;
            else if (label == "highlands") region = 0;
            else if (label == "urban") region = 1;
            else throw std::invalid_argument("unknown rain region");
        } else throw std::invalid_argument("unknown or incomplete option: " + flag);
    }
    if (region >= 0 && mask.empty()) throw std::invalid_argument("regional rain requires a mask");
    const bool vial=!urban_path.empty();
    if(!vial && dt>a/(4*k)) throw std::invalid_argument("territorial step exceeds A/(4k)");
    if(vial && !drainage.empty()) throw std::invalid_argument("drainage requires a territorial simulation");
    if(!vial && !stormwater.empty()) throw std::invalid_argument("stormwater requires an urban network");
    std::vector<int> counts(rt.size), offsets(rt.size);
    for (int i=0, offset=0; i<rt.size; ++i) {
        counts[i] = blocks[i]*cols;
        offsets[i] = offset;
        offset += counts[i];
    }
    Grid g(counts[rt.rank]/cols, cols, dx, k);
    const std::string spec = argv[14];
    std::vector<std::string> faces;
    for (size_t begin=0, end; ; begin=end+1) {
        end = spec.find(',', begin);
        faces.push_back(spec.substr(begin, end-begin));
        if (end == std::string::npos) break;
    }
    if (faces.size() == 1) faces.resize(4, faces.front());
    if (faces.size() != 4) throw std::invalid_argument("expected four boundary faces");
    for (int d=0; d<4; ++d) {
        if (faces[d] == "free") g.free_exit[d] = true;
        else if (faces[d] != "closed") g.stage[d] = number(faces[d].c_str(), -10000, 10000);
    }

    std::vector<double> z, full;
    double load = 0;
    if (rt.rank == 0) {
        const double t = now();
        // Raw IEEE754 little-endian on the supported hosts. NaN marks NoData.
        const uint16_t endian = 1;
        if (*reinterpret_cast<const unsigned char*>(&endian) != 1 || sizeof(float) != 4 || sizeof(double) != 8)
            throw std::runtime_error("unsupported binary representation");
        std::vector<float> raw(static_cast<size_t>(rows)*cols);
        std::ifstream stream(input, std::ios::binary);
        if (!stream.read(reinterpret_cast<char*>(raw.data()), raw.size()*sizeof(float)) || stream.peek() != EOF)
            throw std::runtime_error("terrain size does not match the grid");
        if (!std::any_of(raw.begin(), raw.end(), [](float x){ return std::isfinite(x); }) ||
            std::any_of(raw.begin(), raw.end(), [](float x){ return !std::isnan(x) && (!std::isfinite(x) || std::abs(x)>1e5); }))
            throw std::runtime_error("invalid terrain values");
        z.assign(raw.begin(), raw.end());
        load = now()-t;
        if (!fs::create_directory(dest)) throw std::runtime_error("output directory already exists");
        fs::path metadata = input; metadata.replace_extension(".json");
        if (fs::exists(metadata)) fs::copy_file(metadata, dest/"grid.json");
        full.resize(z.size());
    }
    rt.scatter(z, g.z, counts, offsets);
    std::vector<unsigned char> labels;
    if (!mask.empty()) {
        std::vector<unsigned char> raw(rt.rank == 0 ? z.size() : 0);
        if (rt.rank == 0) {
            std::ifstream stream(mask, std::ios::binary);
            if (!stream.read(reinterpret_cast<char*>(raw.data()), raw.size()) || stream.peek() != EOF ||
                std::any_of(raw.begin(),raw.end(),[](unsigned char v){return v > 2;}))
                throw std::runtime_error("invalid region mask: expected one byte (0,1,2) per cell");
            fs::copy_file(mask, dest/"regions.u8");
        }
        labels.resize(g.z.size());
        rt.scatter(raw, labels, counts, offsets);
    }
    std::array<double,3> exposed{};
    for (size_t i=0; i<g.z.size(); ++i) if (std::isfinite(g.z[i])) g.volume[i] = initial*a;
    for (size_t i=0; i<g.z.size(); ++i) if (std::isfinite(g.z[i])) ++exposed[labels.empty()?2:labels[i]];
    const auto cells = rt.sum(exposed);
    if (rt.rank == 0 && region >= 0 && !cells[region]) throw std::runtime_error("selected region has no valid cells");
    const auto initial_sum = rt.sum(std::array<double,1>{g.total()});
    std::vector<unsigned char> aoi;
    std::vector<int> flooded_by_step;
    if (!aoi_path.empty()) {
        std::vector<unsigned char> raw(rt.rank == 0 ? z.size() : 0);
        if (rt.rank == 0) {
            std::ifstream file(aoi_path,std::ios::binary);
            if (!file.read(reinterpret_cast<char*>(raw.data()),raw.size()) || file.peek() != EOF ||
                std::any_of(raw.begin(),raw.end(),[](unsigned char x){return x>1;}))
                throw std::runtime_error("invalid AOI mask");
        }
        aoi.resize(g.z.size());
        rt.scatter(raw,aoi,counts,offsets);
    }
    const auto count_flooded = [&]() {
        if (aoi.empty()) return;
        int domain = 0, interest = 0;
#ifdef _OPENMP
#pragma omp parallel for schedule(static) reduction(+:domain,interest)
#endif
        for (int i=0; i<static_cast<int>(g.volume.size()); ++i) if (g.volume[i]/a >= .05) {
            ++domain; interest += aoi[i];
        }
        flooded_by_step.push_back(domain); flooded_by_step.push_back(interest);
    };
    std::unique_ptr<chaco::RowHalos> halos;
#ifdef CHACO_MPI
    if (rt.size > 1) halos = std::make_unique<MpiHalos>(rt, cols);
#endif
    std::unique_ptr<chaco::Solver> solver;
    std::unique_ptr<urban::Solver> streets;
    std::unique_ptr<urban::Network> network;
    double effective=dt;
    if(vial) {
        network=std::make_unique<urban::Network>(rt,urban_path,rows,cols);
        if(urban_no_faces) {
            if(spec!="closed") throw std::invalid_argument("pilot face-off verification requires closed boundary");
            for(int i=0;i<rows*cols;++i) {
                if((i+1)%cols) network->faces.push_back({i,i+1,0});
                if(i+cols<rows*cols) network->faces.push_back({i,i+cols,0});
            }
        }
        auto start_rows=offsets;start_rows.push_back(rows*cols);
        streets=std::make_unique<urban::Solver>(rt,*network,g,start_rows,labels,initial,dv,exchange_k,urban_bilinear,urban_limited,sources,vectors,temporal);
        if(!stormwater.empty()) streets->collector=std::make_unique<urban::Stormwater>(rt,stormwater,*streets,start_rows);
        effective=std::min(dt,.8*streets->stable);
        if(!(effective>0) || total_s/effective>1e7) throw std::invalid_argument("urban stable step requires more than 10 million substeps");
        if(initial>=.05 && !rt.rank) for(const auto& road:network->roads) streets->simultaneous+=road.length;
        for(int i=0;i<static_cast<int>(g.volume.size());++i) if(streets->area[i]==0) g.volume[i]=0;
    } else solver=std::make_unique<chaco::Solver>(g,halos.get());
    chaco::Indicators metrics(g, vectors, transit, temporal);
    auto source = sources && !vial ? std::make_unique<chaco::Sources>(g, !!halos) : nullptr;
    auto drain = drainage.empty() ? nullptr : std::make_unique<Drainage>(rt,drainage,dest,z,rows,cols,offsets[rt.rank],counts[rt.rank]);
#ifdef CHACO_MPI
    const double halo_preparation = halos ? static_cast<MpiHalos*>(halos.get())->communication : 0.;
#endif
    const double preparation = now()-start-load;
    double calculation = 0, consolidation = 0, writing = 0;
    std::ofstream frames, source_frames, road_frames;
    const bool extended = vectors || transit || temporal || sources || !mask.empty() || drain;
    if (rt.rank == 0) {
        auto params = output(dest/"scenario.csv");
        params << "rows,cols,cell_m,rain_mm_h,rain_s,total_s,loss_pct,initial_m,k_m2_s,dt_s,save_s,north,east,south,west\n"
            << rows << ',' << cols << ',' << dx << ',' << argv[6] << ',' << rain_s << ',' << total_s << ','
            << argv[9] << ',' << initial << ',' << k << ',' << dt << ',' << save;
        for (const auto& face : faces) params << ',' << face;
        params << '\n';
        params.close();
        frames = output(dest/"frames.csv");
        frames << "frame,time_s,initial_m3,rain_m3,infiltration_m3,external_m3,boundary_m3,stored_m3,residual_m3,max_m,flood_m2,mpi_crossing_m3\n";
        if (extended) {
            auto manifest = output(dest/"analysis.json");
            manifest << std::boolalpha << "{\"version\":" << (vial ? 4 : drain ? 3 : 2) << ",\"drainage\":" << bool(drain) << ",\"vectors\":" << vectors << ",\"transit\":" << transit
                     << ",\"temporal\":" << temporal << ",\"sources\":" << sources << ",\"region\":" << region
                     << ",\"source_cells\":[" << cells[0] << ',' << cells[1] << ',' << cells[2] << "]}\n";
        }
        if (vial) {
            road_frames=output(dest/"road-frames.csv");
            road_frames << "frame,road_m3,terrain_m3,to_road_m3,to_terrain_m3,length_m,segments,max_m\n";
        }
        if (sources) {
            source_frames = output(dest/"sources.csv");
            source_frames << "frame,source,initial_m3,rain_m3,loss_m3,boundary_m3,stored_m3,residual_m3,max_cell_error_bound_m3,drain_external_m3\n";
        }
    }
    int frame = 0, steps = 0;
    double previous_frame = 0;
    std::vector<double> local_field(vial?g.z.size():0), full_areas(vial && !rt.rank?z.size():0);
    if(vial) {
        std::copy_n(streets->area.begin(),local_field.size(),local_field.begin());
        rt.gather(local_field,full_areas,counts,offsets);
        if(!rt.rank) urban::Solver::binary(dest/"residual-area.f64",full_areas);
    }
    const auto snapshot = [&](double time, bool final) {
        const int index = frame++;
        double t = now();
        const auto b = vial?streets->ledger:solver->budget();
        const auto sums = rt.sum(std::array<double,5>{b.rain,b.infiltration,b.drain,b.boundary,
                                                       vial?streets->crossing:halos ? halos->crossing : 0.});
        if(vial) std::copy_n(streets->v.begin(),local_field.size(),local_field.begin());
        rt.gather(vial?local_field:g.volume, full, counts, offsets);
        const auto road= vial?streets->road_values():std::vector<double>{};
        const auto volumes=vial?streets->road_values(-1,true):std::vector<double>{};
        const auto exchanges=vial?rt.sum(std::array<double,2>{streets->tx,streets->rx}):std::array<double,2>{};
        consolidation += now()-t;
        if (rt.rank == 0) {
        t = now();
        double max = 0, stored = 0, flooded = 0;
        for (size_t i=0;i<full.size();++i) {
            const double v=full[i], ar=vial?full_areas[i]:a;
            if (!std::isfinite(v) || v < 0) throw std::runtime_error("invalid computed volume");
            stored += v;
            const double h=ar>0?v/ar:0;
            max = std::max(max,h);
            if (h >= .05) flooded += ar;
            if(vial) full[i]=h*a;
        }
        if(vial) {
            double length=0, mx=0; int count=0;
            for(int i=0;i<network->segments;++i) if(road[i]>=.05) {length+=network->roads[i].length; ++count;}
            for(double h:road) mx=std::max(mx,h);
            const double sv=std::accumulate(volumes.begin(),volumes.end(),0.);
            road_frames<<index<<','<<sv<<','<<stored<<','<<exchanges[0]<<','<<exchanges[1]<<','<<length<<','<<count<<','<<mx<<'\n';
            stored+=sv;
        }
        const double external = sums[2]+(drain && drain->external ? drain->captured : 0.);
        const double residual = initial_sum[0]+sums[0]-sums[1]-external-sums[3]-stored;
        if (std::abs(residual) > 1e-8*std::max(1.,initial_sum[0]+sums[0]))
            throw std::runtime_error("mass balance outside tolerance");
        if (!final) raster<float>(dest/("depth-"+std::to_string(index)+".f32"), full, z, a);
        else raster<double>(dest/"final.f64", full, z, a);
        frames << index << ',' << time << ',' << initial_sum[0] << ',' << sums[0] << ',' << sums[1]
               << ',' << external << ',' << sums[3] << ',' << stored << ',' << residual << ',' << max << ','
               << flooded << ',' << sums[4] << '\n';
        frames.flush();
        writing += now()-t;
        }
        const auto field = [&](const std::vector<double>& values, const std::string& name, double divisor = 1.) {
            double tick = now();
            rt.gather(values, full, counts, offsets);
            consolidation += now()-tick;
            if (rt.rank == 0) {
                tick = now();
                raster<float>(dest/(name+".f32"), full, z, divisor);
                writing += now()-tick;
            }
        };
        const std::string suffix = "-"+std::to_string(index);
        if (vectors) {
            const double span = time > previous_frame ? time-previous_frame : 1.;
            field(metrics.east, "east"+suffix, span);
            field(metrics.north, "north"+suffix, span);
            field(metrics.activity, "activity"+suffix, span);
            for (auto* x : {&metrics.east,&metrics.north,&metrics.activity}) std::fill(x->begin(),x->end(),0.);
        }
        if (source) for (int s=0; s<4; ++s) {
            const auto& v = source->volume[s];
            const auto totals = rt.sum(std::array<double,6>{source->initial[s],source->rain[s],source->loss[s],
                    source->boundary[s],std::accumulate(v.begin(),v.end(),0.),source->max_error});
            if (rt.rank == 0) {
                 const double external = drain && drain->external ? drain->components[s] : 0.;
                 const double residual = totals[0]+totals[1]-totals[2]-totals[3]-totals[4]-external;
                if (std::abs(residual) > 1e-8*std::max(1.,totals[0]+totals[1]))
                    throw std::runtime_error("global source balance outside tolerance");
                source_frames << index << ',' << s;
                for (int j=0; j<5; ++j) source_frames << ',' << totals[j];
                 source_frames << ',' << residual << ',' << totals[5] << ',' << external << '\n';
            }
            field(v,"source"+std::to_string(s)+suffix);
        }
        if(vial && sources) for(int s=0;s<4;++s) {
            double storage=0;
            for(size_t i=0;i<streets->source_v.size();++i) {
                const double v=streets->source_v[i][s]; storage+=v;
                if(i<local_field.size()) local_field[i]=v;
            }
            const auto sums_s=rt.sum(std::array<double,6>{streets->initial[s],streets->gross[s],streets->losses[s],
                            streets->escaped[s],storage,streets->max_source_error});
            if(!rt.rank) {
                const double res=sums_s[0]+sums_s[1]-sums_s[2]-sums_s[3]-sums_s[4];
                if(std::abs(res)>1e-8*std::max(1.,sums_s[0]+sums_s[1])) throw std::runtime_error("urban source balance outside tolerance");
                source_frames<<index<<','<<s;
                for(int i=0;i<5;++i) source_frames<<','<<sums_s[i];
                source_frames<<','<<res<<','<<sums_s[5]<<",0\n";
            }
            field(local_field,"source"+std::to_string(s)+suffix);
        }
        if (final && transit) field(metrics.transit,"transit");
        if (final && temporal) {
            field(metrics.peak,"peak"); field(metrics.peak_time,"peak-time");
            field(metrics.arrival,"arrival"); field(metrics.duration,"duration");
        }
        if(vial) streets->save(dest,index,final,time>previous_frame?time-previous_frame:1.,consolidation,writing);
        previous_frame = time;
    };

    count_flooded();
    if (save > 0) snapshot(0, false);
    std::vector<double> kernel_windows;
    double kernel_start = rt.phase_start();
    double time = 0;
    double anchor = 0;
    int segment_steps = 0;
    while (time < total_s) {
        const bool raining = time < rain_s;
        const double event = raining ? rain_s : total_s;
        const double limit = anchor+(segment_steps+1)*effective;
        const double epsilon = 16*std::numeric_limits<double>::epsilon()*std::max(1.,event);
        const bool at_event = limit >= event-epsilon;
        const double end = at_event ? event : limit;
        const double step = at_event ? std::min(effective, end-time) : effective;
        if (step > 0) {
            const double t = now();
            if(vial) streets->step(step,raining?rain:0.,loss,region,end,metrics);
            else solver->step(step, raining ? rain : 0., raining ? rain*loss : 0., 0., labels.empty()?nullptr:&labels,
                        region, &metrics, source.get(), time, drain.get());
            if(!vial) count_flooded();
            calculation += now()-t;
            ++steps;
        }
        time = end;
        if (at_event) { anchor = time; segment_steps = 0; }
        else ++segment_steps;
        if (time == total_s || (save > 0 && time + epsilon >= frame*save)) {
            kernel_windows.push_back(rt.phase_now()-kernel_start);
            snapshot(time, time == total_s);
            // Start together after rank 0 writes; otherwise writer latency leaks into the next halo.
            if (time != total_s) kernel_start = rt.phase_start();
        }
    }
    double communication = 0;
    std::vector<int> flooded_global(rt.rank == 0 ? flooded_by_step.size() : 0);
    if (!aoi.empty()) {
        const double t = now();
#ifdef CHACO_MPI
        MPI_Reduce(flooded_by_step.data(),flooded_global.data(),static_cast<int>(flooded_by_step.size()),MPI_INT,MPI_SUM,0,MPI_COMM_WORLD);
#else
        flooded_global = flooded_by_step;
#endif
        consolidation += now()-t;
    }
#ifdef CHACO_MPI
    if (halos) communication = static_cast<MpiHalos*>(halos.get())->communication-halo_preparation;
#endif
    if(vial) communication=streets->communication;
    std::array<char,128> host{};
    gethostname(host.data(), host.size()-1);
    std::array<char,768> report{};
    const auto* collector=vial?streets->collector.get():nullptr;
    const double drain_communication = drain ? drain->communication : collector ? collector->communication : 0.;
    const double indicator_comm = (vial?streets->indicator_reduce_s:0.)+(collector?collector->observation_comm_s:0.);
    const double intervention = drain ? drain->phase_s : collector ? collector->kernel : 0.;
    const int report_size=std::snprintf(report.data(), report.size(), "%d,%s,%d,%d,%d,%d,%d,%d,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.17g,%.9g,%.9g,%.9g,%.9g,%.17g",
                  rt.rank, host.data(), offsets[rt.rank]/cols, g.rows, cols, counts[rt.rank], actual_threads,
                  steps, load, preparation, std::max(0.,calculation-communication-intervention-indicator_comm), communication,
                  consolidation, writing, vial?streets->crossing:halos ? halos->crossing : 0., drain_communication,
                  vial?streets->flow_exchange_s:0., indicator_comm, std::max(0.,intervention-drain_communication),
                  drain?drain->crossing_m3:collector?collector->crossing_m3:0.);
    if(vial) std::snprintf(report.data()+report_size,report.size()-report_size,",%zu,%zu,%d\n",streets->road_ids.size(),streets->arcs.size(),streets->cross_arcs);
    else report[report_size]='\n';
    const auto reports = rt.reports(report);
    if(vial && streets->collector) streets->collector->save(rt,dest,sources);
    struct rusage usage{};
    const long rss = getrusage(RUSAGE_SELF,&usage)==0 ? usage.ru_maxrss : -1;
    // Keep affinity outside the fixed-size rank CSV records (large CPU sets can exceed them).
    std::array<char,8192> placement{};
    std::snprintf(placement.data(),placement.size(),"%d,%ld,%s\n",rt.rank,rss,binding.c_str());
    std::vector<char> placements(rt.rank==0 ? rt.size*placement.size() : 0);
#ifdef CHACO_MPI
    MPI_Gather(placement.data(),placement.size(),MPI_CHAR,placements.data(),placement.size(),MPI_CHAR,0,MPI_COMM_WORLD);
#else
    std::copy(placement.begin(),placement.end(),placements.begin());
#endif
    if (rt.rank == 0) {
        frames.close();
        if (sources) source_frames.close();
        if(vial) {
            road_frames.close();
            auto uf=output(dest/"urban.json");
            uf<<"{\"version\":1,\"segments\":"<<network->segments<<",\"controls\":"<<network->roads.size()
              <<",\"links\":"<<network->links.size()<<",\"requested_dt_s\":"<<dt<<",\"effective_dt_s\":"<<effective
              <<",\"stable_dt_s\":";
            if(std::isfinite(streets->stable)) uf<<streets->stable; else uf<<"null";
            uf<<",\"substeps\":"<<steps<<",\"simultaneous_m\":";
            if(temporal) uf<<streets->simultaneous; else uf<<"null";
            uf<<"}\n";
        }
        if (drain) drain->series.close();
        if (!flooded_global.empty()) {
            int domain = 0, interest = 0, outside = 0;
            for (size_t i=0;i<flooded_global.size();i+=2) {
                domain = std::max(domain,flooded_global[i]); interest = std::max(interest,flooded_global[i+1]);
                // Complement at the same step, before taking the temporal maximum.
                outside = std::max(outside,flooded_global[i]-flooded_global[i+1]);
            }
            auto stats = output(dest/"simultaneous.json");
            stats << "{\"domain_m2\":" << domain*a << ",\"aoi_m2\":" << interest*a << ",\"outside_m2\":" << outside*a << "}\n";
            stats.close();
        }
        auto file = output(dest/"ranks.csv");
        file << "rank,host,start_row,rows,cols,cells,threads,steps,load_s,prepare_s,compute_s,halo_s,gather_s,write_s,crossing_m3,drain_comm_s,flow_exchange_s,indicator_comm_s,intervention_compute_s,infrastructure_crossing_m3";
        if(vial) file<<",road_controls,directed_arcs,cross_rank_arcs";
        file<<'\n';
        for (int r=0; r<rt.size; ++r) file << reports.data()+r*report.size();
        file.close();
    }
    const double engine_elapsed = rt.phase_now()-engine_start;
    kernel_windows.push_back(engine_elapsed);
    const auto peaks = rt.maxima(kernel_windows);
    if (rt.rank==0) {
        auto timing = output(dest/"timing.csv");
        timing << "scope,kernel_s,engine_s,source,compiler,flags,breakdown_scope\n";
        timing << "windows-max-v1," << std::accumulate(peaks.begin(),peaks.end()-1,0.) << ',' << peaks.back() << ',';
#ifdef CHACO_SOURCE_REV
        timing << CHACO_SOURCE_REV << ',' << std::quoted(__VERSION__) << ',' << std::quoted(CHACO_BUILD_FLAGS);
#endif
        timing << ",rank-phases-v2\n";
        timing.close();
        auto placement_file = output(dest/"placement.csv");
        placement_file << "rank,rss_kib,affinity\n";
        for (int r=0;r<rt.size;++r) placement_file << placements.data()+r*placement.size();
        placement_file.close();
        auto done = output(dest/"complete");
        done << "ok\n";
        done.close();
    }
}

int main(int argc, char** argv) {
#ifdef CHACO_VARIANT_FLAGS
    if(argc==2 && std::string(argv[1])=="--build-info") {
        std::cout << CHACO_SOURCE_REV << '\n' << __VERSION__ << '\n' << CHACO_BUILD_FLAGS << '\n' << CHACO_VARIANT_FLAGS << '\n';
#ifdef _OPENMP
        std::cout << _OPENMP;
#endif
        std::cout << '\n';
#ifdef CHACO_MPI
        std::cout << OMPI_MAJOR_VERSION << '.' << OMPI_MINOR_VERSION << '.' << OMPI_RELEASE_VERSION;
#endif
        std::cout << '\n';
        return 0;
    }
#endif
    Runtime rt(argc, argv);
    try { simulate(rt, argc, argv); }
    catch (const std::exception& ex) {
        std::cerr << "rank " << rt.rank << ": " << ex.what() << '\n';
#ifdef CHACO_MPI
        MPI_Abort(MPI_COMM_WORLD, 1);
#endif
        return 1;
    }
}
