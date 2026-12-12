# Picopod Wi-Fi and USB

These builds let a computer or phone host a service on its own mesh address.
Use unique gateway node numbers from 1 to 254. Each node N owns
`10.77.N.0/24`. Other DTP nodes can still relay the encapsulated packets.

| Address | Endpoint |
| --- | --- |
| `10.77.N.1` | ESP32. ICMP echo, plus HTTP and UDP echo while its hotspot is active |
| `10.77.N.2` to `10.77.N.11` | Wi-Fi leases. Up to four clients can connect at once |
| `10.77.N.254` | One Linux computer over USB serial |

## Connect over Wi-Fi

1. Select **Scan for gateways** and connect to the nearby Heltec or watch over Bluetooth. Open **Wi-Fi** in the top bar.
2. For first setup, enable Wi-Fi on the watch and tap **Show password**. On a Heltec, open its USB console at 115200 baud after boot. Send `hotspot on`, then `hotspot key`. Keep the password private.
3. Tap **Refresh**. Enter the 16-character Wi-Fi password and select **Verify and save control key**. If the hotspot is off, select **Turn hotspot on** instead. Android Keystore stores a derived control key after confirmation. Use **Forget control key** to remove it from this phone.
4. On subsequent connections use **Turn hotspot on** or **Turn hotspot off**. Reset turns Wi-Fi off. After five minutes without Wi-Fi clients, the gateway shuts down the hotspot once pending messages finish.

### Manual access without the app

1. Enable **Wi-Fi hotspot** on the watch. On the Heltec Wireless Stick Lite V3 hold BOOT for 1.5 s after boot, or send `hotspot on` at 115200 baud with a newline.
2. Select **Show password** on the watch or send `hotspot key` on the local USB console. Each board generates and stores its own WPA2 password. Keep the console private.
3. Join `Picopod-N`. Stay connected if the OS warns that this network has no internet.
4. Open `http://10.77.N.1/` using the node number. The page shows your leased IP, routes, message receipt and latest incoming message. Text messages use normal confirmed DTP delivery, up to 220 UTF-8 bytes.
5. Turn off Wi-Fi with the switch, another BOOT hold or `hotspot off`. It starts off after reset and stops after five minutes without stations once any pending message finishes. Check with `hotspot status`.

DHCP sets the node as the default gateway. If a laptop keeps a different default route, add a route for the mesh. This example assumes node 4 and Linux interface wlan0.

```sh
sudo ip route add 10.77.0.0/16 via 10.77.4.1 dev wlan0
```

## Connect over USB on Linux

This works with the watch USB serial/JTAG port and the Heltec CP2102 bridge.
It needs Python 3, pyserial, iproute2 and Linux TUN access. Close the serial
monitor. Check the port first. Opening a Heltec port can reboot that node.

```sh
sudo python3 tools/mesh_usb.py /dev/ttyACM0
```

Use a Python interpreter with pyserial installed. Substitute the Heltec port such as
`/dev/ttyUSB0` when needed. The helper adds a temporary `dtpN` interface and
a route for `10.77.0.0/16`. It leaves the internet default route intact. Avoid a
conflicting VPN or LAN prefix. Ctrl-C removes the interface. A lost cable expires
on the board after 20 seconds. Wi-Fi can stay off on the USB gateway.

USB reaches **other** nodes. It does not bridge to the same board's local Wi-Fi
clients or local portal. It is an experimental serial tunnel, so a phone expecting
a USB Ethernet adapter cannot use it directly.

## Host an HTML page

Run a server on the client itself. For example, on a laptop connected by
USB to watch 6, serve only a dedicated public directory.

```sh
mkdir -p mesh-public
printf '<h1>Hello from node 6</h1>\n' > mesh-public/index.html
python3 -m http.server 8000 --bind 10.77.6.254 --directory mesh-public
```

From a phone on Heltec 4, browse to `http://10.77.6.254:8000/`. To host
on Wi-Fi instead, substitute the IP the dashboard shows for your client.
A lease can change after reconnection. Allow the chosen port in the host
firewall only for trusted peers. The firmware does not start a server on a
phone or laptop automatically.

Other checks from another node include `ping -c 1 -W 30 10.77.6.1` and
`curl --max-time 90 http://10.77.6.1/` with the remote hotspot enabled.
The node's UDP port 7777 echoes 1 to 128 bytes sent from a different port.
The remote HTTP page is a small node identifier. Only local Wi-Fi clients
get the interactive dashboard. An ordinary TCP or UDP server on a connected
client can use its own port.

## Limits

- This routes private IPv4 unicast inside `10.77.0.0/16`. There is no internet forwarding, NAT, discovery multicast, IPv6 or IP fragment reassembly.
- Use only a trusted mesh. WPA2 protects the local Wi-Fi hop. LoRa application traffic here has no end-to-end encryption or authentication. Other nodes can reach listening client services.
- Wi-Fi accepts IP packets up to 1500 bytes. DTP segments long packets. USB transmits at most 212 IP bytes per packet. Aim for UDP payloads up to 184 bytes on USB and short, self-contained web pages. Large pages, parallel downloads and short client timeouts can fail.
- The eight-frame queue can drop under load. A direct, single-frame TCP packet uses TCP recovery. Relayed packets, multipart messages and ordinary DTP traffic retain link retries. Pure ACKs wait up to 230 ms for data carrying the same ACK. Identical short TCP retries and repeated header-only SYNs are filtered for 5.5 seconds.
- Compile the ESP32 application with `DTP_WIFI_GATEWAY`. Call `DTPHotspot::begin(node)` once and `tick()` from the DTP loop owner. The supplied Bluetooth adapter dispatches IP-tagged messages before the ordinary chat callback. The RP2040 build does not provide a hotspot.

## Bench observations on 2026-12-12

One Heltec ran a temporary Wi-Fi client and HTTP server. The second Heltec
provided hotspot 4. Watch 6 connected to a Linux network namespace over USB.
Both gateways ran their actual SX1262 radios at SF8, 125 kHz and a 10% duty
limit. Client IPs were 10.77.4.2 and 10.77.6.254. Each row is a separate
single-hop observation with the final network code.

| Request | Observed time |
| --- | ---: |
| Wi-Fi client to Linux, ICMP echo | 3.40 s |
| Wi-Fi client to Linux, 13-byte UDP echo | 1.70 s |
| Wi-Fi client to Linux, HTTP 200, 28-byte HTML body | 5.7 s to data, 12.87 s including close |
| Linux to Wi-Fi client, HTTP 200, 17-byte HTML body | 6.14 s |
| Linux to Heltec 4, HTTP 200, 62-byte HTML body | 11.42 s |

Earlier mixed tests timed out. Short transfers still vary with traffic,
startup and radio availability. These runs show interoperability only.
They do not measure throughput, long-run loss or multi-hop latency. The
packet validation tests run in the native CMake suite. The TLA+ routing
specification does not cover this gateway or TCP.
