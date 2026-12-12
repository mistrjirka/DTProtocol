# DTProtocol v4 Bluetooth gateway

The ESP32 BLE gateway exposes DTProtocol application messages and route updates
to a phone without exposing MAC or LCMM framing.

## GATT service

| Purpose | UUID | Properties |
|---|---|---|
| Service | `4fafc201-1fb5-459e-8fcc-c5c9c331914b` | primary service |
| Messages | `beb5483e-36e1-4688-b7f5-ea07361b26a8` | read, write, write-without-response, notify |
| Route count | `beb5483e-36e1-4688-b7f5-ea07361b26a9` | read, notify; little-endian `uint16_t` |

Both notifying characteristics include a Client Characteristic Configuration
Descriptor (`0x2902`). The server requests ATT MTU 247 but sizes every outgoing
frame from the peer MTU actually recorded for the connection, capped at the
512-byte GATT attribute limit. Until negotiation,
it uses the Bluetooth default MTU 23 and therefore a 20-byte notification value.

All multi-byte integers below are little-endian. Every message starts with:

```text
u8  type
u16 message_id
u16 total_frame_length   # includes this five-byte header
```

The receiver must reject a frame whose encoded length differs from the actual
GATT value length.

## Phone to LoRa: type `0x01`

```text
header
u16 recipient_node_id    # zero is invalid/reserved for DTPK broadcast
u8  payload[]
```

The phone should use a normal GATT write for a short value and a prepared/long
write for a value larger than the negotiated ATT write payload. The ESP32 BLE
stack commits the complete long value before invoking the characteristic write
callback. DTProtocol sends a short payload in one LoRa packet and automatically
uses selective-repair multipart transfer for a larger payload.

The maximum accepted payload is `DTPK::maximumMessageSize()` (16 KiB by
default, configurable at compile time). BLE callbacks only copy validated-size
commands into a bounded queue. `Bluetooth::loop()` is the sole owner that calls
DTProtocol, so the Bluetooth host task cannot mutate the radio/protocol queues
concurrently.

## Delivery result: type `0x02`

```text
header
u16 original_phone_message_id
u8  success              # 0 or 1
u16 round_trip_ms
```

This is a DTProtocol end-to-end result, not merely a one-hop radio ACK.

## LoRa to phone, short: type `0x03`

```text
header
u16 sender_node_id
u8  payload[]
```

This form is used when the complete payload fits in one notification at the
currently negotiated ATT MTU.

## LoRa to phone, fragmented: type `0x05`

```text
header                     # same message_id on every fragment
u16 sender_node_id
u16 complete_payload_length
u16 payload_offset
u8  payload_chunk[]
```

Chunks are generated just before transmission using `min(peer_mtu - 3, 512)`, not queued
as a burst sized for a hoped-for MTU. One notification is submitted every 30 ms
to avoid unbounded Bluedroid backlog. The client reassembles by
`(sender_node_id, message_id)` and places each chunk at `payload_offset`.

## Paged route list: type `0x04`

```text
header
u16 complete_route_count
u16 first_route_index
u8  included_count
repeat included_count times:
    u16 destination_node_id
    u16 hop_distance
```

Every page fits the actual peer MTU. At the default MTU 23, two routes fit per
page; at MTU 247, 58 fit. The separate route-count characteristic contains the
same complete count. A page beginning at index zero replaces the client's old
snapshot. An in-progress snapshot runs to completion before a new table is
captured. Periodic updates and route changes set a pending-refresh flag; after
completion the next snapshot contains the latest table, not intermediate tables.
This prevents the five-second refresh timer from restarting large snapshots
before their final pages can be sent.

## Transfer deadlines

The gateway passes **60,000 ms as the requested timeout** to
`DTPK::sendPacket()`. The multipart path already increases this value using the
fragment count and route length. With the current constants in `DTPK.h`, its
minimum is:

```text
minimum_ms = 20,000
           + (fragment_count + 1) * 20,000
           + (2 * max(route_hops, 1) + 1) * 10,000

effective_ms = min(INT32_MAX, max(requested_ms, minimum_ms))
```

