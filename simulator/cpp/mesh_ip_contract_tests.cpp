#include "MeshIP.h"
#include <cassert>
#include <cstring>

using namespace MeshIP;

static void seal(uint8_t *p, size_t n) {
    p[2]=uint8_t(n>>8); p[3]=uint8_t(n);
    p[10]=p[11]=0;
    uint16_t c=checksum(p,20);
    p[10]=uint8_t(c>>8); p[11]=uint8_t(c);
}

int main() {
    uint8_t p[MTU+1]={0x45,0,0,0,0,0,0x40,0,64,1,0,0,10,77,4,2,10,77,6,254,8};
    seal(p,28);
    assert(valid(p,28,4,6));
    for (size_t n=0;n<28;++n) assert(!valid(p,n,4,6));
    assert(!valid(p,28,1,6) && !valid(p,28,4,3));
    forward(p);
    assert(p[8]==63 && valid(p,28,4,6));
    p[10]^=1;
    assert(!valid(p,28,4,6));
    p[6]=0x20; seal(p,28);
    assert(!valid(p,28,4,6));
    p[6]=0; p[8]=1; seal(p,28);
    assert(!valid(p,28,4,6));
    p[8]=64; p[19]=255; seal(p,28);
    assert(!valid(p,28,4,6));
    p[19]=1; p[9]=17; seal(p,28);
    assert(!valid(p,28,4,6));
    p[25]=8;
    assert(valid(p,28,4,6));
    p[9]=6; p[32]=0x50; p[33]=0x10; seal(p,40);
    assert(valid(p,40,4,6) && pureAck(p,40));
    uint8_t q[44];
    memcpy(q,p,sizeof(q)); q[33]=0x18; seal(q,44);
    assert(carriesAck(p,40,q,44));
    q[31]++;
    assert(!carriesAck(p,40,q,44));
    q[31]--; q[33]=0x14;
    assert(!carriesAck(p,40,q,44));
    q[33]=0x11; seal(q,40);
    assert(carriesAck(p,40,q,40));
    q[32]=0x60;
    assert(!valid(q,40,4,6) && !carriesAck(p,40,q,40));
    assert(!serviceAllowed(p,true));
    p[23]=80;
    assert(serviceAllowed(p,true) && !serviceAllowed(p,false));
    p[19]=2;
    assert(serviceAllowed(p,false));
    p[32]=0x60; p[33]=2; seal(p,44);
    memcpy(q,p,sizeof(q)); q[43]++;
    assert(sameTcp(p,q,44));
    q[27]++;
    assert(!sameTcp(p,q,44));
    q[27]--; p[33]=q[33]=0x18; p[32]=q[32]=0x50;
    assert(!sameTcp(p,q,44));
    seal(p,MTU); assert(valid(p,MTU,4,6));
    seal(p,MTU+1); assert(!valid(p,MTU+1,4,6));
}
