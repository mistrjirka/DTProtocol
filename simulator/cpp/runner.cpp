#include "host/host_runtime.h"
#include <DTPK.h>
#include <lcmm.h>
#include <mac.h>

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

std::string hex_encode(const std::vector<uint8_t> &bytes) {
    std::ostringstream out;
    out << std::hex << std::setfill('0');
    for (uint8_t b : bytes) out << std::setw(2) << static_cast<unsigned>(b);
    return out.str();
}

std::string hex_encode(const unsigned char *data, size_t size) {
    return hex_encode(std::vector<uint8_t>(data, data + size));
}

std::vector<uint8_t> hex_decode(const std::string &text) {
    if (text == "-" || text.empty()) return {};
    if (text.size() % 2) throw std::runtime_error("odd hex length");
    std::vector<uint8_t> result;
    result.reserve(text.size() / 2);
    for (size_t i = 0; i < text.size(); i += 2) {
        result.push_back(static_cast<uint8_t>(std::stoul(text.substr(i, 2), nullptr, 16)));
    }
    return result;
}

void flush_tx() {
    hostsim::TxFrame frame;
    while (hostsim::pop_tx(frame)) {
        std::cout << "TX " << frame.token << ' ' << frame.target << ' '
                  << (frame.payload.empty() ? "-" : hex_encode(frame.payload)) << '\n';
    }
}

void done() {
    flush_tx();
    std::cout << "DONE\n" << std::flush;
}

void service_protocol_once(bool initialized) {
    if (initialized)
        DTPK::getInstance()->loop();
}

} // namespace

