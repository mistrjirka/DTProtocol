#pragma once
#include <stdint.h>
#include <string.h>
#include <stddef.h>

namespace MeshIP {
constexpr size_t MTU = 1500;
constexpr uint8_t tag[] = {0, 0xd7, 'I', 'P', 1};
constexpr size_t head = sizeof(tag);
inline bool validNode(unsigned n) { return n > 0 && n < 255; }
inline uint16_t checksum(const uint8_t *p, size_t n) {
    uint32_t sum = 0;
    for (size_t i = 0; i < n; i += 2) sum += (uint16_t(p[i]) << 8) | p[i+1];
    while (sum >> 16) sum = (sum & 65535) + (sum >> 16);
    return uint16_t(~sum);
}
// Only complete unicast IPv4 packets inside 10.77/16 are carried.
// DTP handles segmentation below IP. No forwarding to a public network.
inline bool valid(const uint8_t *p, size_t n, unsigned from, unsigned to) {
    if (n < 20 || n > MTU || p[0] != 0x45 || (size_t(p[2]) << 8 | p[3]) != n ||
        (p[6] & 0xbf) || p[7] || p[8] <= 1 || !validNode(from) || !validNode(to) ||
        from == to || p[12]!=10 || p[13]!=77 || p[14]!=from || !validNode(p[15]) ||
        p[16]!=10 || p[17]!=77 || p[18]!=to || !validNode(p[19]) ||
        checksum(p,20) != 0) return false;
    switch (p[9]) {
    case 1: return n >= 28 && (p[20] == 8 || p[20] == 0);
    case 6: return n >= 40 && p[32] >= 0x50 && 20 + size_t(p[32] >> 4)*4 <= n;
    case 17: return n >= 28 && ((size_t(p[24]) << 8) | p[25]) == n-20;
    default: return false;
    }
}
// Only collapse plain ACKs without TCP options. The next valid packet
// must carry the same endpoints, sequence, ACK and receive window.
inline bool pureAck(const uint8_t *p, size_t n) {
    return n == 40 && p[9] == 6 && p[32] == 0x50 && p[33] == 0x10;
}
inline bool carriesAck(const uint8_t *p, size_t n, const uint8_t *q, size_t m) {
    return pureAck(p,n) && m >= 40 && q[9] == 6 && q[32] == 0x50 &&
           (q[33] & 0xf6) == 0x10 && (m > 40 || (q[33] & 1)) &&
           !memcmp(p+12,q+12,20) && !memcmp(p+34,q+34,2);
}
inline void forward(uint8_t *p) {
    --p[8];
    p[10] = p[11] = 0;
    uint16_t c = checksum(p,20);
    p[10] = c >> 8;
    p[11] = c & 255;
}
}
