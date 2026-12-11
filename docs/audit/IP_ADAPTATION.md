# Linux, Wi-Fi and compressed IP over DTP

Status: design analysis, 2026-12-11. No TUN adapter or IP wire mode has been
implemented in this audit. Actual protocol measurements are in
[MEASUREMENTS.md](MEASUREMENTS.md).

## Recommendation

Keep native DTP messages for the watch, sensors, chat and commands. Add an
optional routed Linux TUN interface for programs that need ordinary IP sockets.
Use a shared header-compression profile for known IPv6/UDP flows. A local
Wi-Fi gateway can expose either interface without providing Internet access.

This retains the message API on small devices and lets selected Linux programs
address nodes in the LoRa network without carrying a whole Ethernet LAN.

## What already exists

DTP routes by 16-bit node ID, sends messages rather than a byte stream,
acknowledges radio hops, supports end-to-end message acknowledgment, suppresses
duplicate application messages, fragments large messages, selectively repairs
missing fragments and compresses payloads when that saves estimated airtime.

Those features overlap with TCP, but are not a TCP replacement. The library has
no socket port namespace, stream ordering across independent messages, TCP
sequence/window state or TCP congestion-control algorithm. A successful DTP
message also does not mean an arbitrary remote operation completed.

TCP provides a reliable ordered byte stream with flow and congestion control.
Header compression must preserve its state and semantics. Removing that state
requires a gateway that terminates TCP and starts a different transport.
See [RFC 9293](https://www.rfc-editor.org/rfc/rfc9293.html).

## Feasible modes

| Mode | On the LoRa link | Linux/Wi-Fi compatibility | Main cost |
| --- | --- | --- | --- |
| Native DTP services | Service identifier and application message | Local client or gateway API | Least wire overhead, application integration |
| Routed uncompressed IP | Complete IP datagram inside DTP | Ordinary UDP/TCP/ICMP sockets | Headers, control traffic and fragmentation |
| Routed compressed IP | Context/rule identifier plus non-derivable fields | Same IP packets reconstructed at peer | Context, fallback and restart handling |
| TCP stream proxy | Stream ID, ordered chunks, credit and close state | Selected proxied connections | New stream transport and changed failure semantics |

TUN exchanges IP packets with userspace. TAP exchanges Ethernet frames. TUN fits
this routed mesh and avoids Ethernet broadcast/ARP traffic.
See [Linux TUN/TAP](https://docs.kernel.org/networking/tuntap.html).

A Linux adapter would map an IP address to a DTP node and frame packets over USB
or a local Wi-Fi socket to the radio gateway. The current text-oriented serial
interface is not that binary packet interface. It needs framing, length checks,
bounded queues and backpressure. Wi-Fi clients can instead use native services.

## Header budget

The 255-byte radio frame spends 8 bytes on MAC, 3 on LCMM and 11 on DTP, leaving
**233 application bytes** for single-frame data. Multipart adds three bytes and
carries **230 bytes per fragment**.

This table assumes no IP/TCP options, encryption or proposed mode/service prefix.
ACKs, retries, LoRa preamble and synchronization traffic are additional.
A real adapter must also budget its dispatch and context identifiers.

| Mode inside DTP | Additional header bytes | Application bytes in one full frame |
| --- | ---: | ---: |
| Native opaque message | 0 | 233 |
| IPv4 + UDP | 28 | 205 |
| IPv6 + UDP | 48 | 185 |
| IPv4 + TCP, minimum headers | 40 | 193 |
| IPv6 + TCP, minimum headers | 60 | 173 |
| Favorable IPv6/UDP IPHC profile | 6 | 227 |
| Proposed fixed-flow SCHC-style profile | 3 | 230 |

Minimum IP/transport sizes follow
[RFC 791](https://www.rfc-editor.org/rfc/rfc791.html),
[RFC 768](https://www.rfc-editor.org/rfc/rfc768.html),
[RFC 8200](https://www.rfc-editor.org/rfc/rfc8200.html) and RFC 9293.

### IPv6/UDP compression

[RFC 6282](https://www.rfc-editor.org/rfc/rfc6282.html) defines IPHC for
6LoWPAN. Under favorable address/context assumptions, two IPv6 bytes plus one
UDP encoding byte, one byte for two compact ports and two checksum bytes total
six bytes. Ports must fit the compact range and other fields must be derivable.
This is not a six-byte guarantee for arbitrary UDP packets, nor does DTP
automatically become an IEEE 802.15.4/6LoWPAN link.

[RFC 8724](https://www.rfc-editor.org/rfc/rfc8724.html) defines SCHC compression
using a shared static context. A proposed fixed-flow profile could carry one
rule byte and two UDP checksum bytes if all other fields are reconstructed.
Three bytes is a profile estimate, not a universal standard header size. The
framework is radio-independent and its fragmentation is optional, allowing DTP
to supply fragmentation.

The [LoRaWAN profile, RFC 9011](https://www.rfc-editor.org/rfc/rfc9011.html),
is specific to LoRaWAN. This mesh needs its own mapping and conformance tests.

Use versioned contexts at both endpoints. Unknown contexts require an explicit
error or raw-IP fallback. Preserve the UDP checksum initially. Generic DTP
payload compression is separate and cannot substitute for correct shared
header rules, especially with encrypted or incompressible data.

### Calculated airtime

For a 32-byte application message, SF9/BW125/CR4/7 gives:

| Mode | Radio frame bytes | DATA airtime only |
| --- | ---: | ---: |
| Native DTP | 54 | 455.680 ms |
| IPv4/UDP | 82 | 627.712 ms |
| IPv6/UDP | 102 | 742.400 ms |
| Favorable six-byte encoding | 60 | 484.352 ms |
| Proposed three-byte encoding | 57 | 455.680 ms |

These are equation results, not device measurements. They omit dispatch bytes,
CCA, ACKs and retries, and assume generic payload compression leaves the packet
unchanged. LoRa rounds into symbol groups, so one fewer byte does not always save
airtime. The three-byte example saves about 39% of DATA airtime against full
IPv6/UDP, not necessarily 39% of complete transaction time.

## Measured useful bandwidth

Production C++ in the timed simulator delivered 4096-byte random messages at:

| Path | Independent random loss | Useful application bytes/s |
| --- | ---: | ---: |
| One hop | 0% | 91.8–114.7 |
| One hop | 5% | 85.4–89.7 |
| Three hops | 0% | 28.5–29.6 |
| Three hops | 5% | 23.0–24.5 |

Repeated text achieved 803–819 original bytes/s over one hop and 229–258 over
three hops without injected random loss. Those values count decompressed data.

Runs use two seeds, one serial source, SF9/BW125/CR4/7, no collision model and no
regulatory duty throttling. Control traffic, retries and result waits are
included. They do not measure saturated multi-source capacity, physical flash
delays, receiver sensitivity or deployment airtime. The 433 MHz/SF8 RP2040 board
uses a different profile.

Compression helps small packets and fragment thresholds. Large random transfers
remain limited by control traffic, acknowledgments, half-duplex scheduling and
retransmissions.

## MTU, buffering and reliability

IPv6 requires at least a 1280-byte link MTU. Handle smaller radio frames below IP,
rather than advertising a 233-byte IPv6 MTU.
See [RFC 8200 section 5](https://www.rfc-editor.org/rfc/rfc8200.html#section-5).

An uncompressed 1280-byte IP packet takes six 230-byte DTP fragments before
ACKs/retries. The 16 KiB message limit is sufficient, but only one local multipart
send is active, only two receive assemblies are available, and local pending
transactions are bounded. Apply backpressure instead of building minute-long
queues.

Passing `dtpkAck=false` does not remove all end-to-end machinery. Single-frame
messages can omit DTP ACK. Multipart messages still use internal ACK/status for
selective repair and suppress the public callback when not requested.

For TCP compatibility, retain TCP acknowledgment/recovery semantics. Compare
bounded link retries with the current message retry policy before changing
either. Nested recovery can create long stalls and duplicate work.
[RFC 3366](https://www.rfc-editor.org/rfc/rfc3366.html) discusses these interactions.
Establish correctness and measure latency before adding a best-effort multipart
mode.

The gateway's 60,000 ms argument is a requested timeout, not a hard multipart
cutoff. DTP raises it by payload size and route length. For 4096 uncompressed
bytes over three hops, the current lower bound is 470,000 ms. Clients need a
separate response wait and an unknown-delivery state when their wait ends first.
See the corrected gateway-profile observations in MEASUREMENTS.md.

## Why not start with a TCP proxy?

A proxy can eliminate IP/TCP headers on the radio segment, but must supply stream
IDs, ordering, credit, closure, reconnect handling and durable acceptance rules.
A local TCP ACK confirms local proxy acceptance, not receipt by the remote TCP
peer. See [RFC 3135](https://www.rfc-editor.org/rfc/rfc3135.html).

Standard TCP header compression exists, for example
[ROHC-TCP, RFC 6846](https://www.rfc-editor.org/rfc/rfc6846.html). It needs more
state and loss/reordering recovery than fixed UDP flows. It is not a universal
one-byte wrapper. Neither approach is the smallest first step here.

## Proposed implementation order

1. Define a versioned service/IP envelope and binary gateway transport.
2. Implement routed TUN, raw-IP fallback and bounded queues.
3. Validate local UDP/ICMP, then a small TCP stream between Linux endpoints.
4. Add fixed-flow IPv6/UDP compression and byte-exact round-trip checks.
5. Measure airtime, useful bytes, tail latency, memory and recovery with loss,
   restarts, changing routes and competing senders on actual devices.
6. Add a stream proxy only for an application that needs it.

Keep ordinary watch/sensor traffic native. No public Internet path is required.
