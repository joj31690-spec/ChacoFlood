#pragma once

// Included after the executable's Runtime and file helpers. The territorial
// Solver is independent of this code.
namespace urban {
struct Road { int cell; double z, bilinear, length; };
struct Link { int a,b; double factor; };
struct Contact { int road,cell; double area; int blocked; };
struct Network {
    int segments{};
    std::vector<Road> roads;
    std::vector<Link> links, faces;
    std::vector<Contact> contacts;
    template<class T> static void distribute(const Runtime& rt,std::vector<T>& a) {
        (void)rt;
#ifdef CHACO_MPI
        int n=static_cast<int>(a.size());
        MPI_Bcast(&n,1,MPI_INT,0,MPI_COMM_WORLD);
        a.resize(n);
        MPI_Bcast(a.data(),n*static_cast<int>(sizeof(T)),MPI_BYTE,0,MPI_COMM_WORLD);
#else
        (void)rt; (void)a;
#endif
    }
    Network(const Runtime& rt,const fs::path& p,int rows,int cols) {
        if (!rt.rank) {
            std::ifstream f(p); std::string magic;
            int m,nl,nc,nf,r,c;
            if (!(f>>magic>>segments>>m>>nl>>nc>>nf>>r>>c) || magic!="CHACO-URBAN-1" || r!=rows || c!=cols ||
                segments<1 || m<segments || m>100000 || nl<0 || nc<0 || nf<0 || nl>1000000 || nc>1000000 || nf>1000000)
                throw std::runtime_error("invalid urban network header or grid");
            roads.resize(m); links.resize(nl); contacts.resize(nc); faces.resize(nf);
            for (auto& x:roads) if (!(f>>x.cell>>x.z>>x.bilinear>>x.length) || x.cell<0 || x.cell>=r*c ||
                    !std::isfinite(x.z) || !std::isfinite(x.bilinear) || x.length<0 || !std::isfinite(x.length))
                throw std::runtime_error("invalid road control");
            for (auto& e:links) if (!(f>>e.a>>e.b>>e.factor) || e.a<0 || e.b<0 || e.a>=m || e.b>=m || e.a==e.b || !(e.factor>0) || !std::isfinite(e.factor))
                throw std::runtime_error("invalid road link");
            for (auto& e:contacts) if (!(f>>e.road>>e.cell>>e.area>>e.blocked) || e.road<0 || e.road>=m || e.cell<0 || e.cell>=r*c || !(e.area>0) || !std::isfinite(e.area) || (e.blocked!=0 && e.blocked!=1))
                throw std::runtime_error("invalid road fragment");
            for (auto& e:faces) if (!(f>>e.a>>e.b>>e.factor) || e.a<0 || e.b>=r*c ||
                !(e.b-e.a==c || (e.b-e.a==1 && e.a/c==e.b/c)) || !(e.factor>=0 && e.factor<=1))
                throw std::runtime_error("invalid residual face");
            if (f>>magic) throw std::runtime_error("unexpected urban input data");
            // The hydraulic topology is a simple graph. Check the complete
            // contract on rank 0, before distribution or filtering by area.
            auto unique_pairs=[](const auto& edges,auto key,const char* kind) {
                std::set<std::pair<int,int>> seen;
                for(const auto& e:edges) {
                    const auto pair=key(e);
                    if(!seen.insert(pair).second)
                        throw std::runtime_error(std::string("duplicate urban ")+kind+" ("+
                            std::to_string(pair.first)+", "+std::to_string(pair.second)+")");
                }
            };
            const auto unordered_pair=[](const Link& e) { return std::minmax(e.a,e.b); };
            unique_pairs(links,unordered_pair,"road link");
            unique_pairs(faces,unordered_pair,"residual face");
            unique_pairs(contacts,[](const Contact& e) { return std::make_pair(e.road,e.cell); },"road contact");
        }
#ifdef CHACO_MPI
        MPI_Bcast(&segments,1,MPI_INT,0,MPI_COMM_WORLD);
#endif
        distribute(rt,roads); distribute(rt,links); distribute(rt,contacts); distribute(rt,faces);
    }
};

}  // namespace urban
#include "stormwater.hpp"
namespace urban {

struct Arc { int to,reverse,edge,face; double k; };
struct Peer {
    std::vector<int> send_nodes, recv_nodes, send_arcs, recv_arcs;
    std::vector<double> send,recv;
};
struct Solver {
    using C = std::array<double,4>;
    const Runtime& rt;
    int cells, nc, first, n, all, width, nr, ne;
    bool sources, vectors, temporal;
    double a, stable=INFINITY, communication{}, crossing{}, tx{}, rx{}, simultaneous{};
    double flow_exchange_s{}, indicator_reduce_s{};
    int cross_arcs{};
    chaco::Budget ledger;
    C gross{}, losses{}, initial{}, escaped{};
    double max_source_error{};
    std::vector<int> ids, offsets, edge_arc;
    std::vector<Arc> arcs;
    std::vector<Peer> peers;
    std::vector<double> area,z,v,wet,head,next,flows,remote,raised,peak,peak_time,arrival,duration,activity,link_total,link_abs,length;
    std::vector<C> mix, source_v;
    std::vector<C> rain_area;
    std::vector<int> road_ids;
    std::unique_ptr<Stormwater> collector;
    int local(int gid) const {
        if (gid>=first && gid<first+nc) return gid-first;
        return raised_index(gid);
    }
    std::map<int,int> special;
    int raised_index(int gid) const { auto i=special.find(gid); return i==special.end()?-1:i->second; }

