#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>

// NumPy's contiguous reduction for the fixed eight-asset universe; masked
// reductions retain their compressed length and original asset order.
static double sum(const double *x, int n=8) {
    if (n==8) return ((x[0]+x[1])+(x[2]+x[3]))+((x[4]+x[5])+(x[6]+x[7]));
    double s=-0.0; for(int i=0;i<n;++i) s+=x[i]; return s;
}
static bool is_finite(double x) { return std::isfinite(x); }
static double clip(double x,double lo,double hi) {return std::min(std::max(x,lo),hi);}
static void cap(double *w,double limit) {
    double total=sum(w); if(total>limit) {double scale=limit/sum(w);for(int i=0;i<8;++i) w[i]*=scale;}
}
// NativeV69 target parity is restricted to finite policy features and identical
// ordered holdings/exclusion inputs. Account parity also requires matching
// rebalance/execution rules and valid held-asset quotes; missing-close zero
// valuation here is not V69Planner's missing-held-quote rejection policy.
static void targets(int version,int day,const double *close,const double *a,const double *m,
                    const double *held,bool omit,double *w) {
    // Asset planes: ma28, vol21, high, confirmed, score42, dd42, rel10,
    // forecast, down_jump, semidev63. Market rows: qqq_ma63, breadth,
    // sp, sp_fast63, sp_slow126, sp_long200, sp_dd, sp_trend, breadth_diff10.
    const double *px=close+day*8, *f=a+day*80, *mkt=m+day*9;
    auto v=[&](int plane,int i){return f[plane*8+i];};
    const double b=mkt[1], sp=mkt[2];
    bool on=is_finite(px[7])&&px[7]>0&&is_finite(mkt[0])&&px[7]>mkt[0];
    bool weak=(!is_finite(b)||b<.5)||(!is_finite(mkt[0])||px[7]<=mkt[0]);
    for(int i=0;i<8;++i) {
        bool enter=px[i]>(v(0,i)*(1.+.5*v(1,i)));
        bool stay=held[i]>0&&px[i]>=(v(0,i)*(1.-.5*v(1,i)));
        w[i]=(enter||stay)?(i==6?.04/3.:.04):0.;
        if(on&&is_finite(b)&&b>=2./3.) w[i]*=1.10;
        if((!on&&(i==6||i==7))||(omit&&i==1)||!is_finite(px[i])||px[i]<=0)w[i]=0.;
        if(weak&&held[i]>0&&px[i]<=v(0,i))w[i]=0.;
        w[i]=1.10*w[i];
        if(held[i]<=0&&v(2,i)!=0&&v(3,i)==0)w[i]=0.;
    }
    if(version==0)return;
    for(int i=0;i<8;++i) if(held[i]>0&&v(5,i)<-.08&&v(6,i)<0)w[i]=.88*w[i];
    cap(w,.375);
    for(int i=0;i<8;++i)if(is_finite(v(7,i))&&v(7,i)<-.10&&v(2,i)!=0&&held[i]<=0)w[i]=.5*w[i];
    cap(w,.375);
    bool rising=is_finite(mkt[4])&&sp>mkt[4];
    bool weak_market=is_finite(b)&&b<.5&&is_finite(mkt[3])&&sp<=mkt[3];
    if(rising&&is_finite(b)&&b>=2./3.) {
        int indices[8],count=0;
        for(int i=0;i<8;++i)if(i!=6&&w[i]>0&&is_finite(v(4,i))&&v(4,i)>.15)indices[count++]=i;
        std::stable_sort(indices,indices+count,[&](int i,int j){return v(4,i)>v(4,j);});
        for(int j=0;j<std::min(count,2);++j)w[indices[j]]+=.006;
    } else if(weak_market)for(int i=0;i<8;++i)if(is_finite(v(8,i))&&v(8,i)>1.20)w[i]=.9*w[i];
    cap(w,.375);for(int i=0;i<8;++i)w[i]*=4.;cap(w,.90);
    if(is_finite(mkt[6])&&is_finite(b)&&is_finite(mkt[7])&&mkt[6]<-.10&&b<.5&&mkt[7]<.5)
        for(int i=0;i<8;++i)w[i]*=.65;
    double wa[6],sa[6],products[6];int active[6],count=0;
    for(int i=0;i<6;++i)if(w[i]>0&&is_finite(v(4,i))) {
        active[count]=i;wa[count]=w[i];sa[count]=clip(v(4,i),-2.,2.);
        products[count]=wa[count]*sa[count];++count;
    }
    if(count>=2) {
        double mean=sum(products,count)/sum(wa,count),denom=1.;
        for(int j=0;j<count;++j) {sa[j]-=mean;denom=std::max(denom,std::abs(sa[j]));}
        for(int j=0;j<count;++j)w[active[j]]=wa[j]*(1.+.30*sa[j]/denom);
    }
    double growth[8],d[8],before[8],risk[8];int ix[8];count=0;
    for(int i=0;i<8;++i) {growth[i]=w[i];d[i]=(held[i]<=0&&w[i]>0)?.5*w[i]:w[i];before[i]=d[i];
        if(d[i]>0) {ix[count]=i;risk[count]=is_finite(v(9,i))?v(9,i)*d[i]:0.;++count;}}
    if(count>=2) {
        double maximum=sum(risk,count)*.32;
        for(int j=0;j<count;++j)if(risk[j]>maximum&&risk[j]>0)d[ix[j]]*=maximum/risk[j];
        double freed=sum(before)-sum(d);
        if(freed>=1e-12) {
            double hr[8];int recipients[8],nr=0;
            for(int i=0;i<8;++i)if(i!=6&&d[i]>0&&d[i]>=before[i]-1e-12&&d[i]<.22) {
                recipients[nr]=i;hr[nr]=std::min(.22-d[i],.04);++nr;}
            double total=sum(hr,nr);
            if(total>0)for(int j=0;j<nr;++j)d[recipients[j]]+=hr[j]*std::min(1.,freed/total);
        }else for(int i=0;i<8;++i)d[i]=before[i];
    }
    double total=sum(d);
    if(total>0&&total<.90-1e-10) {
        double add=std::min(.90-total,.10*total),positive[8];int n=0;
        for(int i=0;i<8;++i)if(d[i]>0)positive[n++]=d[i];
        double rsum=sum(positive,n);
        if(rsum>0&&add>0)for(int i=0;i<8;++i) {
            double extra=d[i]>0?d[i]*(add/rsum):0.;extra=std::min(extra,.04);
            if(i==6)extra=std::min(extra,.012);d[i]+=extra;
        }
    }
    bool cond=version==1?(is_finite(mkt[5])&&sp>mkt[5]&&is_finite(b)&&b>=.5):
        (is_finite(mkt[8])&&mkt[8]>.10&&is_finite(mkt[3])&&sp>mkt[3]);
    double share=version==1?(cond?.75:.25):(cond?.75:.40);
    for(int i=0;i<8;++i)w[i]=growth[i]*share+d[i]*(1.-share);
    cap(w,.90);
}

