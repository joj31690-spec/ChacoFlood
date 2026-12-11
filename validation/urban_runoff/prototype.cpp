// Standalone C++17 experimental finite volumes. No production-engine dependencies.
#include <algorithm>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <numeric>
#include <stdexcept>
#include <string>
#include <vector>

struct Control { std::string id; double area, z, v; bool street; };
struct Edge { std::size_t a, b; double k; };
struct Wet { double peak{}, arrival{-1}, duration{}; };
struct Run {
    std::vector<Control> c;
    std::vector<Edge> e;
    std::vector<Wet> wet;
    double initial{}, rain{}, loss{}, in{}, out{}, moved{}, bound{}, limit{}, max_error{};
    std::size_t steps{}, limited{};
    double volume() const {
        return std::accumulate(c.begin(), c.end(), 0., [](double sum, const Control& x) { return sum+x.v; });
    }
    double residue() const { return initial+rain-loss+in-out-volume(); }
    double h(std::size_t i) const { return c.at(i).v/c.at(i).area; }
};

void check(bool ok, const char* msg) { if (!ok) throw std::runtime_error(msg); }
bool close(double a, double b, double eps=1e-10) { return std::abs(a-b) <= eps; }

Run solve(std::vector<Control> controls, std::vector<Edge> edges, double time, double dt,
          double intensity=0, double rain_time=0, double loss_fraction=0, bool guard=true,
          double inlet=0, double outlet=0) {
    Run r;
    r.c = std::move(controls); r.e = std::move(edges);
    auto& c = r.c; const auto& e = r.e;
    check(!c.empty() && time>0 && dt>0 && intensity>=0 && rain_time>=0 && loss_fraction>=0 && loss_fraction<=1,
          "invalid forcing");
    std::vector<double> sum_k(c.size()), want(c.size()), scale(c.size()), left(c.size()), gain(c.size()), f(e.size());
    for (const auto& x : c) check(x.area>0 && std::isfinite(x.area) && std::isfinite(x.z) && x.v>=0 && std::isfinite(x.v), "invalid control");
    for (const auto& q : e) {
        check(q.a<c.size() && q.b<c.size() && q.a!=q.b && q.k>0 && std::isfinite(q.k), "invalid edge");
        sum_k[q.a]+=q.k; sum_k[q.b]+=q.k;
    }
    constexpr double threshold=.05;
    r.initial = r.volume(); r.bound = std::numeric_limits<double>::infinity();
    r.wet.resize(c.size());
    for (std::size_t i=0;i<c.size();++i) {
        if (sum_k[i]>0) r.bound=std::min(r.bound,c[i].area/sum_k[i]);
        r.wet[i].peak=r.h(i);
        if (r.h(i)>=threshold) r.wet[i].arrival=0;
    }
    r.limit=guard?std::min(dt,.8*r.bound):dt;
    check(r.limit>0 && std::isfinite(r.limit), "invalid dt");
    for (double t=0;t<time;) {
        const double event = t<rain_time?std::min(time,rain_time):time;
        const double end = event-t <= r.limit*(1+1e-12)?event:t+r.limit;
        const double d = end-t;
        check(d>0,"dt did not advance");
        for (std::size_t i=0;i<c.size();++i) {
            const double gross = t<rain_time?intensity*d*c[i].area:0;
            const double loss = loss_fraction*gross;
            r.rain+=gross; r.loss+=loss;
            left[i]=c[i].v+gross-loss;
        }
        const double entering = inlet*d, leaving = std::min(left.back(),outlet*d);
        left.front()+=entering; left.back()-=leaving;
        r.in+=entering; r.out+=leaving;
        std::fill(want.begin(),want.end(),0.);
        std::fill(gain.begin(),gain.end(),0.);
        for (std::size_t j=0;j<e.size();++j) {
            const auto& q=e[j];
            f[j]=d*q.k*((c[q.a].z-c[q.b].z)+(left[q.a]/c[q.a].area-left[q.b]/c[q.b].area));
            want[f[j]>=0?q.a:q.b]+=std::abs(f[j]);
        }
        for (std::size_t i=0;i<c.size();++i) {
            scale[i]=want[i]>left[i]?left[i]/want[i]:1.;
            if (left[i]>0 && scale[i]<1.) ++r.limited;
        }
        for (std::size_t j=0;j<e.size();++j) {
            const auto& q=e[j];
            const auto a=f[j]>=0?q.a:q.b, b=f[j]>=0?q.b:q.a;
            const double sent=std::min(left[a],std::abs(f[j])*scale[a]);
            left[a]-=sent; gain[b]+=sent; r.moved+=sent;
        }
        for (std::size_t i=0;i<c.size();++i) {
            const double old=r.h(i);
            c[i].v=left[i]+gain[i];
            check(c[i].v>=0 && std::isfinite(c[i].v),"invalid volume");
            const double h=r.h(i);
            auto& w=r.wet[i];
            w.peak=std::max(w.peak,h);
            if (old>=threshold && h>=threshold) w.duration+=d;
            else if ((old>=threshold)!=(h>=threshold)) {
                const double crossing=std::clamp((threshold-old)/(h-old),0.,1.);
                w.duration+=d*(old>=threshold?crossing:1-crossing);
                if (w.arrival<0 && h>=threshold) w.arrival=t+d*crossing;
            }
        }
        r.max_error=std::max(r.max_error,std::abs(r.residue()));
        check(std::abs(r.residue())<=1e-9*std::max(1.,r.initial+r.rain+r.in),"mass balance failed");
        ++r.steps; t=end;
    }
    return r;
}