    Solver(const Runtime& r,const Network& w,Grid& g,const std::vector<int>& start,const std::vector<unsigned char>& labels,
           double init,double dv,double dx,bool bilinear,bool limited,bool use_sources,bool use_vectors,bool use_temporal)
        :rt(r),cells(start.back()),nc(static_cast<int>(g.z.size())),first(start[rt.rank]),n(nc),all(nc),width(g.cols),
         nr(static_cast<int>(w.roads.size())),ne(static_cast<int>(w.links.size())),sources(use_sources),vectors(use_vectors),temporal(use_temporal),
         a(g.dx*g.dx),edge_arc(ne,-1),peers(rt.size) {
        auto owner_cell=[&](int i){ return static_cast<int>(std::upper_bound(start.begin(),start.end(),i)-start.begin())-1; };
        auto owner=[&](int i){ return owner_cell(i<cells?i:w.roads[i-cells].cell); };
        ids.resize(nc); std::iota(ids.begin(),ids.end(),first);
        for(int j=0;j<nr;++j) if(owner(cells+j)==rt.rank) {
            special[cells+j]=n++; ids.push_back(cells+j); road_ids.push_back(j);
        }
        all=n; area.assign(n,a); z=g.z; z.resize(n); length.resize(n);
        rain_area.resize(n);
        // Sparse region labels of cells contributing rain to a remote road.
        std::vector<int> fragment_labels(w.contacts.size());
        for(size_t j=0;j<w.contacts.size();++j) {
            const int c=w.contacts[j].cell;
            if(c>=first && c<first+nc) fragment_labels[j]=1+(labels.empty()?2:labels[c-first]);
        }
#ifdef CHACO_MPI
        MPI_Allreduce(MPI_IN_PLACE,fragment_labels.data(),static_cast<int>(fragment_labels.size()),MPI_INT,MPI_MAX,MPI_COMM_WORLD);
#endif
        for(int i=0;i<nc;++i) if(std::isfinite(z[i])) rain_area[i][labels.empty()?2:labels[i]]=a; else area[i]=0;
        for(int j:road_ids) { int i=local(cells+j); area[i]=0; z[i]=bilinear?w.roads[j].bilinear:w.roads[j].z; length[i]=w.roads[j].length; }
        for(size_t j=0;j<w.contacts.size();++j) {
            const auto& e=w.contacts[j]; const int label=fragment_labels[j]-1;
            if(label<0 || label>2) throw std::runtime_error("invalid fragment label");
            if(owner(e.cell)==rt.rank) {
                int i=local(e.cell); if(!std::isfinite(z[i])) throw std::runtime_error("road on NoData");
                area[i]-=e.area; rain_area[i][label]-=e.area;
            }
            if(owner(cells+e.road)==rt.rank) { int i=local(cells+e.road); area[i]+=e.area; rain_area[i][label]+=e.area; }
        }
        for(int i=0;i<n;++i) {
            if(area[i]<-1e-7 || (i>=nc && area[i]<=0)) throw std::runtime_error("invalid partition area");
            if(area[i]<=0) { area[i]=0; rain_area[i]={}; }
        }
        std::map<std::pair<int,int>,double> face_k;
        for(const auto& e:w.faces) face_k[{e.a,e.b}]=e.factor*g.conductivity;
        std::map<int,std::vector<Arc>> extra;
        auto add=[&](int x,int y,double k,int edge){
            if(k<=0) return;
            if(owner(x)==rt.rank) extra[local(x)].push_back({y,-1,edge,-1,k});
            if(owner(y)==rt.rank) extra[local(y)].push_back({x,-1,edge,-1,k});
        };
        for(int j=0;j<ne;++j) {const auto& e=w.links[j]; add(cells+e.a,cells+e.b,dv*e.factor,j);}
        for(const auto& e:w.contacts) if(!limited || !e.blocked) add(cells+e.road,e.cell,dx*e.area/a,-1);
        offsets.resize(n+1); arcs.reserve(static_cast<size_t>(nc)*4+2*(w.links.size()+w.contacts.size())/rt.size);
        for(int i=0;i<n;++i) {
            offsets[i]=static_cast<int>(arcs.size());
            if(area[i]<=0) continue;
            if(i<nc) for(int d=0;d<4;++d) {
                const int x=ids[i], col=x%width;
                const int y=d==0?x-width:d==2?x+width:d==1?(col==width-1?-1:x+1):(col==0?-1:x-1);
                if(y>=0 && y<cells) {
                    auto f=face_k.find(std::minmax(x,y)); const double k=f==face_k.end()?g.conductivity:f->second;
                    if(k>0 && !(y>=first && y<first+nc && area[y-first]<=0)) arcs.push_back({y,-1,-1,d,k});
                } else if(g.free_exit[d] || std::isfinite(g.stage[d])) arcs.push_back({-1,-1,-1,d,g.conductivity});
            }
            if(const auto found=extra.find(i);found!=extra.end())
                for(const auto& e:found->second) if(e.to<first || e.to>=first+nc || area[e.to-first]>0) arcs.push_back(e);
        }
        offsets[n]=static_cast<int>(arcs.size());
        std::vector<std::vector<std::pair<std::pair<int,int>,int>>> boundary(rt.size);
        for(int i=0;i<n;++i) for(int j=offsets[i];j<offsets[i+1];++j) {
            auto& e=arcs[j]; if(e.to<0) continue;
            const int y=e.to, rank=owner(y);
            if(rank!=rt.rank) {
                if(local(y)<0) special[y]=all++;
                boundary[rank].push_back({std::minmax(ids[i],y),j});
            }
            e.to=local(y);
        }
        // A sparse pair may face NoData/zero area remotely. Keep a handshake
        // record on both ranks even when one side has no live reverse arc.
        for(int rank=0;rank<rt.size;++rank) if(rank!=rt.rank) {
            auto& b=boundary[rank]; std::sort(b.begin(),b.end());
#ifdef CHACO_MPI
            int count=static_cast<int>(b.size()), recv_count=0;
            MPI_Sendrecv(&count,1,MPI_INT,rank,31,&recv_count,1,MPI_INT,rank,31,MPI_COMM_WORLD,MPI_STATUS_IGNORE);
            std::vector<int> send_keys, recv_keys(2*recv_count);
            for(auto x:b) { send_keys.push_back(x.first.first); send_keys.push_back(x.first.second); }
            MPI_Sendrecv(send_keys.data(),2*count,MPI_INT,rank,32,recv_keys.data(),2*recv_count,MPI_INT,rank,32,MPI_COMM_WORLD,MPI_STATUS_IGNORE);
            for(int j=0;j<recv_count;++j) {
                std::pair<int,int> key={recv_keys[2*j],recv_keys[2*j+1]};
                if(!std::binary_search(b.begin(),b.begin()+count,std::pair<std::pair<int,int>,int>{key,-1},
                      [](const auto& x,const auto& y){return x.first<y.first;})) b.push_back({key,-1});
            }
            std::sort(b.begin(),b.end());
#endif
            auto& p=peers[rank]; std::set<int> ls,rs;
            for(auto [key,j]:b) {
                const int x=owner(key.first)==rt.rank?key.first:key.second;
                const int y=x==key.first?key.second:key.first;
                ls.insert(x); rs.insert(y);
                if(local(y)<0) special[y]=all++;
                p.send_arcs.push_back(j);
            }
            for(int x:ls) p.send_nodes.push_back(local(x));
            for(int y:rs) p.recv_nodes.push_back(local(y));
            int slots=static_cast<int>(p.send_arcs.size()); cross_arcs+=slots;
            for(int j=0;j<slots;++j) p.recv_arcs.push_back(static_cast<int>(arcs.size())+remote.size()+j);
            remote.resize(remote.size()+slots);
            for(int j=0;j<slots;++j) if(p.send_arcs[j]>=0) arcs[p.send_arcs[j]].reverse=p.recv_arcs[j];
            p.send.resize(std::max(p.send_nodes.size()*(sources?5:1),p.send_arcs.size()));
            p.recv.resize(std::max(p.recv_nodes.size()*(sources?5:1),p.recv_arcs.size()));
        }
        for(int i=0;i<n;++i) for(int j=offsets[i];j<offsets[i+1];++j) {
            auto& e=arcs[j];
            if(e.to>=0 && e.to<n) {
                for(int k=offsets[e.to];k<offsets[e.to+1];++k) if(arcs[k].to==i && arcs[k].edge==e.edge) {e.reverse=k; break;}
                if(e.reverse<0) throw std::runtime_error("missing local reverse arc");
            }
        }
        v.resize(n); wet.resize(n); next.resize(n); head.resize(all); flows.resize(arcs.size()+remote.size());
        raised.resize(arcs.size());
        if(sources) { mix.resize(all); source_v.resize(n); }
        if(temporal) { peak.resize(nr); peak_time.resize(nr); arrival.assign(nr,NAN); duration.resize(nr); }
        if(vectors) {activity.resize(nr); link_total.resize(ne); link_abs.resize(ne);}
        for(int i=0;i<n;++i) {
            v[i]=init*area[i];
            head[i]=area[i]>0?z[i]:NAN;
            if(sources) {source_v[i][3]=v[i]; initial[3]+=v[i];}
            if(temporal && i>=nc) {int j=ids[i]-cells; peak[j]=init; if(init>=.05) arrival[j]=0;}
        }
        exchange(false);
        for(int i=0;i<n;++i) {
            double sum=0;
            for(int j=offsets[i];j<offsets[i+1];++j) {
                auto& e=arcs[j];
                if(e.to>=0 && !std::isfinite(head[e.to])) e.k=0;
                if(e.to<0) raised[j]=g.free_exit[e.face]?0:std::max(0.,g.stage[e.face]-z[i]);
                sum+=e.k;
                if(e.edge>=0 && ids[i]==cells+w.links[e.edge].a) edge_arc[e.edge]=j;
            }
            if(sum>0) stable=std::min(stable,area[i]/sum);
        }
#ifdef CHACO_MPI
        MPI_Allreduce(MPI_IN_PLACE,&stable,1,MPI_DOUBLE,MPI_MIN,MPI_COMM_WORLD);
#endif
        communication=0;
    }

