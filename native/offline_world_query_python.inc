// Ordered world query batches share the audited main-thread capabilities.
// Effects stay on the Python authority; engine hits live only for this call.
// One synchronous world sweep owns its original engine hits and all
// departing planes. No row or Python object escapes to a worker thread.
class WorldFrontier {
    WorldSnapshot snapshot_;
    unsigned recasts_;
    double epsilon_, gradient_;
    double position_[3], departing_[15] = {};
    bool has_departing_ = false;
    struct Plane { double point[3], normal[3]; };
    std::vector<Plane> planes_;
    std::vector<engine_query::Object> hits_;
    bool departing(PyObject *hit) {
        require_sequence(hit, 2);
        double point[3], normal[3];
        session.point(items(hit)[0], point);
        session.point(items(hit)[1], normal);
        if (normal[1] < -.2) return false;
        const double delta[3] = {departing_[0], departing_[2], departing_[1]};
        double outward = 0., length2 = 0.;
        for (unsigned i=0;i<3;++i) {
            outward += delta[i]*normal[i];
            length2 += normal[i]*normal[i];
        }
        const bool drivable = length2 > 0. && normal[1]/std::sqrt(length2) >=
            1./std::sqrt(1.+gradient_*gradient_);
        if (outward < -1.e-8 || (outward <= 1.e-8 && !drivable)) return false;
        double relative[3], local[3], local_delta[3] = {};
        for (unsigned i=0;i<3;++i) relative[i]=point[i]-position_[i];
        if (snapshot_.passive) {
            for (unsigned i=0;i<3;++i) {
                const double *axis=departing_+6+i*3;
                local[i]=axis[0]*relative[0]+axis[1]*relative[1]+axis[2]*relative[2];
                local_delta[i]=axis[0]*delta[0]+axis[1]*delta[1]+axis[2]*delta[2];
            }
        } else {
            if (std::abs(departing_[4])<.1) return false;
            const double sine=std::sin(snapshot_.yaw), cosine=std::cos(snapshot_.yaw);
            local[0]=relative[0]*cosine-relative[2]*sine;
            local[2]=relative[0]*sine+relative[2]*cosine;
            local[1]=(relative[1]-local[0]*departing_[3]-local[2]*departing_[5])/departing_[4];
        }
        const double lower[3]={snapshot_.bounds[0],snapshot_.heights[0],-snapshot_.bounds[2]};
        const double upper[3]={snapshot_.bounds[1],snapshot_.heights[1],snapshot_.bounds[3]};
        bool inside=true;
        for (unsigned i=0;i<3;++i)
            inside=inside && lower[i]-.001<=local[i] && local[i]<=upper[i]+.001;
        if (!inside && snapshot_.passive && outward>1.e-8) {
            double lo=0.,hi=1.;
            for (unsigned i=0;i<3;++i) {
                if (std::abs(local_delta[i])<1.e-12) {
                    if (!(lower[i]-.001<=local[i] && local[i]<=upper[i]+.001)) { hi=-1.;break; }
                } else {
                    const double a=(local[i]-upper[i]-.001)/local_delta[i];
                    const double b=(local[i]-lower[i]+.001)/local_delta[i];
                    lo=std::max(lo,std::min(a,b));hi=std::min(hi,std::max(a,b));
                }
            }
            inside=lo<=hi;
        }
        if (inside) {
            Plane plane;
            for (unsigned i=0;i<3;++i) {plane.point[i]=point[i];plane.normal[i]=normal[i];}
            planes_.push_back(plane);
            return true;
        }
        for (const auto &plane:planes_) {
            double alignment=0.,distance=0.;
            for (unsigned i=0;i<3;++i) {
                alignment+=normal[i]*plane.normal[i];
                distance+=(point[i]-plane.point[i])*normal[i];
            }
            if (alignment>=.9999 && std::abs(distance)<=.001) return true;
        }
        return false;
    }
public:
    engine_query::Session session;
    engine_query::Object filter;
    bool prepared=false;
    WorldFrontier(PyObject *capabilities, PyObject *tuning, const WorldSnapshot &snapshot):
        snapshot_(snapshot), session(capabilities) {
        require_sequence(tuning,3,true);
        const auto budget=identity(items(tuning)[0]);
        epsilon_=finite_number(items(tuning)[1]);gradient_=finite_number(items(tuning)[2]);
        if(budget<0 || budget>1024 || epsilon_<=0. || gradient_<=0.)throw Unsupported();
        recasts_=static_cast<unsigned>(budget);
        auto position=session.vector(snapshot.position);
        session.point(position.get(),position_);
    }
    void departure(const WorldRequest &request) {
        for(unsigned i=0;i<15;++i)departing_[i]=request.auxiliary[i];
        planes_.clear();has_departing_=true;
    }
    PyObject *hit(std::uint64_t handle) {
        if (!handle || handle>hits_.size())throw Unsupported();
        return hits_[handle-1].get();
    }
    void ray(unsigned op,const WorldRequest &request,WorldResponse &response,PyObject *query_filter,
             const std::function<bool(PyObject *)> &external_departing={}) {
        engine_query::Object start,end;
        session.segment(request.start,request.end,start,end,response.start,response.end);
        auto current=start;
        engine_query::Object result;
        for(unsigned attempt=0;attempt<=recasts_;++attempt) {
            result=session.collide(current.get(),end.get(),query_filter,op==WORLD_GROUND);
            if(op!=WORLD_HORIZONTAL || result.get()==none_object || (!has_departing_ && !external_departing) ||
               !(request.flags&1) || !(external_departing?external_departing(result.get()):departing(result.get())))break;
            require_sequence(result.get(),1);
            auto remaining=session.subtract(end.get(),items(result.get())[0]);
            const double length=session.length(remaining.get());
            if(length<=epsilon_) {result=engine_query::Object::borrow(none_object);break;}
            auto step=session.scale(remaining.get(),epsilon_/length);
            current=session.add(items(result.get())[0],step.get());
        }
        if(result.get()==none_object)return;
        require_sequence(result.get(),1);
        session.point(items(result.get())[0],response.point);
        if(size(result.get())>1)session.point(items(result.get())[1],response.normal);
        hits_.push_back(std::move(result));
        response.handle=hits_.size();response.status=1;
    }
};
struct NativeWorldQuery {
    PyObject *dispatcher;
    WorldFrontier *frontier;
    std::exception_ptr error;
    bool supplied_departing;
    engine_query::Object invoke(unsigned op,OwnedTuple &rows,size_t count) {
        OwnedTuple args(2);args.set(0,int_new(op));args.set(1,rows.release());
        WorldObject owned(args.release());
        return engine_query::Object(profiled_object_call(
            NativeCallback::World,"world",static_cast<int>(op),count,dispatcher,owned.get()));
    }
    int dispatch(unsigned op,const WorldRequest *requests,unsigned count,WorldResponse *responses) {
        NativeProfilePhase bridge(NativePhase::Pack);
        if(op==WORLD_DEPARTING) {
            if(count!=1)throw Unsupported();
            frontier->departure(requests[0]);return 1;
        }
        if(op==WORLD_HORIZONTAL || op==WORLD_GROUND) {
            bool stopped=false;
            for(unsigned i=0;i<count;++i) {
                auto &response=responses[i];const auto &request=requests[i];
                if(stopped || (request.flags&4)) {
                    std::memcpy(response.start,request.start,sizeof response.start);
                    std::memcpy(response.end,request.end,sizeof response.end);
                    stopped=stopped || (op==WORLD_GROUND && (request.flags&1));
                    continue;
                }
                engine_query::Object local;
                PyObject *filter=frontier->filter.get();
                if(!frontier->prepared) {
                    if(op!=WORLD_GROUND)throw Unsupported();
                    OwnedTuple rows(1);rows.set(0,world_request(WORLD_GROUND,request));
                    local=invoke(7,rows,1);filter=local.get();
                }
                std::function<bool(PyObject *)> departing;
                if(supplied_departing)departing=[&](PyObject *hit) {
                    OwnedTuple rows(1);engine_query::borrow(rows,0,hit);
                    return number(invoke(8,rows,1).get())!=0.;
                };
                frontier->ray(op,request,response,filter,departing);
                stopped=stopped || (op==WORLD_GROUND && !response.status && (request.flags&1));
            }
            return 1;
        }
        OwnedTuple rows(count);
        for(unsigned i=0;i<count;++i) {
            PyObject *value=world_request(op,requests[i]);
            if(op==WORLD_RESOLVE || op==WORLD_TRACE) {
                auto old=items(value)[2];auto hit=frontier->hit(requests[i].handle);
                ++hit->ob_refcnt;items(value)[2]=hit;decref(old);
            }
            rows.set(i,value);
        }
        auto result=invoke(op,rows,count);bridge.input();
        if(op==WORLD_FILTER) {
            frontier->filter=engine_query::Object::borrow(result.get());
            frontier->prepared=true;return 1;
        }
        if(op==WORLD_TRACE)return 1;
        if(op!=WORLD_RESOLVE)throw Unsupported();
        require_sequence(result.get(),count,true);
        for(unsigned i=0;i<count;++i) {
            responses[i].status=index_value(items(result.get())[i]);
            if(responses[i].status<0 || responses[i].status>2)throw Unsupported();
        }
        return 1;
    }
};
int native_world_query_dispatch(void *raw,unsigned op,const WorldRequest *requests,unsigned count,WorldResponse *responses) {
    auto &context=*static_cast<NativeWorldQuery *>(raw);
    try {return context.dispatch(op,requests,count,responses);}
    catch(...) {context.error=std::current_exception();return 0;}
}
PyObject *WOT_CDECL world_run_native(PyObject *,PyObject *args) {
    NATIVE_PROFILE_ENTRY(world_run_native);
    bool entered=false;
    try {
        require_sequence(args,4,true);double v[19];world_snapshot_values(items(args)[0],v);
        WorldSnapshot snapshot={};std::memcpy(snapshot.position,v,3*sizeof(double));
        snapshot.yaw=v[3];snapshot.speed=v[4];snapshot.dt=v[5];snapshot.pitch=v[6];snapshot.roll=v[7];snapshot.motion_yaw=v[8];
        std::memcpy(snapshot.bounds,v+9,4*sizeof(double));std::memcpy(snapshot.heights,v+13,2*sizeof(double));
        snapshot.passive=v[15]!=0.;snapshot.airborne=v[16]!=0.;snapshot.exact_footprint=v[17]!=0.;snapshot.supplied_departing=v[18]!=0.;
        // Snapshot bounds must be rejected before any capability can run.
        if(snapshot.dt<0. || snapshot.bounds[0]>snapshot.bounds[1] || snapshot.bounds[2]<0. || snapshot.bounds[3]<0.)throw Unsupported();
        entered=true;
        WorldFrontier frontier(items(args)[2],items(args)[3],snapshot);
        NativeWorldQuery context={items(args)[1],&frontier,{},snapshot.supplied_departing!=0};
        const int result=profile.run(wot_world_run,&snapshot,native_world_query_dispatch,&context);
        if(context.error)std::rethrow_exception(context.error);
        return int_new(result);
    }catch(const PythonAllocationFailed &) {profile.fail();return 0;}
     catch(...) {profile.fail();return entered?int_new(-2):fallback();}
}