// FS: one CSV row per run and one per control; metrics retain full precision.
struct Output {
    std::ofstream balance, depths;
    explicit Output(const std::string& prefix):balance(prefix+"_balance.csv"),depths(prefix+"_depths.csv") {
        check(bool(balance)&&bool(depths),"cannot open output");
        balance<<std::setprecision(16)<<"case,time_s,rain_s,rain_mm_h,loss_fraction,requested_dt_s,used_dt_cap_s,monotone_bound_s,steps,wet_donor_limits,initial_m3,rain_m3,loss_m3,external_in_m3,external_out_m3,final_m3,residual_m3,max_abs_residual_m3,internal_moved_m3,max_street_peak_m,max_street_final_m\n";
        depths<<std::setprecision(16)<<"case,id,street,area_m2,z_m,final_m3,final_depth_m,peak_m,arrival_5cm_s,duration_5cm_s\n";
    }
    void save(const std::string& label,const Run& r,double dt,double time=1,double rs=0,double mm=0,double ls=0) {
        double peak=0, final=0;
        for (std::size_t i=0;i<r.c.size();++i) {
            const auto& x=r.c[i]; const auto& w=r.wet[i];
            if (x.street) { peak=std::max(peak,w.peak); final=std::max(final,r.h(i)); }
            depths<<label<<','<<x.id<<','<<x.street<<','<<x.area<<','<<x.z<<','<<x.v<<','<<r.h(i)<<','<<w.peak<<',';
            if (w.arrival>=0) depths<<w.arrival;
            depths<<','<<w.duration<<'\n';
        }
        balance<<label<<','<<time<<','<<rs<<','<<mm<<','<<ls<<','<<dt<<','<<r.limit<<',';
        if (std::isfinite(r.bound)) balance<<r.bound;
        balance<<','<<r.steps<<','<<r.limited<<','<<r.initial<<','<<r.rain<<','<<r.loss<<','<<r.in<<','<<r.out<<','
               <<r.volume()<<','<<r.residue()<<','<<r.max_error<<','<<r.moved<<','<<peak<<','<<final<<'\n';
    }
};

