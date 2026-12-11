#ifndef DTPK_STATE_H
#define DTPK_STATE_H

#include <DTPKDefinitions.h>
#include <stddef.h>
#include <stdint.h>
#include <vector>
#include <utility>

// Durable state contains advertised safety bounds, not live routes. Restore
// it before receiving traffic, then rediscover neighbors normally.
struct DTPKPersistentState
{
    uint16_t originSequence = 0;
    std::vector<NeighborRecordV2> feasibility;
};

inline uint32_t dtpkStateChecksum(const uint8_t *bytes, size_t size)
{
    uint32_t crc = 0xffffffffu;
    for (size_t i = 0; i < size; ++i)
    {
        crc ^= bytes[i];
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ ((crc & 1u) ? 0xedb88320u : 0u);
    }
    return ~crc;
}

inline bool validDTPKState(const DTPKPersistentState &state)
{
    if (state.originSequence == 0 || state.feasibility.size() > UINT16_MAX)
        return false;
    uint16_t previous = 0;
    for (const NeighborRecordV2 &record : state.feasibility)
    {
        if (record.id <= previous || record.sequence == 0 ||
            record.distance == 0 || record.distance >= DTPK_ROUTE_INFINITY)
            return false;
        previous = record.id;
    }
    return true;
}

// Format: "DTPS", version=1, reserved=0, origin:u16, count:u16,
// count * {destination:u16, sequence:u16, distance:u8}, CRC32:u32.
// Integers are little endian. 4096 bytes hold 816 destination bounds.
inline bool encodeDTPKState(
    const DTPKPersistentState &state, std::vector<uint8_t> &output)
{
    if (!validDTPKState(state))
        return false;
    std::vector<uint8_t> bytes(14u + 5u * state.feasibility.size());
    bytes[0] = 'D'; bytes[1] = 'T'; bytes[2] = 'P'; bytes[3] = 'S';
    bytes[4] = 1; bytes[5] = 0;
    auto put16 = [&bytes](size_t offset, uint16_t value) {
        bytes[offset] = static_cast<uint8_t>(value);
        bytes[offset + 1] = static_cast<uint8_t>(value >> 8);
    };
    put16(6, state.originSequence);
    put16(8, static_cast<uint16_t>(state.feasibility.size()));
    size_t offset = 10;
    for (const NeighborRecordV2 &record : state.feasibility)
    {
        put16(offset, record.id);
        put16(offset + 2, record.sequence);
        bytes[offset + 4] = record.distance;
        offset += 5;
    }
    const uint32_t crc = dtpkStateChecksum(bytes.data(), offset);
    for (unsigned byte = 0; byte < 4; ++byte)
        bytes[offset + byte] = static_cast<uint8_t>(crc >> (8u * byte));
    output.swap(bytes);
    return true;
}

inline bool decodeDTPKState(
    const uint8_t *bytes, size_t size, DTPKPersistentState &output)
{
    if (!bytes || size < 14 || bytes[0] != 'D' || bytes[1] != 'T' ||
        bytes[2] != 'P' || bytes[3] != 'S' || bytes[4] != 1 || bytes[5] != 0)
        return false;
    auto get16 = [bytes](size_t offset) -> uint16_t {
        return static_cast<uint16_t>(
            bytes[offset] | (static_cast<uint16_t>(bytes[offset + 1]) << 8));
    };
    const size_t count = get16(8);
    const size_t checksumOffset = 10u + count * 5u;
    if (checksumOffset + 4u > size)
        return false;
    uint32_t expected = 0;
    for (unsigned byte = 0; byte < 4; ++byte)
        expected |= static_cast<uint32_t>(bytes[checksumOffset + byte])
                    << (8u * byte);
    if (dtpkStateChecksum(bytes, checksumOffset) != expected)
        return false;

    DTPKPersistentState state;
    state.originSequence = get16(6);
    state.feasibility.reserve(count);
    for (size_t offset = 10; offset < checksumOffset; offset += 5)
        state.feasibility.push_back({
            get16(offset), get16(offset + 2), bytes[offset + 4]});
    if (!validDTPKState(state))
        return false;
    output = std::move(state);
    // EEPROM can provide an erased/padded fixed-size buffer after the CRC.
    return true;
}

#endif