#ifdef _WIN32
#define EXPORT extern "C" __declspec(dllexport)
#else
#define EXPORT extern "C"
#endif

EXPORT void tier2_accounts(const double *close,const double *opening,const double *volume,
    const double *asset,const double *market,int days,int warmup,int omit,
    double initial,double fee_rate,double slip_bps,double capacity,double *output,double *trace,int traced) {
    const double slip=slip_bps/10000.;
    for(int version=0;version<3;++version) {
        double cash=initial,held[8]={},peak=initial,max_dd=0,fees=0,exposure=0,nav=initial;
        int fills=0;
        for(int t=warmup;t<days;++t) {
            double w[8]={},fill_qty[8]={},fill_fee[8]={};
            if((t-warmup)%5==0) {
                int prev=t-1;targets(version,prev,close,asset,market,held,omit!=0,w);
                double value[8],sizes[8]={};bool tradable[8];
                for(int i=0;i<8;++i) {
                    double px=close[prev*8+i],vol=volume[prev*8+i];
                    tradable[i]=is_finite(px)&&px>0&&is_finite(vol)&&vol>=0;
                    value[i]=tradable[i]?held[i]*px:0.;
                }
                double prior=cash+sum(value);
                for(int i=0;i<8;++i)if(tradable[i]) {
                    double px=close[prev*8+i],change=w[i]-value[i]/prior,amount;
                    if(w[i]==0)amount=-held[i];
                    else if(std::abs(change)>=.005)amount=change*prior/px;
                    else continue;
                    double size=std::min(std::abs(amount),capacity*volume[prev*8+i]);
                    if(size<=1e-8)continue;
                    sizes[i]=amount<0?-size:size;
                }
                for(int side=0;side<2;++side)for(int i=0;i<8;++i) {
                    if(side==0?sizes[i]>=0:sizes[i]<=0)continue;
                    double price=opening[t*8+i]*(side==0?(1.-slip):(1.+slip));
                    if(!is_finite(price)||price<=0)continue;
                    double qty=side==0?std::min(-sizes[i],held[i]):
                        std::min(sizes[i],std::max(0.,cash/(price*(1.+fee_rate))));
                    if(qty<=0)continue;
                    double turnover=qty*price,fee=turnover*fee_rate;
                    if(side==0) {held[i]-=qty;if(std::abs(held[i])<1e-12)held[i]=0.;cash+=turnover-fee;}
                    else {held[i]+=qty;cash-=turnover+fee;}
                    fees+=fee;++fills;fill_qty[i]=side==0?-qty:qty;fill_fee[i]=fee;
                }
            }
            double values[8];for(int i=0;i<8;++i)values[i]=is_finite(close[t*8+i])?held[i]*close[t*8+i]:0.;
            double value=sum(values);nav=cash+value;
            if(nav>peak)peak=nav;double dd=1.-nav/peak;if(dd>max_dd)max_dd=dd;
            double exp=nav>0?value/nav:0.;exposure+=exp;
            if(traced) {
                double *row=trace+((version*(days-warmup)+(t-warmup))*38);
                row[0]=cash;row[1]=nav;row[2]=dd;row[3]=exp;row[4]=fees;row[5]=fills;
                for(int i=0;i<8;++i) {row[6+i]=held[i];row[14+i]=fill_qty[i];row[22+i]=fill_fee[i];row[30+i]=w[i];}
            }
        }
        double *out=output+version*7;
        out[0]=nav;out[1]=1.-nav/initial;out[2]=nav/initial-1.;out[3]=max_dd;
        out[4]=fees;out[5]=fills;out[6]=exposure/std::max(1,days-warmup);
    }
}
