#pragma once

namespace urban {
// Included after Runtime, Network and the executable's file helpers.
struct Stormwater {
    struct Inlet { int gid; double q, activation; };
    struct Group { int local; std::vector<int> indices; double demand{}; };
    std::vector<Inlet> inlets;
    std::vector<Group> groups;
    std::vector<double> captured, demand;
    std::vector<std::array<double,5>> packets;
    double capacity{}, spent{}, elapsed{}, communication{}, deposit{}, kernel{};
    int receptor_gid{}, receptor=-1, receiver_rank{};
    std::array<double,4> captured_sources{}, deposited_sources{};
    std::vector<int> protected_local, receiver_local;
    std::array<double,2> maxima{};

    template<class Solver>
    Stormwater(const Runtime& rt,const fs::path& path,const Solver& s,const std::vector<int>& starts) {
        std::vector<int> protected_ids, receiver_ids;
        if (!rt.rank) {
            std::ifstream f(path); std::string magic; int size;
            if (!(f>>magic>>receptor_gid>>capacity>>size) || magic!="CHACO-STORMWATER-1" ||
                receptor_gid<0 || receptor_gid>=s.cells || !(capacity>=0 && capacity<=1000) || size<1 || size>64)
                throw std::invalid_argument("invalid stormwater collector header");
            inlets.resize(size);
            for(auto& x:inlets) if(!(f>>x.gid>>x.q>>x.activation) || x.gid<s.cells || x.gid>=s.cells+s.nr ||
                !(x.q>=0 && x.q<=1000) || !(x.activation>=0 && x.activation<=10))
                throw std::invalid_argument("invalid stormwater inlet");
            if(f>>magic) {
                int n,m;
                if(magic!="SCOPES" || !(f>>n>>m) || n<0 || n>s.nr || m<0 || m>10000)
                    throw std::invalid_argument("invalid stormwater scopes");
                protected_ids.resize(n); receiver_ids.resize(m);
                for(int& i:protected_ids) if(!(f>>i) || i<s.cells || i>=s.cells+s.nr)
                    throw std::invalid_argument("invalid protected road");
                for(int& i:receiver_ids) if(!(f>>i) || i<0 || i>=s.cells)
                    throw std::invalid_argument("invalid receiving neighbourhood");
                if(f>>magic) throw std::invalid_argument("trailing stormwater data");
            }
        }
#ifdef CHACO_MPI
        MPI_Bcast(&receptor_gid,1,MPI_INT,0,MPI_COMM_WORLD);
        MPI_Bcast(&capacity,1,MPI_DOUBLE,0,MPI_COMM_WORLD);
#endif
        Network::distribute(rt,inlets);
        Network::distribute(rt,protected_ids); Network::distribute(rt,receiver_ids);
        auto own=[&](std::vector<int>& gids,std::vector<int>& indices) {
            std::sort(gids.begin(),gids.end());
            for(auto j=gids.begin(),end=std::unique(gids.begin(),gids.end());j!=end;++j) {
                int i=s.local(*j);
                if(i>=0 && i<s.n && s.area[i]>0) indices.push_back(i);
            }
        };
        own(protected_ids,protected_local); own(receiver_ids,receiver_local);
        receiver_rank=static_cast<int>(std::upper_bound(starts.begin(),starts.end(),receptor_gid)-starts.begin())-1;
        if(receiver_rank==rt.rank) {
            receptor=s.local(receptor_gid);
            if(receptor<0 || receptor>=s.nc || s.area[receptor]<=0 || !std::isfinite(s.z[receptor]))
                throw std::invalid_argument("stormwater receiver must have valid residual area");
        }
        std::map<int,std::vector<int>> local_inlets;
        for(size_t j=0;j<inlets.size();++j) {
            const int i=s.local(inlets[j].gid);
            if(i>=s.nc && i<s.n) local_inlets[i].push_back(j);
        }
        for(auto& [i,indices]:local_inlets) groups.push_back({i,std::move(indices)});
        captured.resize(inlets.size()); demand.resize(inlets.size()); packets.resize(groups.size());
        observe(rt,s.area,s.length,s.v);
        communication=0;
    }

    void observe(const Runtime& rt,const std::vector<double>& area,const std::vector<double>& length,
                 const std::vector<double>& state) {
        (void)rt;
        std::array<double,2> a{};
        for(int i:protected_local) if(state[i]/area[i]>=.05) a[0]+=length[i];
        for(int i:receiver_local) if(state[i]/area[i]>=.05) a[1]+=area[i];
#ifdef CHACO_MPI
        if(rt.size>1) {
            const double t=now(); MPI_Reduce(rt.rank==0?MPI_IN_PLACE:a.data(),a.data(),2,MPI_DOUBLE,MPI_SUM,0,MPI_COMM_WORLD); observation_comm_s+=now()-t;
        }
#endif
        if(!rt.rank) for(size_t i=0;i<a.size();++i) maxima[i]=std::max(maxima[i],a[i]);
    }