void tests(Output& o) {
    auto down=solve({{"a",10,2,5,1},{"b",10,1,0,1},{"c",10,0,0,1}},{{0,1,1},{1,2,1}},1,1);
    check(close(down.c[0].v,3.5)&&close(down.c[1].v,1.5)&&close(down.c[2].v,0),"01 descending"); o.save("01_down",down,1);
    auto pit=solve({{"a",10,1,2,1},{"b",10,0,0,1},{"c",10,1,2,1}},{{0,1,1},{1,2,1}},1,1);
    check(close(pit.c[1].v,2.4),"02 depression"); o.save("02_pit",pit,1);
    auto fork=solve({{"a",10,1,3,1},{"j",5,.5,1,0},{"b",10,1,5,1},{"c",10,0,0,1}},{{0,1,1},{1,2,1},{1,3,1}},1,1);
    check(close(fork.c[0].v,2.4)&&close(fork.c[2].v,4.2)&&close(fork.c[3].v,.7)&&close(fork.c[1].v,1.7),"03 junction"); o.save("03_fork",fork,1);
    auto closed=solve({{"a",10,.15,4,1},{"dead_end",2,0,0,1}},{{0,1,1}},1,1);
    auto reverse=solve({{"a",10,.15,0,1},{"dead_end",2,0,2,1}},{{0,1,1}},1,1);
    check(closed.c[1].v>0&&close(reverse.c[0].v,.85),"04 dead end/reverse"); o.save("04_fill",closed,1); o.save("04_reverse",reverse,1);
    auto separated=solve({{"street_a",10,1,5,1},{"building",20,.5,0,0},{"street_b",10,0,0,1}},{},1,1);
    check(separated.moved==0&&close(separated.c[2].v,0),"05 no direct edge across building"); o.save("05_separated",separated,1);
    auto widths=solve({{"narrow",20,0,4,1},{"wide",40,0,4,1}},{},1,1);
    check(close(widths.h(0),.2)&&close(widths.h(1),.1),"06 width"); o.save("06_width",widths,1);
    auto coupled=solve({{"residual",800,1,4,0},{"street",100,0,0,1}},{{0,1,1}},1,1);
    check(close(coupled.c[0].v,2.995)&&close(coupled.c[1].v,1.005),"07 terrain-street exchange"); o.save("07_coupled",coupled,1);
    auto rain=solve({{"residual",720,1,0,0},{"street",180,1,0,1}},{{0,1,1}},60,15,60/3600000.,60,.2);
    check(close(rain.rain,.9)&&close(rain.loss,.18)&&close(rain.volume(),.72)&&close(rain.h(0),rain.h(1)),"08 one rainfall per cell"); o.save("08_rain",rain,15,60,60,60,.2);
    auto rest=solve({{"a",100,.5,50,1},{"b",30,.75,7.5,1},{"c",20,1,0,1}},{{0,1,1},{1,2,1}},10,1);
    check(rest.moved<=1e-12,"09 lake at rest"); o.save("09_rest",rest,1,10);
    auto temporal=[](double d,double t) { return solve({{"a",1,0,1,1},{"b",1,0,0,1}},{{0,1,1}},t,d,0,0,0,false); };
    double previous=1.;
    for (double dt : {.25,.125,.0625,.03125}) {
        auto r=temporal(dt,1.5);
        const double error=std::abs(r.h(0)-(.5+.5*std::exp(-3.)));
        check(error<previous,"10 no convergence"); previous=error;
        o.save("10_dt_"+std::to_string(dt),r,dt,1.5);
    }
    auto unstable=temporal(1.5,3.);
    check(close(unstable.h(0),1)&&unstable.limited==2,"10 positive but oscillatory"); o.save("10_unstable",unstable,1.5,3);
    auto external=solve({{"a",10,1,1,1}},{},1,1,0,0,0,true,.6,.2);
    check(close(external.in,.6)&&close(external.out,.2)&&close(external.volume(),1.4),"external bookkeeping"); o.save("extra_external",external,1);
}

void pilot(Output& o,const std::string& dir) {
    for (const std::string label : {"base","narrow","wide"}) {
        std::ifstream f(dir+"/pilot_"+label+".txt");
        std::size_t n{},m{}; check(bool(f>>n>>m)&&n>0&&m>0,"invalid pilot header");
        std::vector<Control> c(n);
        std::vector<Edge> e(m);
        for (auto& x : c) check(bool(f>>x.id>>x.area>>x.z>>x.street),"bad pilot control");
        for (auto& x : e) {
            std::string type; check(bool(f>>x.a>>x.b>>x.k>>type),"bad pilot edge");
            check(type=="road"||type=="exchange","bad pilot edge type");
            x.k*=type=="road"?.5:2.; // experimental mobility [m²/s] for dimensionless factors
        }
        for (double dt : (label=="base"?std::vector<double>{15,1,.25,.125}:std::vector<double>{.125})) {
            auto r=solve(c,e,900,dt,30/3600000.,600,.2);
            o.save("pilot_"+label+"_dt_"+std::to_string(dt),r,dt,900,600,30,.2);
        }
    }
}

int main(int argc,char** argv) {
    try {
        check(argc==2||argc==3,"usage: prototype OUTPUT_PREFIX [PILOT_DIR]");
        Output o(argv[1]); tests(o); if (argc==3) pilot(o,argv[2]);
        check(bool(o.balance.flush())&&bool(o.depths.flush()),"output write failed");
        std::cout<<"10 synthetic cases (plus external ledger) passed"<<(argc==3?"; 6 pilot runs completed":"")<<'\n';
    } catch (const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; }
}