int main() {
    std::ios::sync_with_stdio(false);
    bool debug_echo_enabled = false;
    std::vector<uint8_t> debug_echo_suffix;
    std::cin.tie(nullptr);
    std::cout << "READY\n" << std::flush;

    std::string line;
    bool initialized = false;
    uint16_t node_id = 0;
    std::vector<uint8_t> durable_state;
    bool fail_state_writes = false;
    uint32_t state_write_count = 0;

    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        std::istringstream in(line);
        std::string command;
        in >> command;

        try {
            if (command == "INIT") {
                unsigned id = 0, k_limit = 20, origin_sequence = 0;
                uint64_t seed = 1;
                double duty_cycle_percent = 0.0;
                uint32_t initial_duty_wait_ms = 0;
                unsigned mobile_hint = 0;
                unsigned spreading_factor = 9;
                double bandwidth_khz = 125.0;
                unsigned coding_rate = 7;
                in >> id >> k_limit >> seed;
                if (!(in >> origin_sequence)) {
                    origin_sequence = static_cast<unsigned>(seed & 0xffffu);
                    if (origin_sequence == 0) origin_sequence = 1;
                    in.clear();
                } else {
                    // Newer adapters append these fields. Older command lines
                    // remain valid and default to an unconstrained RF profile.
                    if (!(in >> duty_cycle_percent)) {
                        duty_cycle_percent = 0.0;
                        in.clear();
                    }
                    if (!(in >> initial_duty_wait_ms)) {
                        initial_duty_wait_ms = 0;
                        in.clear();
                    } else {
                        if (!(in >> mobile_hint)) {
                            mobile_hint = 0;
                            in.clear();
                        } else {
                            if (!(in >> spreading_factor)) {
                                spreading_factor = 9;
                                in.clear();
                            } else if (!(in >> bandwidth_khz)) {
                                bandwidth_khz = 125.0;
                                in.clear();
                            } else if (!(in >> coding_rate)) {
                                coding_rate = 7;
                                in.clear();
                            }
                        }
                    }
                }
                std::string stored_hex;
                if (!(in >> stored_hex)) { stored_hex = "-"; in.clear(); }
                durable_state = hex_decode(stored_hex);
                DTPKPersistentState restored;
                if (!durable_state.empty() &&
                    !decodeDTPKState(durable_state.data(), durable_state.size(), restored))
                    throw std::runtime_error("invalid persistent routing state");
                node_id = static_cast<uint16_t>(id);
                hostsim::reset(node_id, seed);
                MAC::initialize(node_id);
                hostsim::set_duty_cycle_percent(
                    static_cast<float>(duty_cycle_percent),
                    initial_duty_wait_ms);
                hostsim::set_phy(
                    static_cast<uint8_t>(spreading_factor),
                    static_cast<float>(bandwidth_khz),
                    static_cast<uint8_t>(coding_rate));
                if (!DTPK::initialize(
                    static_cast<uint8_t>(k_limit),
                    static_cast<uint16_t>(origin_sequence == 0 ? 1 : origin_sequence),
                    mobile_hint != 0,
                    [&](const DTPKPersistentState &state) {
                        if (fail_state_writes) return false;
                        std::vector<uint8_t> encoded;
                        if (!encodeDTPKState(state, encoded)) return false;
                        if (encoded != durable_state) {
                            durable_state = std::move(encoded);
                            ++state_write_count;
                        }
                        return true;
                    }, restored.feasibility))
                    throw std::runtime_error("persistent protocol initialization failed");
                DTPK::getInstance()->setPacketReceivedCallback(
                    [&](DTPKPacketGeneric *packet, uint16_t size) {
                        const size_t header = sizeof(DTPKPacketGeneric);
                        const size_t payload_size = size > header ? size - header : 0;
                        std::cout << "APP_RX " << packet->originalSender << ' '
                                  << packet->finalTarget << ' ' << packet->id << ' '
                                  << (payload_size ? hex_encode(packet->data, payload_size) : "-")
                                  << ' ' << static_cast<unsigned>(packet->flags)
                                  << '\n';
                        if (!debug_echo_enabled ||
                            (packet->flags & DTPK_FLAG_DEBUG_ECHO) != 0 ||
                            debug_echo_suffix.empty() ||
                            payload_size > DTPK::maximumMessageSize() ||
                            debug_echo_suffix.size() >
                                DTPK::maximumMessageSize() - payload_size)
                            return;

                        std::vector<uint8_t> reply;
                        reply.reserve(payload_size + debug_echo_suffix.size());
                        reply.insert(
                            reply.end(), packet->data, packet->data + payload_size);
                        reply.insert(
                            reply.end(), debug_echo_suffix.begin(),
                            debug_echo_suffix.end());
                        const uint16_t echo_id =
                            DTPK::getInstance()->sendPacketWithFlags(
                                packet->originalSender,
                                reply.data(),
                                reply.size(),
                                60000,
                                DTPK_FLAG_DEBUG_ECHO,
                                true,
                                [](uint8_t result, uint16_t ping) {
                                    std::cout << "ECHO_ACK "
                                              << static_cast<unsigned>(result)
                                              << ' ' << ping << '\n';
                                });
                        std::cout << "ECHOID " << echo_id << '\n';
                    });
                initialized = true;
                done();
            } else if (command == "PERSISTENT_STATE") {
                std::cout << "PERSISTENT_STATE " << hex_encode(durable_state) << '\n';
                done();
            } else if (command == "STATE_WRITES") {
                std::cout << "STATE_WRITES " << state_write_count << '\n';
                done();
            } else if (command == "STORAGE_FAIL") {
                unsigned fail = 0;
                in >> fail;
                fail_state_writes = fail != 0;
                done();
            } else if (command == "ECHO") {
                unsigned enabled = 0;
                std::string suffix_hex;
                in >> enabled >> suffix_hex;
                debug_echo_enabled = enabled != 0;
                debug_echo_suffix =
                    suffix_hex == "-" ? std::vector<uint8_t>{}
                                      : hex_decode(suffix_hex);
                std::cout << "ECHO " << (debug_echo_enabled ? 1 : 0)
                          << ' ' << debug_echo_suffix.size() << '\n';
                done();
            } else if (command == "CARRIER_UNTIL") {
                uint64_t end_ms = 0;
                in >> end_ms;
                hostsim::carrier_until(end_ms);
                done();
            } else if (command == "MAC_RESULT") {
                unsigned result = 0;
                uint32_t wait_ms = 0;
                in >> result >> wait_ms;
                hostsim::set_next_send_result(
                    static_cast<uint8_t>(result), wait_ms);
                std::cout << "MAC_RESULT " << result << ' ' << wait_ms << '\n';
                done();
            } else if (command == "TICK") {
                uint64_t now = 0;
                in >> now;
                hostsim::set_time_ms(now);
                service_protocol_once(initialized);
                done();
            } else if (command == "INJECT") {
                uint64_t now = 0;
                unsigned sender = 0, target = 0;
                std::string hex;
                in >> now >> sender >> target >> hex;
                hostsim::set_time_ms(now);
                bool accepted = hostsim::inject_frame(
                    static_cast<uint16_t>(sender), static_cast<uint16_t>(target), hex_decode(hex));
                std::cout << "INJECTED " << (accepted ? 1 : 0) << '\n';
                // Real firmware returns to its main loop immediately after the
                // radio callback. Do the same here so packet processing and
                // control replies are not quantized by CppNetwork::tick_ms.
                if (accepted)
                    service_protocol_once(initialized);
                done();
            } else if (command == "PHYDONE") {
                uint64_t now = 0, token = 0, duty_until_ms = 0;
                in >> now >> token;
                in >> duty_until_ms;  // Optional absolute MCU-local deadline.
                hostsim::set_time_ms(now);
                hostsim::phy_done(token, duty_until_ms);
                // TX-done callbacks can hand an ACKed DATA packet upward or
                // release LCMM. Service that work in the same firmware turn.
                service_protocol_once(initialized);
                done();
            } else if (command == "SEND" || command == "SEND_FLAGS") {
                uint64_t now = 0;
                unsigned target = 0;
                int timeout = 10000;
                unsigned ack = 1;
                unsigned applicationFlags = 0;
                std::string hex;
                in >> now >> target >> timeout >> ack;
                if (command == "SEND_FLAGS")
                    in >> applicationFlags;
                in >> hex;
                hostsim::set_time_ms(now);
                auto payload = hex_decode(hex);
                auto ackCallback = [](uint8_t result, uint16_t ping) {
                    std::cout << "APP_ACK " << static_cast<unsigned>(result)
                              << ' ' << ping << '\n';
                };
                uint16_t id = command == "SEND_FLAGS"
                    ? DTPK::getInstance()->sendPacketWithFlags(
                          static_cast<uint16_t>(target),
                          payload.data(), payload.size(),
                          static_cast<int32_t>(timeout),
                          static_cast<uint8_t>(applicationFlags),
                          ack != 0,
                          ackCallback)
                    : DTPK::getInstance()->sendPacket(
                          static_cast<uint16_t>(target),
                          payload.data(), payload.size(),
                          static_cast<int32_t>(timeout),
                          ack != 0,
                          ackCallback);
                std::cout << "SENDID " << id << '\n';
                // Application code and protocol loop run back-to-back on the
                // MCU; do not inject an artificial <=50 ms send-start delay.
                service_protocol_once(initialized);
                done();
            } else if (command == "SEND_CHAIN") {
                uint64_t now = 0;
                unsigned target = 0;
                int timeout = 10000;
                std::string firstHex;
                std::string secondHex;
                in >> now >> target >> timeout >> firstHex >> secondHex;
                hostsim::set_time_ms(now);
                auto firstPayload = hex_decode(firstHex);
                auto secondPayload = std::make_shared<std::vector<uint8_t>>(
                    hex_decode(secondHex));
                const uint16_t chainTarget = static_cast<uint16_t>(target);
                const uint16_t id = DTPK::getInstance()->sendPacket(
                    chainTarget,
                    firstPayload.data(),
                    firstPayload.size(),
                    static_cast<int32_t>(timeout),
                    true,
                    [chainTarget, timeout, secondPayload](
                        uint8_t result, uint16_t ping) {
                        std::cout << "APP_ACK "
                                  << static_cast<unsigned>(result)
                                  << ' ' << ping << '\n';
                        uint16_t chained = 0;
                        if (result != 0)
                        {
                            chained = DTPK::getInstance()->sendPacket(
                                chainTarget,
                                secondPayload->data(),
                                secondPayload->size(),
                                static_cast<int32_t>(timeout),
                                true,
                                [](uint8_t chainedResult, uint16_t chainedPing) {
                                    std::cout << "CHAIN_ACK "
                                              << static_cast<unsigned>(chainedResult)
                                              << ' ' << chainedPing << '\n';
                                });
                        }
                        std::cout << "CHAINID " << chained << '\n';
                    });
                std::cout << "SENDID " << id << '\n';
                service_protocol_once(initialized);
                done();
            } else if (command == "COMPRESSION") {
                const DTPK::CompressionDiagnostics &stats =
                    DTPK::getInstance()->getCompressionDiagnostics();
                std::cout << "COMPRESSION "
                          << stats.attempts << ' '
                          << stats.selected << ' '
                          << stats.noAirtimeBenefit << ' '
                          << stats.candidateTooLarge << ' '
                          << stats.codecFailures << ' '
                          << stats.verificationFailures << ' '
                          << stats.decodeFailures << ' '
                          << stats.allocationFailures << ' '
                          << stats.originalBytes << ' '
                          << stats.encodedBytes << ' '
                          << stats.estimatedAirtimeSavedMs << '\n';
                done();
            } else if (command == "REPAIR_EXPERIMENT") {
                int mode = 0;
                in >> mode;
                DTPK::getInstance()->setRepairExperiment(static_cast<uint8_t>(mode));
                done();
            } else if (command == "ROAMING") {
                int options = 0;
                in >> options;
                DTPK::getInstance()->setRoamingExperiment(static_cast<uint16_t>(options));
                done();
            } else if (command == "TABLE_REQUEST_INTERVAL") {
                uint32_t interval = 0;
                in >> interval;
                DTPK::getInstance()->setTableRequestInterval(interval);
                done();
            } else if (command == "RESPONSE_WINDOW") {
                uint32_t cap = 0;
                bool repeated = false;
                in >> cap >> repeated;
                DTPK::getInstance()->setResponseWindow(cap, repeated);
                done();
            } else if (command == "BEACON_GUARD") {
                uint32_t guard = 0, cap = 0;
                bool bursts = false;
                in >> guard >> cap >> bursts;
                DTPK::getInstance()->setBeaconGuard(guard, cap, bursts);
                done();
            } else if (command == "FRESH_TIES") {
                DTPK::getInstance()->preferFreshTies(true);
                done();
            } else if (command == "CHECK_ATTACHMENT") {
                DTPK::getInstance()->checkAttachment();
                done();
            } else if (command == "SIGNAL_HANDOFF") {
                DTPK::getInstance()->signalHandoff();
                done();
            } else if (command == "DEFER_LINK_ACK") {
                int enabled = 0;
                in >> enabled;
                LCMM::getInstance()->setDeferredLinkAcks(enabled != 0);
                done();
            } else if (command == "MOBILE_ENDPOINT") {
                int enabled = 0;
                in >> enabled;
                DTPK::getInstance()->setMobileEndpoint(enabled != 0);
                done();
            } else if (command == "ENABLE_ROUTE_DELTAS") {
                int batch = 0, maintenance = 0;
                in >> batch >> maintenance;
                DTPK::getInstance()->enableRouteDeltas(batch != 0, static_cast<uint8_t>(maintenance));
                done();
            } else if (command == "ROUTES_SEQ") {
                uint64_t now = 0;
                in >> now;
                hostsim::set_time_ms(now);
                auto routes = DTPK::getInstance()->getNeighbours();
                std::sort(routes.begin(), routes.end(),
                          [](const NeighborRecord &a, const NeighborRecord &b) {
                              return a.id < b.id;
                          });
                std::cout << "ROUTES_SEQ " << routes.size();
                for (const auto &route : routes) {
                    RoutingRecord details{};
                    const bool found = DTPK::getInstance()->getRouteDetails(
                        route.id, details);
                    std::cout << ' ' << route.id << ':' << route.from << ':'
                              << static_cast<unsigned>(route.distance) << ':'
                              << (found ? details.sequence : 0);
                }
                std::cout << '\n';
                done();
            } else if (command == "ROUTES") {
                uint64_t now = 0;
                in >> now;
                hostsim::set_time_ms(now);
                auto routes = DTPK::getInstance()->getNeighbours();
                std::sort(routes.begin(), routes.end(),
                          [](const NeighborRecord &a, const NeighborRecord &b) {
                              return a.id < b.id;
                          });
                std::cout << "ROUTES " << routes.size();
                for (const auto &r : routes) {
                    std::cout << ' ' << r.id << ':' << r.from << ':'
                              << static_cast<unsigned>(r.distance);
                }
                std::cout << '\n';
                done();
            } else if (command == "QUIT") {
                std::cout << "DONE\n" << std::flush;
                break;
            } else {
                std::cout << "ERR unknown-command\n";
                done();
            }
        } catch (const std::exception &e) {
            std::cout << "ERR " << e.what() << '\n';
            done();
        }
    }

    return 0;
}