    void exchange(bool transfers) {
#ifdef CHACO_MPI
        if(rt.size==1) return;
        const double t=now();
        requests.clear();
        const int stride=sources?5:1;
        for(int rank=0;rank<rt.size;++rank) {
            auto& p=peers[rank]; if(p.send_arcs.empty()) continue;
            if(transfers) for(size_t j=0;j<p.send_arcs.size();++j) p.send[j]=p.send_arcs[j]<0?0:flows[p.send_arcs[j]];
            else for(size_t j=0;j<p.send_nodes.size();++j) {
                const int i=p.send_nodes[j]; p.send[j*stride]=head[i];
                if(sources) for(int s=0;s<4;++s) p.send[j*stride+s+1]=mix[i][s];
            }
            const int send=transfers?p.send_arcs.size():p.send_nodes.size()*stride;
            const int recv=transfers?p.recv_arcs.size():p.recv_nodes.size()*stride;
            requests.resize(requests.size()+2);
            MPI_Irecv(p.recv.data(),recv,MPI_DOUBLE,rank,33,MPI_COMM_WORLD,&requests[requests.size()-2]);
            MPI_Isend(p.send.data(),send,MPI_DOUBLE,rank,33,MPI_COMM_WORLD,&requests.back());
        }
        MPI_Waitall(static_cast<int>(requests.size()),requests.data(),MPI_STATUSES_IGNORE);
        for(const auto& p:peers) if(transfers) {
            for(size_t j=0;j<p.recv_arcs.size();++j) { flows[p.recv_arcs[j]]=p.recv[j]; crossing+=p.send[j]; }
        } else for(size_t j=0;j<p.recv_nodes.size();++j) {
            const int i=p.recv_nodes[j]; head[i]=p.recv[j*stride];
            if(sources) for(int s=0;s<4;++s) mix[i][s]=p.recv[j*stride+s+1];
        }
        const double elapsed=now()-t;
        communication+=elapsed;
        if(transfers) flow_exchange_s+=elapsed;
#else
        (void)transfers;
#endif
    }
#ifdef CHACO_MPI
    std::vector<MPI_Request> requests;
#endif