The fragment count follows the transmitted representation after any automatic
compression. For example, 4096 uncompressed bytes use 18 fragments. Over three
hops the minimum is **470,000 ms**, even though the gateway requests 60,000 ms.
The 60-second argument is therefore not a hard deadline for that transfer.

The original short observation of these benchmark cases ended after 70.1 s
without an end-to-end result. That observation did not establish failure. See
[`docs/audit/MEASUREMENTS.md`](docs/audit/MEASUREMENTS.md) for the corrected
measurements through the effective multipart budget.

The audited Android client waits **90 seconds from queuing the request**. After
that it shows **delivery unknown** and removes the request from its active result
map. This does not cancel the gateway transfer. The transfer can still finish,
and a later result does not change that displayed unknown state. The app does
not resend automatically. The laptop client also defaults to a 90-second wait
and has an explicit `--ack-timeout` option.

One ATT write is not necessarily one LoRa frame. At MTU247 the Android client can
send 237 application bytes, while the DTPK single-frame limit is 233 bytes.
Incompressible 234–237-byte messages therefore use multipart transport. At three
hops, two fragments have a **150,000 ms minimum** in the existing calculation.

Direct DTPK callers can already set the requested timeout argument, subject to
the multipart minimum above. No new adaptive calculation or timeout default is
introduced by this audit. A future client contract could expose the effective
transport deadline, or make the client's result-wait limit explicit, so the
client can wait for the full operation instead of treating its own observation
limit as a transport failure.

## Queue and connection behavior

- Callback-to-loop writes: two complete commands, plus eight negative-result IDs.
- Pending LoRa-to-phone messages: four logical messages. Payloads are fragmented
  lazily, so a 16 KiB message does not create thousands of tiny heap objects at
  MTU 23.
- Control notifications: 32; delivery ACKs have priority over route pages.
- Notifications remain queued until the client enables the CCCD.
- All pending traffic is discarded on disconnect, and advertising restarts after
  250 ms.
- `BluetoothDiagnostics` exposes dropped-write, inbound-message and control-frame
  counters for device diagnostics.

## Laptop smoke-test client

```bash
python -m pip install bleak
python tools/dtpk_ble_client.py --name DTPK-LoraWatch --listen
python tools/dtpk_ble_client.py \
  --name DTPK-StickLiteV3 --recipient 3 --text 'hello over LoRa'
```

The client validates frame lengths, reassembles application fragments and paged
route snapshots, and waits for the DTProtocol end-to-end result.

## Optional gateway role

Write type `0x06` with a nonzero request ID, length 6 and one byte. Use 255 to
read, 0 for stationary relay or 1 for mobile endpoint. Notification `0x07`
echoes the request ID with length 6 and the applied value (0 or 1). The status
confirms local configuration only. Route withdrawal takes time. A failed ACK
or timeout means the role is unknown. A client must query again before editing.
Old gateways may reject the query. Chat remains available.

The role survives a phone disconnect. Reboot restores relay mode. Any client
with gateway write access can change this setting. Use on trusted test devices.
The switch does not change discovery intervals or the LoRa packet format.

## Wi-Fi hotspot control (ESP32 gateways)

Use a fresh nonzero request ID per operation. All frames fit an ATT MTU of
23. Type 8 with length 6 and payload 255 queries the current state. Type 9
returns the same ID and length 20. The payload is the node number (one byte),
`(result << 1) | active`, the station count and a new 12-byte challenge.
Results are 0 for success, 1 for invalid or expired authorization, 2 for
unavailable or failed startup and 3 for a pending message. Read the actual
state even on failure. Query again after a timeout.

To switch power, write type 8 with length 20, one byte (0 off or 1 on)
and a 14-byte tag. Use HMAC-SHA256 with the 16 ASCII password bytes as key
and the ASCII string `Picopod hotspot control v1` (no terminator) as data.
Use that digest as the key for HMAC-SHA256 over the first six request bytes,
the one-byte node number and the challenge. Send the first 14 digest bytes.
Each reply replaces the challenge. It expires after 120 seconds. Query again
after a local power change or reconnect. Anyone who knows the Wi-Fi password
can control this hotspot. This mechanism only authenticates power requests.
