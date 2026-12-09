#include "runoff.hpp"
#include <fstream>
#include <iomanip>
#include <iostream>
#include <string>

using namespace chaco;
void require(bool condition, const std::string& msg) {
    if (!condition) throw std::runtime_error(msg);
}
bool near(double a, double b) { return std::abs(a-b) <= 1e-10*std::max({1., std::abs(a), std::abs(b)}); }

void report(const std::string& name, const Grid& g, const Solver& s, double initial) {
    const auto b = s.budget();
    const double final = g.total(), expected = initial+b.rain;
    const double accounted = final+b.infiltration+b.drain+b.boundary;
    require(near(expected, accounted), name+": mass balance");
    require(std::all_of(g.volume.begin(), g.volume.end(), [](double v) { return std::isfinite(v) && v>=0; }),
            name+": negative or nonfinite volume");
    std::cout << name << ',' << initial << ',' << b.rain << ',' << final << ',' << b.infiltration << ','
              << b.drain << ',' << b.boundary << ',' << expected-accounted << "\n";
}

int main(int argc, char** argv) try {
    std::cout << std::setprecision(16) << "case,initial_m3,rain_m3,final_m3,infiltration_m3,drain_m3,boundary_m3,residual_m3\n";
    if (argc == 2) {
        std::ifstream file(argv[1]);
        int rows, cols, steps;
        double dx, k, dt, rain;
        require(bool(file >> rows >> cols >> dx >> k >> dt >> steps >> rain) && steps>0, "invalid terrain header");
        Grid g(rows, cols, dx, k);
        for (auto& z : g.z) {
            require(bool(file >> z) && std::isfinite(z), "invalid terrain sample");
            if (z == -9999.) z = NAN;
        }
        file >> std::ws;
        require(file.eof(), "extra terrain samples");
        Solver s(g);
        for (int i=0; i<steps; ++i) s.step(dt, rain);
        report("real_terrain_hypothetical_rain", g, s, 0);
        return 0;
    }
    require(argc == 1, "usage: validate [terrain.txt]");
    {
        Grid g(3,4,10,1); Solver s(g);
        s.step(1); require(g.total()==0, "spontaneous water"); report("flat_dry",g,s,0);
    }
    {
        Grid g(3,4,10,1); Solver s(g);
        for (int i=0; i<10; ++i) s.step(2,0.001);
        for (double v : g.volume) require(near(v,2), "uniform depth");
        report("flat_uniform_rain",g,s,0);
    }
    {
        Grid g(1,3,10,1); g.z={3,2,1}; g.volume={5,0,0}; Solver s(g);
        s.step(2); require(near(g.volume[0],2.9) && near(g.volume[1],2.1) && g.volume[2]==0, "slope transfer");
        report("slope",g,s,5);
    }
    {
        Grid g(3,3,10,1); std::fill(g.z.begin(),g.z.end(),1); g.z[4]=0; Solver s(g);
        for (int i=0; i<5; ++i) s.step(1,0.001);
        require(g.volume[4] > 0.5 && g.volume[4] > g.volume[1], "depression"); report("depression",g,s,0);
    }
    {
        Grid g(1,3,10,1); g.z={3,2,1}; g.volume={100,200,300}; Solver s(g);
        s.step(20); require(g.volume==std::vector<double>({100,200,300}), "lake at rest"); report("level_surface",g,s,600);
    }
    {
        Grid g(1,4,10,1); g.z={100,0,NAN,-10}; g.volume={1e-10,0,0,0}; Solver s(g);
        s.step(25); require(g.volume[1] > 0 && g.volume[2]==0 && g.volume[3]==0, "dry or NoData");
        report("dry_front_nodata",g,s,1e-10);
    }
    {
        Grid g(1,1,10,1); g.volume={3}; Solver s(g);
        s.step(2,0.001,0.002,0.3);
        const auto b=s.budget(); require(near(b.infiltration,0.4) && near(b.drain,0.6) && near(g.total(),2.2), "sinks");
        s.step(2,0,0.5,1); require(g.total()==0 && near(s.budget().drain,0.6), "cap losses");
        report("infiltration_drain",g,s,3);
    }
    {
        Grid g(1,1,10,1); g.volume={10}; g.stage[1]=-2; Solver s(g);
        s.step(5); require(near(s.budget().boundary,0.5), "open boundary");
        g.stage[1]=10; s.step(5); require(near(g.total(),9.5), "no reverse inflow");
        report("open_boundary",g,s,10);
    }
    {
        Grid g(2,2,10,1); Solver s(g); bool rejected=false;
        try { s.step(25.01); } catch (const std::invalid_argument&) { rejected=true; }
        require(rejected, "unstable step accepted");
        report("reject_unstable_step",g,s,0);
    }
    {
        Grid g(1,3,1,1); g.z={2,1,0}; g.volume={.1,.1,.1}; Solver s(g);
        Indicators m(g,true,true,true);
        s.step(.25,0,0,0,nullptr,-1,&m);
        require(near(m.east[1],.1) && near(m.activity[1],.1) && near(m.transit[1],.1), "throughflow direction");
        require(near(m.north[1],0) && near(g.volume[1],.1), "throughflow storage");
        s.step(.25,0,0,0,nullptr,-1,&m,nullptr,.25);
        require(near(m.transit[1],.15) && near(g.volume[1],0), "event transit");
    }
    {
        Grid g(1,3,1,1); g.z={1,0,1}; g.volume={.1,.1,.1}; Solver s(g);
        Indicators m(g,true,true,true);
        s.step(.25,0,0,0,nullptr,-1,&m);
        require(near(m.east[1],0) && near(m.activity[1],.1) && near(m.peak[1],.3), "opposing faces in a depression");
        s.step(.25,0,0,0,nullptr,-1,&m,nullptr,.25);
        require(near(m.transit[1],.1) && near(g.volume[1],.3), "stable depression has storage without circulation");
    }
    {
        Grid g(1,2,1,1); g.volume={.001,.001}; Solver s(g);
        const std::vector<unsigned char> labels{0,1};
        Sources src(g,false);
        s.step(.25,.001,0,0,&labels,0,nullptr,&src);
        require(near(src.volume[0][0],.0002375) && near(src.volume[0][1],.0000125), "two-source proportional transfer");
        require(near(src.volume[3][1],.00105) && near(src.rain[1],0), "initial water and rain mask");
        g.free_exit[1]=true;
        s.step(.25,.001,.0002,0,&labels,1,nullptr,&src,.25);
        require(near(src.rain[1],.00025) && near(src.loss[1],.00005) && src.boundary[0]>0 && src.boundary[1]>0,
                "successive mixing and source-specific open boundary");
        for (int i=0; i<4; ++i)
            require(near(src.initial[i]+src.rain[i]-src.loss[i]-src.boundary[i],
                         std::accumulate(src.volume[i].begin(),src.volume[i].end(),0.)), "source conservation");
    }
    {
        Grid g(1,2,1,1); g.z={0,NAN}; g.volume={.04,0}; Solver s(g);
        Indicators m(g,true,true,true);
        // An imposed test pulse rises .04→.06, retreats to .04, then repeats.
        for (int i=0; i<4; ++i) s.step(.25,i%2 ? 0 : .08,0,i%2 ? .08 : 0,nullptr,-1,&m,nullptr,i*.25);
        require(near(m.peak[0],.06) && near(m.peak_time[0],.25) && near(m.arrival[0],.25), "peak and first arrival");
        require(near(m.duration[0],.5) && std::isnan(m.arrival[1]) && near(m.transit[0],0), "intermittent duration");
    }
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