    void step(double dt,double rain,double loss,int region,double end,chaco::Indicators& m) {
        double p[3]{}, loc[3]{};
#ifdef _OPENMP
#pragma omp parallel for schedule(static) reduction(+:p[:3],loc[:3])
#endif
        for(int i=0;i<n;++i) {
            if(area[i]==0) continue;
            double depth_volume=v[i];
            if(sources) mix[i]=source_v[i];
            if(rain>0) for(int s=0;s<3;++s) if(region<0 || region==s) {
                double q=rain*dt*rain_area[i][s], l=q*loss;
                p[s]+=q; loc[s]+=l; depth_volume+=q-l;
                if(sources) mix[i][s]+=q-l;
            }
            wet[i]=depth_volume; head[i]=z[i]+depth_volume/area[i];
            if(sources) for(auto& x:mix[i]) x=depth_volume>0?x/depth_volume:0;
        }
        for(int s=0;s<3;++s){gross[s]+=p[s]; losses[s]+=loc[s]; ledger.rain+=p[s]; ledger.infiltration+=loc[s];}
        exchange(false);
#ifdef _OPENMP
#pragma omp parallel for schedule(static)
#endif
        for(int i=0;i<n;++i) {
            double total=0, left=wet[i];
            for(int j=offsets[i];j<offsets[i+1];++j) {
                const auto& e=arcs[j];
                const double h=(left>0 && e.k>0)?(e.to>=0?head[i]-head[e.to]:left/area[i]-raised[j]):0;
                flows[j]=dt*e.k*std::max(0.,h); total+=flows[j];
            }
            if(total>0) {
                const double scale=total>left?left/total:1.;
                for(int j=offsets[i];j<offsets[i+1];++j) {flows[j]=std::min(left,flows[j]*scale); left-=flows[j];}
            }
        }
        exchange(true);
        double out=0, landroad=0, roadland=0, wetlength=0,error=0, src[4]{};
        int invalid=0;
        auto observe=[&](int i){
            const double h=next[i]/area[i], old=v[i]/area[i];
            auto update=[&](double& pk,double& pt,double& at,double& du){
                if(h>pk){pk=h;pt=end;}
                if(old>=.05 && h>=.05) du+=dt;
                else if((old>=.05)!=(h>=.05)) {
                    const double f=std::clamp((.05-old)/(h-old),0.,1.);
                    du+=dt*(old>=.05?f:1-f);
                    if(std::isnan(at)&&h>=.05) at=end-dt+dt*f;
                }
            };
            if(i>=nc) {
                const int j=ids[i]-cells;
                if(temporal) update(peak[j],peak_time[j],arrival[j],duration[j]);
                return h>=.05?length[i]:0.;
            }
            if(!m.peak.empty()) update(m.peak[i],m.peak_time[i],m.arrival[i],m.duration[i]);
            return 0.;
        };
#ifdef _OPENMP
#pragma omp parallel for schedule(static) reduction(+:out,landroad,roadland,wetlength,src[:4],invalid) reduction(max:error)
#endif
        for(int i=0;i<n;++i) {
            if(!area[i]) continue;
            double left=wet[i], gain=0, activity_sum=0;
            double face[4]{}; C c{};
            for(int j=offsets[i];j<offsets[i+1];++j) {
                const auto& e=arcs[j]; const double f=flows[j], back=e.reverse<0?0:flows[e.reverse];
                left-=f; gain+=back; activity_sum+=.5*(f+back);
                if(e.face>=0) face[e.face]=f-back;
                if(e.to<0) {out+=f; if(sources) for(int s=0;s<4;++s) src[s]+=f*mix[i][s];}
                else if(sources && back>0) for(int s=0;s<4;++s) c[s]+=back*mix[e.to][s];
                if(i<nc && e.face<0) {landroad+=f; roadland+=back;}
            }
            // The donor loop clips with the same summation order.
            next[i]=left+gain;
            invalid+=!std::isfinite(next[i]) || next[i]<0;
            if(sources) {
                for(int s=0;s<4;++s) source_v[i][s]=c[s]+left*mix[i][s];
                error=std::max(error,std::abs(std::accumulate(source_v[i].begin(),source_v[i].end(),0.)-next[i]));
            }
            if(!collector) wetlength+=observe(i);
            if(i>=nc) {
                const int j=ids[i]-cells;
                if(vectors) activity[j]+=activity_sum;
            } else {
                if(!m.east.empty()) {m.east[i]+=.5*(face[1]-face[3]); m.north[i]+=.5*(face[0]-face[2]);m.activity[i]+=activity_sum;}
                if(!m.transit.empty()) m.transit[i]+=activity_sum;
            }
        }
        if(collector) {
            collector->apply(rt,dt,area,next,source_v);
            collector->observe(rt,area,length,next);
#ifdef _OPENMP
#pragma omp parallel for schedule(static) reduction(+:wetlength,invalid) reduction(max:error)
#endif
            for(int i=0;i<n;++i) if(area[i]>0) {
                wetlength+=observe(i);
                invalid+=!std::isfinite(next[i]) || next[i]<0;
                if(sources) error=std::max(error,std::abs(std::accumulate(source_v[i].begin(),source_v[i].end(),0.)-next[i]));
            }
        }
        if(vectors) for(int j=0;j<ne;++j) if(edge_arc[j]>=0) {
            const int k=edge_arc[j]; const double other=arcs[k].reverse<0?0:flows[arcs[k].reverse];
            link_total[j]+=flows[k]-other; link_abs[j]+=flows[k]+other;
        }
        if(temporal) {
#ifdef CHACO_MPI
            if(rt.size>1) {
                const double t=now();
                MPI_Reduce(rt.rank==0?MPI_IN_PLACE:&wetlength,&wetlength,1,MPI_DOUBLE,MPI_SUM,0,MPI_COMM_WORLD);
                indicator_reduce_s+=now()-t;
            }
#endif
            simultaneous=std::max(simultaneous,wetlength);
        }
        if(invalid || error>1e-7) throw std::runtime_error("invalid urban state or source/control mass mismatch");
        max_source_error=std::max(max_source_error,error);
        for(int s=0;s<4;++s) escaped[s]+=src[s];
        ledger.boundary+=out; tx+=landroad; rx+=roadland;
        v.swap(next);
    }