    double observation_comm_s{}, crossing_m3{};
    void apply(const Runtime& rt,double dt,const std::vector<double>& area,std::vector<double>& next,
               std::vector<std::array<double,4>>& source) {
        (void)rt;
        const double started=now(); elapsed+=dt;
        const bool track=!source.empty();
        double total=0;
#ifdef _OPENMP
#pragma omp parallel for schedule(static) if(groups.size()>=4) reduction(+:total)
#endif
        for(size_t j=0;j<groups.size();++j) {
            auto& g=groups[j]; const double v=next[g.local]; double sum=0;
            for(int k:g.indices) {
                // Activation threshold only: no retained film is imposed.
                demand[k]=(v/area[g.local]>=inlets[k].activation)?std::min(v,inlets[k].q*dt):0.;
                sum+=demand[k];
            }
            g.demand=std::min(v,sum); total+=g.demand;
            if(sum>v) for(int k:g.indices) demand[k]*=v/sum;
        }
#ifdef CHACO_MPI
        if(rt.size>1) {
            const double t=now(); MPI_Allreduce(MPI_IN_PLACE,&total,1,MPI_DOUBLE,MPI_SUM,MPI_COMM_WORLD); communication+=now()-t;
        }
#endif
        if(total>0 && capacity>0) {
            const double share=std::min(1.,capacity*dt/total);
#ifdef _OPENMP
#pragma omp parallel for schedule(static) if(groups.size()>=4)
#endif
            for(size_t j=0;j<groups.size();++j) {
                const auto& g=groups[j]; const int i=g.local;
                const double v=next[i]; double left=g.demand*share,taken=0;
                for(int k:g.indices) {const double d=std::min(left,demand[k]*share); left-=d; captured[k]+=d; taken+=d;}
                auto& p=packets[j]; p={taken,0,0,0,0};
                if(taken>0) {
                    if(track) for(int k=0;k<4;++k) {
                        p[k+1]=source[i][k]*(taken/v); source[i][k]-=p[k+1];
                    }
                    next[i]=std::max(0.,v-taken);
                }
            }
            std::array<double,5> pkg{}, incoming{};
            for(const auto& p:packets) for(size_t k=0;k<p.size();++k) pkg[k]+=p[k];
            if(track) for(int k=0;k<4;++k) captured_sources[k]+=pkg[k+1];
#ifdef CHACO_MPI
            if(rt.size>1) {
                const double t=now(); MPI_Reduce(pkg.data(),incoming.data(),5,MPI_DOUBLE,MPI_SUM,receiver_rank,MPI_COMM_WORLD); communication+=now()-t;
            } else
#endif
                incoming=pkg;
            spent+=pkg[0];
            if(rt.rank!=receiver_rank) crossing_m3+=pkg[0];
            if(receptor>=0) {
                deposit+=incoming[0]; next[receptor]+=incoming[0];
                if(track) for(int k=0;k<4;++k) {
                    source[receptor][k]+=incoming[k+1]; deposited_sources[k]+=incoming[k+1];
                }
            }
        }
        kernel+=now()-started;
    }

    void save(const Runtime& rt,const fs::path& out,bool sources) const {
        auto volume=captured;
        std::array<double,10> t={spent,deposit,deposited_sources[0],deposited_sources[1],deposited_sources[2],deposited_sources[3],
            captured_sources[0],captured_sources[1],captured_sources[2],captured_sources[3]};
        double time=kernel,comm=communication;
#ifdef CHACO_MPI
        MPI_Allreduce(MPI_IN_PLACE,volume.data(),static_cast<int>(volume.size()),MPI_DOUBLE,MPI_SUM,MPI_COMM_WORLD);
        MPI_Allreduce(MPI_IN_PLACE,t.data(),static_cast<int>(t.size()),MPI_DOUBLE,MPI_SUM,MPI_COMM_WORLD);
        MPI_Allreduce(MPI_IN_PLACE,&time,1,MPI_DOUBLE,MPI_MAX,MPI_COMM_WORLD);
        MPI_Allreduce(MPI_IN_PLACE,&comm,1,MPI_DOUBLE,MPI_MAX,MPI_COMM_WORLD);
#endif
        if(rt.rank) return;
        auto f=output(out/"stormwater.json");
        f<<"{\"schema\":\"CHACO-STORMWATER-1\",\"receiver_gid\":"<<receptor_gid<<",\"receiver_rank\":"<<receiver_rank
         <<",\"captured_m3\":"<<t[0]<<",\"deposited_m3\":"<<t[1]<<",\"residual_m3\":"<<t[0]-t[1]
         <<",\"unused_capacity_m3\":"<<std::max(0.,capacity*elapsed-t[0])
         <<",\"utilization\":"<<(capacity>0 && elapsed>0?t[0]/(capacity*elapsed):0.)
         <<",\"protected_simultaneous_m\":"<<maxima[0]<<",\"receiver_simultaneous_m2\":"<<maxima[1]
         <<",\"timing_scope\":\"collector-apply-v2\",\"max_rank_phase_s\":"<<time<<",\"max_rank_comm_s\":"<<comm<<",\"captured_by_source_m3\":";
        if(sources) {
            f<<'['<<t[6]<<','<<t[7]<<','<<t[8]<<','<<t[9]<<']'
             <<",\"deposited_by_source_m3\":["<<t[2]<<','<<t[3]<<','<<t[4]<<','<<t[5]<<']'
             <<",\"transfer_residual_by_source_m3\":["<<t[6]-t[2]<<','<<t[7]-t[3]<<','<<t[8]-t[4]<<','<<t[9]-t[5]<<']';
        } else f<<"null";
        f<<",\"inlets\":[";
        for(size_t j=0;j<volume.size();++j) {
            if(j) f<<',';
            f<<"{\"gid\":"<<inlets[j].gid<<",\"captured_m3\":"<<volume[j]<<'}';
        }
        f<<"]}\n";
    }
};
}
