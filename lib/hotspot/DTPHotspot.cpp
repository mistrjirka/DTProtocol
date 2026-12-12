#if defined(DTP_WIFI_GATEWAY) && defined(ARDUINO_ARCH_ESP32)
#include <Arduino.h>
#include <Preferences.h>
#include <mbedtls/base64.h>
#include <mbedtls/md.h>
#include <mbedtls/platform_util.h>
#include <BluetoothProtocol.h>
#include <esp_wifi.h>
#include <esp_wifi_default.h>
#include <esp_http_server.h>
#include <esp_netif.h>
#include <esp_netif_net_stack.h>
#include <lwip/etharp.h>
#include <lwip/tcpip.h>
#include <lwip/ip4.h>
#include <lwip/sockets.h>
#include <atomic>
#include <mutex>
#include <string>
#include <DTPK.h>
#include <DTPHotspot.h>
#include <MeshIP.h>
#include "portal.h"

namespace DTPHotspot {
namespace {
using namespace MeshIP;
uint16_t me;
char ssid[28], ip[20], key[17];
netif mesh;
esp_netif_t *wifi;
netif *lan;
netif_input_fn normalInput;
netif_output_fn normalOutput;
httpd_handle_t http;
std::atomic<bool> enabled{false};
std::atomic<unsigned> drops{0}, sent{0}, received{0};
unsigned associated;
uint32_t lastStation, lastPoll, lastSnapshot;
bool ready;
uint8_t challenge[12];
bool controlPending;
uint32_t controlAt;
QueueHandle_t outbox;
uint32_t lastSend;
struct Packet {
    uint16_t len;
    uint8_t bytes[head + MTU];
};
struct Request {
    uint16_t target = 0;
    uint16_t length = 0;
    char data[221]{};
};
std::mutex lock;
using Guard = std::lock_guard<std::mutex>;
Request request;
std::string snapshot = "{}", result, inbox;
bool occupied;
uint32_t session;
int echoSocket = -1;

// USB uses the existing console on both native USB and CP2102 boards.
// The Linux peer renews its lease every 5 s. A detached cable must not
// leave an active forwarding path or prevent offline sleep indefinitely.
bool usbEnabled, trace;
uint32_t lastUsb;
constexpr unsigned usbMtu=212;
constexpr unsigned usbHost=254;

uint32_t crc(const uint8_t *p,size_t n)
{
    uint32_t v=~0u;
    while (n--) {
        v^=*p++;
        for (int i=0;i<8;i++) v=(v>>1)^((v&1)?0xedb88320u:0);
    }
    return ~v;
}

void usbReceive(const char *line)
{
    if (!tethered() || strlen(line)<10 || line[8]!=' ') return;
    char *end=nullptr;
    auto check=strtoul(line,&end,16);
    if (end!=line+8) return;
    auto *frame=static_cast<Packet *>(malloc(sizeof(Packet)));
    if (!frame) { ++drops; return; }
    size_t n=0;
    uint8_t *p=frame->bytes+head;
    const auto *str=reinterpret_cast<const unsigned char *>(line+9);
    if (mbedtls_base64_decode(p,usbMtu,&n,str,strlen(line+9)) || n<20 ||
        check!=crc(p,n) || p[15]!=usbHost || !valid(p,n,me,p[18])) {
        free(frame);
        ++drops;
        return;
    }
    frame->len=n;
    memcpy(frame->bytes,tag,head);
    forward(p);
    if (xQueueSend(outbox,&frame,0)!=pdTRUE) { free(frame); ++drops; }
}

void usbDeliver(const uint8_t *p,size_t n)
{
    // One write keeps radio diagnostics out of the encoded packet.
    auto *line=static_cast<char *>(malloc(24+4*((n+2)/3)));
    if (!line) { ++drops; return; }
    size_t len=0;
    int pos=sprintf(line,"@dtp %08lx ",static_cast<unsigned long>(crc(p,n)));
    if (!mbedtls_base64_encode(reinterpret_cast<uint8_t *>(line+pos),
                               4*((n+2)/3)+1,&len,p,n)) {
        line[pos+len]='\n';
        if (Serial.write(reinterpret_cast<uint8_t *>(line),pos+len+1)!=pos+len+1) ++drops;
    } else ++drops;
    free(line);
}

void logPacket(const char *dir,const uint8_t *p,size_t len)
{
    if (trace) Serial.printf("IP %s %u.%u -> %u.%u type=%u size=%u flags=%02x\n",
        dir,p[14],p[15],p[18],p[19],p[9],unsigned(len),p[9]==6?p[33]:0);
}

// The Wi-Fi and lwIP callbacks only copy to a bounded queue. DTP calls
// stay on the main loop, including completion and BLE dispatch.
err_t enqueue(pbuf *buf, unsigned skip, bool routed)
{
    if (!buf || buf->tot_len < skip+20 || buf->tot_len > skip+MTU) return ERR_VAL;
    auto *frame = static_cast<Packet *>(malloc(sizeof(Packet)));
    if (!frame) { ++drops; return ERR_MEM; }
    frame->len = buf->tot_len - skip;
    uint8_t *ip4 = frame->bytes + head;
    memcpy(frame->bytes,tag,head);
    if (pbuf_copy_partial(buf,ip4,frame->len,skip) != frame->len ||
        !valid(ip4,frame->len,me,ip4[18]) || (routed ? (ip4[15]==1 || ip4[15]==usbHost) : ip4[15]!=1)) {
        free(frame);
        ++drops;
        return ERR_RTE;
    }
    if (routed) forward(ip4);
    if (xQueueSend(outbox,&frame,0) != pdTRUE) {
        ++drops;
        free(frame);
        return ERR_MEM;
    }
    return ERR_OK;
}

err_t output(netif *, pbuf *p, const ip4_addr_t *) { return enqueue(p,0,false); }

err_t meshInit(netif *n)
{
    n->name[0]='d'; n->name[1]='t';
    n->mtu=212; // TCP advertises a small receive MSS. DTP can still carry 1500 bytes.
    n->output=output;
    return ERR_OK;
}

// ESP-IDF may select the AP by source address for local TCP/UDP replies.
// Route replies for a different node back to LoRa, never ARP on Wi-Fi.
err_t lanOutput(netif *n,pbuf *p,const ip4_addr_t *dest)
{
    if (ip4_addr1(dest)==10 && ip4_addr2(dest)==77 && ip4_addr3(dest)!=me)
        return enqueue(p,0,false);
    return normalOutput(n,p,dest);
}

err_t lanInput(pbuf *p, netif *n)
{
    uint8_t h[34];
    if (enabled && pbuf_copy_partial(p,h,sizeof(h),0)==sizeof(h) &&
        h[12]==8 && h[13]==0 && h[30]==10 && h[31]==77 && h[32]!=me) {
        enqueue(p,14,true);
        pbuf_free(p);
        return ERR_OK;
    }
    return normalInput(p,n);
}

struct Setup {
    SemaphoreHandle_t done;
    bool ok;
};
void initStack(void *arg)
{
    auto &s=*static_cast<Setup *>(arg);
    ip4_addr_t addr, mask, gw;
    IP4_ADDR(&addr,10,77,me,1);
    IP4_ADDR(&mask,255,255,0,0);
    ip4_addr_set_zero(&gw);
    s.ok=netif_add(&mesh,&addr,&mask,&gw,nullptr,meshInit,tcpip_input)!=nullptr;
    if (s.ok) {
        netif_set_up(&mesh);
        netif_set_link_up(&mesh);
    }
    xSemaphoreGive(s.done);
}

void deliver(void *arg)
{
    auto *p=static_cast<pbuf *>(arg);
    auto *data=static_cast<uint8_t *>(p->payload);
    if (data[19]==1) {
        // ip4_input takes ownership. Services see the actual source address.
        ip4_input(p,&mesh);
        return;
    }
    if (enabled && lan && netif_is_up(lan)) {
        ip4_addr_t dest;
        IP4_ADDR(&dest,10,77,me,data[19]);
        if (etharp_output(lan,p,&dest)!=ERR_OK) ++drops;
    } else ++drops;
    pbuf_free(p);
}

// Allow a TCP data segment to carry the immediately preceding ACK.
// Never change bytes or invent acknowledgments. Retries with the same
// TCP header and payload may wait behind the original on this slow link.
bool repeatTcp(const uint8_t *p,size_t n,bool remember)
{
    struct Recent { uint32_t when; uint16_t length; uint8_t bytes[212]; };
    static Recent seen[6]{};
    static unsigned cursor;
    if (p[9]!=6 || n>212 || (!(p[33]&2) && n==20u+4u*(p[32]>>4))) return false;
    const auto now=millis();
    if (remember) {
        auto &slot=seen[cursor++%6];
        slot.when=now;
        slot.length=n;
        memcpy(slot.bytes,p,n);
    } else {
        for (const auto &slot:seen)
            if (slot.length==n && now-slot.when<5500 && MeshIP::sameTcp(p,slot.bytes,n))
                return true;
    }
    return false;
}

void pump()
{
    static Packet *pending;
    static uint32_t since;
    if (uint32_t(millis()-lastSend)<140) return;
    if (!pending) {
        if (xQueueReceive(outbox,&pending,0)!=pdTRUE) return;
        since=millis();
    }
    auto *frame=pending;
    uint8_t *data=frame->bytes+head;
    if (MeshIP::pureAck(data,frame->len)) {
        Packet *next=nullptr;
        if (xQueuePeek(outbox,&next,0)==pdTRUE) {
            if (MeshIP::carriesAck(data,frame->len,next->bytes+head,next->len)) {
                free(frame);
                pending=nullptr;
                return;
            }
        } else if (uint32_t(millis()-since)<230) return;
    }
    pending=nullptr;
    const unsigned dst=data[18];
    if (data[15]==usbHost ? !tethered() : (!enabled && data[15]!=1)) {
        free(frame);
        ++drops;
        return;
    }
    if (repeatTcp(data,frame->len,false)) { free(frame); return; }
    logPacket("tx",data,frame->len);
    lastSend=millis();
    auto id=DTPK::getInstance()->sendPacketWithFlags(dst,frame->bytes,head+frame->len,
        30000,DTPK_FLAG_NONE,false,[](uint8_t ok,uint16_t) { if (!ok) ++drops; },data[9]==6);
    if (id) {
        repeatTcp(data,frame->len,true);
        ++sent;
    }
    free(frame);
}

std::string quote(const uint8_t *data,size_t size)
{
    std::string s="\"";
    for (size_t i=0;i<size;++i) {
        unsigned char c=data[i];
        if (c=='"' || c=='\\') s+='\\';
        s+=c<32?' ':char(c);
    }
    return s+'"';
}
bool localClient(httpd_req_t *r, char *peer)
{
    sockaddr_storage storage{};
    socklen_t len=sizeof(storage);
    if (getpeername(httpd_req_to_sockfd(r),reinterpret_cast<sockaddr *>(&storage),&len)) return false;
    in_addr addr{};
    if (storage.ss_family == AF_INET) addr=reinterpret_cast<sockaddr_in *>(&storage)->sin_addr;
    else if (storage.ss_family == AF_INET6) {
        const auto &v6=reinterpret_cast<sockaddr_in6 *>(&storage)->sin6_addr;
        static const uint8_t mapped[12]={0,0,0,0,0,0,0,0,0,0,255,255};
        if (memcmp(v6.s6_addr,mapped,12)) return false;
        memcpy(&addr,v6.s6_addr+12,4);
    } else return false;
    inet_ntop(AF_INET,&addr,peer,16);
    return enabled && ((ntohl(addr.s_addr)>>8)==(0x0a4d00u+me));
}
esp_err_t respond(httpd_req_t *r,const char *type,const char *s,const char *status="200 OK")
{
    httpd_resp_set_status(r,status);
    httpd_resp_set_type(r,type);
    httpd_resp_set_hdr(r,"Cache-Control","no-store");
    httpd_resp_set_hdr(r,"Connection","close");
    httpd_resp_sendstr(r,s);
    return ESP_FAIL; // HTTPD closes the socket after serving the response.
}
esp_err_t handle(httpd_req_t *r)
{
    char peer[16]{},host[40]{};
    bool local=localClient(r,peer);
    if (!local) {
        if (r->method!=HTTP_GET || strcmp(r->uri,"/")) return ESP_FAIL;
        // A single short write fits the mesh TCP MSS. Splitting headers
        // and body here costs an extra radio turn on small receive windows.
        char body[96],line[176];
        int n=snprintf(body,sizeof(body),"<title>Picopod</title><h1>Node %u</h1><p>%s via LoRa</p>",me,ip);
        if (n<0 || size_t(n)>=sizeof(body)) return ESP_FAIL;
        int len=snprintf(line,sizeof(line),"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\nContent-Length: %d\r\n\r\n%s",n,body);
        if (len>0 && size_t(len)<sizeof(line)) {
            int fd=httpd_req_to_sockfd(r);
            for (int off=0;off<len;) {
                int wrote=send(fd,line+off,len-off,0);
                if (wrote<=0) break;
                off+=wrote;
            }
        }
        return ESP_FAIL;
    }
    if (httpd_req_get_hdr_value_str(r,"Host",host,sizeof(host))!=ESP_OK ||
        (strcmp(host,ip) && std::string(host)!=std::string(ip)+":80")) return ESP_FAIL;
    if (!strcmp(r->uri,"/")) return respond(r,"text/html; charset=utf-8",portal);
    if (!strcmp(r->uri,"/api/state")) {
        std::string s;
        {
            Guard guard(lock);
            s=snapshot;
            s.pop_back();
            s+=",\"client\":\""+std::string(peer)+"\",\"delivery\":\""+result+
               "\",\"busy\":"+(occupied?"true":"false")+",\"inbox\":"+
               (inbox.empty()?"null":inbox)+"}";
        }
        return respond(r,"application/json",s.c_str());
    }
    char header[8]{},query[20]{},extra;
    unsigned target;
    if (r->method!=HTTP_POST ||
        httpd_req_get_hdr_value_str(r,"X-Picopod",header,sizeof(header))!=ESP_OK ||
        strcmp(header,"1") || httpd_req_get_url_query_str(r,query,sizeof(query))!=ESP_OK ||
        sscanf(query,"to=%5u%c",&target,&extra)!=1 || !target || target==me || target>65535 ||
        !r->content_len || r->content_len>220)
        return respond(r,"text/plain","Invalid message","400 Bad Request");
    Request msg;
    msg.target=target;
    while (msg.length<r->content_len) {
        int count=httpd_req_recv(r,msg.data+msg.length,r->content_len-msg.length);
        if (count<=0) return ESP_FAIL;
        msg.length+=count;
    }
    if (memchr(msg.data,0,msg.length)) return respond(r,"text/plain","Text only","400 Bad Request");
    bool accepted=false;
    {
        Guard guard(lock);
        if (!occupied && enabled) {
            occupied=true;
            request=msg;
            result="Queued";
            accepted=true;
        }
    }
    return accepted ? respond(r,"text/plain","Queued","202 Accepted") :
                      respond(r,"text/plain","Busy","409 Conflict");
}

bool openServer()
{
    httpd_config_t cfg=HTTPD_DEFAULT_CONFIG();
    cfg.stack_size=5120;
    cfg.max_open_sockets=4;
    cfg.lru_purge_enable=true;
    cfg.recv_wait_timeout=12;
    cfg.send_wait_timeout=12;
    if (httpd_start(&http,&cfg)!=ESP_OK) return false;
    for (auto *path : {"/","/api/state","/api/send"}) {
        httpd_uri_t u{};
        u.uri=path;
        u.method=!strcmp(path,"/api/send")?HTTP_POST:HTTP_GET;
        u.handler=handle;
        if (httpd_register_uri_handler(http,&u)!=ESP_OK) return false;
    }
    return true;
}
void sendText()
{
    Request msg;
    {
        Guard guard(lock);
        if (!request.target) return;
        msg=request;
        request=Request{};
    }
    const uint32_t sid=session;
    const unsigned dst=msg.target;
    auto id=DTPK::getInstance()->sendPacket(dst,reinterpret_cast<uint8_t *>(msg.data),msg.length,
        60000,true,[sid,dst](uint8_t ok,uint16_t ms){
            if (session!=sid) return;
            char text[64];
            if (ok) snprintf(text,sizeof(text),"Delivered to #%u in %u ms",dst,ms);
            else snprintf(text,sizeof(text),"Delivery failed to #%u",dst);
            Guard guard(lock);
            occupied=false;
            result=text;
        });
    if (id) {
        Guard guard(lock);
        if (occupied) result="Waiting for receipt";
    }
}
void publish()
{
    char buf[150];
    snprintf(buf,sizeof(buf),"{\"node\":%u,\"tx\":%u,\"rx\":%u,\"drops\":%u,\"routes\":[",
             me,sent.load(),received.load(),drops.load());
    std::string data=buf;
    unsigned count=0;
    for (const auto &r:DTPK::getInstance()->getNeighbours()) {
        if (count>=255) break;
        snprintf(buf,sizeof(buf),"%s[%u,%u,%u]",count?",":"",r.id,r.from,r.distance);
        data+=buf;
        ++count;
    }
    data+="]}";
    Guard guard(lock);
    snapshot.swap(data);
}
// An opt-in application-level echo service for verifying UDP across a link.
// Restrict echo to small requests and avoid replying to another echo server.
void udpService()
{
    if (echoSocket<0) return;
    sockaddr_in peer{};
    socklen_t len=sizeof(peer);
    uint8_t bytes[129];
    int n=recvfrom(echoSocket,bytes,sizeof(bytes),MSG_DONTWAIT,
                   reinterpret_cast<sockaddr *>(&peer),&len);
    if (n>0 && n<=128 && ntohs(peer.sin_port)!=7777 &&
        (ntohl(peer.sin_addr.s_addr)>>16)==0x0a4d)
        sendto(echoSocket,bytes,n,MSG_DONTWAIT,reinterpret_cast<sockaddr *>(&peer),len);
}

bool configureNetwork()
{
    if (!wifi) {
        wifi=esp_netif_create_default_wifi_ap();
        if (!wifi) return false;
        lan=static_cast<netif *>(esp_netif_get_netif_impl(wifi));
        if (!lan) return false;

    }
    esp_netif_ip_info_t info{};
    IP4_ADDR(&info.ip,10,77,me,1);
    info.gw=info.ip;
    IP4_ADDR(&info.netmask,255,255,255,0);
    esp_netif_dhcps_stop(wifi);
    if (esp_netif_set_ip_info(wifi,&info)!=ESP_OK) return false;
    dhcps_lease_t lease{};
    lease.enable=true;
    IP4_ADDR(&lease.start_ip,10,77,me,2);
    IP4_ADDR(&lease.end_ip,10,77,me,11);
    if (esp_netif_dhcps_option(wifi,ESP_NETIF_OP_SET,ESP_NETIF_REQUESTED_IP_ADDRESS,
                               &lease,sizeof(lease))!=ESP_OK) return false;
    auto err=esp_netif_dhcps_start(wifi);
    return err==ESP_OK || err==ESP_ERR_ESP_NETIF_DHCP_ALREADY_STARTED;
}

bool loadKey()
{
    Preferences prefs;
    if (!prefs.begin("mesh-ap",false)) return false;
    bool ok=prefs.isKey("key") && prefs.getString("key",key,sizeof(key))>0 && strlen(key)==16;
    if (!ok) {
        static const char digits[]="ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
        for (size_t i=0;i<16;++i) key[i]=digits[esp_random() & 31];
        key[16]=0;
        ok=prefs.putString("key",key)==16;
    }
    prefs.end();
    return ok;
}
// Only a derived signing key is needed on the phone. The existing per-board
// random Wi-Fi password is never included in a GATT value or notification.
bool authorized(const uint8_t *frame)
{
    if (!controlPending || uint32_t(millis()-controlAt) >= 120000u) return false;
    controlPending = false;
    if (!active() && !loadKey()) return false;
    const auto *md = mbedtls_md_info_from_type(MBEDTLS_MD_SHA256);
    static const uint8_t context[] = "Picopod hotspot control v1";
    uint8_t input[19], secret[32], digest[32];
    memcpy(input,frame,6);
    input[6]=uint8_t(me);
    memcpy(input+7,challenge,sizeof(challenge));
    const bool ok = md && !mbedtls_md_hmac(md,reinterpret_cast<uint8_t *>(key),16,
                                          context,sizeof(context)-1,secret) &&
                    !mbedtls_md_hmac(md,secret,sizeof(secret),input,sizeof(input),digest);
    if (!active()) mbedtls_platform_zeroize(key,sizeof(key));
    volatile uint8_t mismatch=0;
    if (ok) for (unsigned i=0;i<14;++i) mismatch |= digest[i]^frame[6+i];
    mbedtls_platform_zeroize(secret,sizeof(secret));
    mbedtls_platform_zeroize(digest,sizeof(digest));
    return ok && mismatch==0;
}
} // namespace

void resetControl() { controlPending=false; }

void control(uint8_t *frame)
{
    // Called only by the loop owner, never from the GATT callback.
    uint8_t result=0;
    if (!ready) result=2;
    else if (frame[5]!=BLE_HOTSPOT_QUERY) {
        if (!authorized(frame)) result=1;
        else if (frame[5]) { if (!start()) result=2; }
        else if (busy()) result=3;
        else stop();
    }
    frame[0]=BLE_MSG_TYPE_HOTSPOT_STATUS;
    frame[3]=20;
    frame[4]=0;
    frame[5]=uint8_t(me);
    frame[6]=(result<<1) | (active()?1:0);
    frame[7]=active()?uint8_t(clients()):0;
    esp_fill_random(challenge,sizeof(challenge));
    memcpy(frame+8,challenge,sizeof(challenge));
    controlAt=millis();
    controlPending=ready;
}

bool begin(uint16_t node)
{
    if (ready) return true;
    if (!validNode(node)) return false;
    me=node;
    snprintf(ssid,sizeof(ssid),"Picopod-%u",me);
    snprintf(ip,sizeof(ip),"10.77.%u.1",me);
    if (esp_netif_init()!=ESP_OK) return false;
    auto err=esp_event_loop_create_default();
    if (err!=ESP_OK && err!=ESP_ERR_INVALID_STATE) return false;
    outbox=xQueueCreate(8,sizeof(Packet *));
    Setup s{xSemaphoreCreateBinary(),false};
    if (!outbox || !s.done || tcpip_callback(initStack,&s)!=ERR_OK) return false;
    xSemaphoreTake(s.done,portMAX_DELAY);
    vSemaphoreDelete(s.done);
    ready=s.ok;
    return ready;
}

bool tethered() { return usbEnabled && uint32_t(millis()-lastUsb)<20000; }
bool active() { return enabled.load(); }
bool busy() { Guard guard(lock); return occupied; }
const char *name() { return ssid; }
const char *password() { return active()?key:""; }
const char *address() { return ip; }
unsigned clients() { return associated; }

bool start()
{
    if (active()) return true;
    if (!ready || !configureNetwork()) { Serial.println("AP network failed"); return false; }
    wifi_init_config_t cfg=WIFI_INIT_CONFIG_DEFAULT();
    cfg.static_rx_buf_num=4;
    cfg.dynamic_rx_buf_num=12;
    cfg.static_tx_buf_num=0;
    cfg.dynamic_tx_buf_num=12;
    cfg.tx_buf_type=1;
    cfg.cache_tx_buf_num=4;
    auto err=esp_wifi_init(&cfg);
    if (err!=ESP_OK) {
        Serial.printf("AP init: %s\n",esp_err_to_name(err));
        return false;
    }
    if (!loadKey()) { esp_wifi_deinit(); return false; }
    wifi_config_t conf{};
    strcpy(reinterpret_cast<char *>(conf.ap.ssid),ssid);
    strcpy(reinterpret_cast<char *>(conf.ap.password),key);
    conf.ap.authmode=WIFI_AUTH_WPA2_PSK;
    conf.ap.channel=1+(me%3)*5;
    conf.ap.max_connection=4;
    conf.ap.beacon_interval=100;
    if ((err=esp_wifi_set_storage(WIFI_STORAGE_RAM))!=ESP_OK ||
        (err=esp_wifi_set_mode(WIFI_MODE_AP))!=ESP_OK ||
        (err=esp_wifi_set_config(WIFI_IF_AP,&conf))!=ESP_OK ||
        (err=esp_wifi_start())!=ESP_OK || !openServer()) {
        Serial.printf("AP start failed: %s\n",esp_err_to_name(err));
        if (http) { httpd_stop(http); http=nullptr; }
        esp_wifi_stop();
        esp_wifi_deinit();
        memset(key,0,sizeof(key));
        return false;
    }
    echoSocket=socket(AF_INET,SOCK_DGRAM,0);
    sockaddr_in dest{};
    dest.sin_family=AF_INET;
    dest.sin_port=htons(7777);
    dest.sin_addr.s_addr=inet_addr(ip);
    if (echoSocket>=0 && bind(echoSocket,reinterpret_cast<sockaddr *>(&dest),sizeof(dest))) {
        close(echoSocket);
        echoSocket=-1;
    }
    lastStation=millis();
    publish();
    resetControl();
    enabled=true;
    return true;
}

void stop()
{
    if (!enabled.exchange(false)) return;
    resetControl();
    ++session;
    if (http) { httpd_stop(http); http=nullptr; }
    if (echoSocket>=0) { close(echoSocket); echoSocket=-1; }
    esp_wifi_stop();
    esp_wifi_deinit();
    memset(key,0,sizeof(key));
    associated=0;
    Guard guard(lock);
    occupied=false;
    request=Request{};
    inbox.clear();
    result.clear();
}

void status()
{
    Serial.printf("AP active=%d ssid=%s ip=%s clients=%u tx=%u rx=%u drops=%u udp=%d link=%d usb=%d heap=%u\n",
        active(),name(),address(),clients(),sent.load(),received.load(),drops.load(),
        echoSocket>=0,lan && lan->input==lanInput,tethered(),ESP.getFreeHeap());
}

bool command(const char *line)
{
    if (!strcmp(line,"usb on") && ready) {
        lastUsb=millis();
        usbEnabled=true;
        Serial.printf("@ready 10.77.%u.254 %u\n",me,usbMtu);
        return true;
    }
    if (!strcmp(line,"usb off")) { usbEnabled=false; return true; }
    if (!strncmp(line,"@dtp ",5)) { usbReceive(line+5); return true; }
    if (!strcmp(line,"ip trace on")) { trace=true; return true; }
    if (!strcmp(line,"ip trace off")) { trace=false; return true; }
    if (!strcmp(line,"hotspot on")) start();
    else if (!strcmp(line,"hotspot off")) stop();
    else if (!strcmp(line,"hotspot key") && active()) {
        Serial.printf("WiFi key %s\n",password());
        return true;
    } else if (strcmp(line,"hotspot status")) return false;
    status();
    return true;
}

void tick()
{
    if (!ready) return;
    if (!tethered()) usbEnabled=false;
    pump();
    if (!active()) return;
    // ESP-IDF installs the default input callback asynchronously on AP start.
    if (netif_is_up(lan) && lan->input && lan->input!=lanInput) {
        normalInput=lan->input;
        if (lan->output!=lanOutput) {
            normalOutput=lan->output;
            lan->output=lanOutput;
        }
        lan->input=lanInput;
    }
    sendText();
    udpService();
    uint32_t now=millis();
    if (now-lastPoll>=1000) {
        lastPoll=now;
        wifi_sta_list_t list{};
        if (esp_wifi_ap_get_sta_list(&list)==ESP_OK) associated=list.num;
        if (associated) lastStation=now;
        if (now-lastStation>=300000 && !busy()) { stop(); return; }
    }
    if (associated && now-lastSnapshot>=1500) {
        lastSnapshot=now;
        publish();
    }
}

bool consume(uint16_t sender,const uint8_t *data,size_t size)
{
    if (size<head || memcmp(data,tag,head)) {
        if (enabled && size>0) {
            std::string message="{\"from\":"+std::to_string(sender)+",\"text\":"+
                                quote(data,std::min<size_t>(size,220))+"}";
            Guard guard(lock);
            inbox.swap(message);
        }
        return false;
    }
    data+=head;
    size-=head;
    if (!ready || !valid(data,size,sender,me) || !serviceAllowed(data,enabled) ||
        (data[19]==usbHost ? !tethered() : (data[19]!=1 && !enabled))) {
        ++drops;
        return true;
    }
    logPacket("rx",data,size);
    auto *p=pbuf_alloc(PBUF_LINK,size,PBUF_RAM);
    if (!p) { ++drops; return true; }
    auto *dst=static_cast<uint8_t *>(p->payload);
    memcpy(dst,data,size);
    if (dst[19]!=1) forward(dst);
    if (dst[19]==usbHost) {
        usbDeliver(dst,size);
        pbuf_free(p);
        ++received;
        return true;
    }
    if (tcpip_try_callback(deliver,p)!=ERR_OK) { pbuf_free(p); ++drops; }
    else ++received;
    return true;
}
}
#endif