    std::vector<double> ordered(const std::vector<double>& local_values,bool road_mask=false) const {
        if(rt.size==1) return local_values;
        auto values=local_values;
        if(road_mask) {
            size_t j=0;
            for(int i=0;i<nr;++i) if(j<road_ids.size() && road_ids[j]==i) ++j; else values[i]=0;
        }
#ifdef CHACO_MPI
        MPI_Reduce(rt.rank==0?MPI_IN_PLACE:values.data(),values.data(),static_cast<int>(values.size()),MPI_DOUBLE,MPI_SUM,0,MPI_COMM_WORLD);
#endif
        return values;
    }
    std::vector<double> road_values(int source=-1,bool volumes=false) const {
        std::vector<double> r(nr);
        for(int j:road_ids) {const int i=local(cells+j); r[j]=source>=0?source_v[i][source]:volumes?v[i]:v[i]/area[i];}
        return ordered(r);
    }
    static void binary(const fs::path& p,const std::vector<double>& values) {
        auto f=output(p,true);
        f.write(reinterpret_cast<const char*>(values.data()),values.size()*sizeof(double));
    }
    void save(const fs::path& dest,int frame,bool final,double span,double& gather,double& write) {
        const auto suffix="-"+std::to_string(frame)+".f64";
        double tick=now();
        auto emit=[&](const std::string& file,auto values,double norm=1.){
            const auto x=values();
            gather+=now()-tick;
            tick=now();
            if(!rt.rank) { if(norm==1.) binary(dest/file,x); else {auto y=x;for(auto& d:y)d/=norm;binary(dest/file,y);} }
            write+=now()-tick;
            tick=now();
        };
        emit("road-depth"+suffix,[&]{return road_values();}); emit("road-volume"+suffix,[&]{return road_values(-1,true);});
        if(sources) for(int s=0;s<4;++s) emit("road-source"+std::to_string(s)+suffix,[&]{return road_values(s);});
        if(vectors) {
            emit("road-activity"+suffix,[&]{return ordered(activity);},span);
            emit("road-q"+suffix,[&]{return ordered(link_total);},span); emit("road-gross"+suffix,[&]{return ordered(link_abs);},span);
            for(auto* x:{&activity,&link_total,&link_abs}) std::fill(x->begin(),x->end(),0.);
        }
        if(temporal && final) {
            emit("road-peak.f64",[&]{return ordered(peak,true);}); emit("road-peak-time.f64",[&]{return ordered(peak_time,true);});
            emit("road-arrival.f64",[&]{return ordered(arrival,true);}); emit("road-duration.f64",[&]{return ordered(duration,true);});
        }
    }
};
}
