#include "include/lcmm.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

LCMM *LCMM::lcmm = nullptr;
uint16_t LCMM::packetId = 1;
LCMM::ACKWaitingSingle LCMM::ackWaitingSingle;
bool LCMM::waitingForACKSingle = false;
bool LCMM::sending = false;
std::queue<LCMM::PendingReceive> LCMM::pendingReceived;
uint16_t LCMM::noAckId = 0;
LCMM::AcknowledgmentCallback LCMM::noAckAcknowledgmentCallback = nullptr;

namespace
{
bool transientMacFailure(uint8_t result)
{
  return result == MAC_SEND_BUSY ||
         result == MAC_SEND_CHANNEL_BUSY_TIMEOUT ||
         result == MAC_SEND_DUTY_CYCLE;
}

int clampTimeoutToInt(uint64_t value)
{
  const uint64_t limit = static_cast<uint64_t>(std::numeric_limits<int>::max());
  return static_cast<int>(std::min(value, limit));
}
} // namespace

uint32_t retryJitterMs()
{
  // Desynchronise reliable-hop retries from periodic control traffic and from
  // other relays. This is a wait extension, not a consumed RF attempt.
  return 25u + (MAC::getInstance()->random() % 226u);
}

namespace
{
int waitAfterSubmission(int timeout, uint32_t started, uint32_t finished)
{
  const uint64_t budget = static_cast<uint64_t>(timeout) + retryJitterMs();
  const uint32_t elapsed = finished - started;
  return elapsed >= budget ? 1 : clampTimeoutToInt(budget - elapsed);
}
} // namespace

void dummyFunction()
{
}

void LCMM::ReceivePacket(MACPacket *packet, uint16_t size, uint32_t crc)
{
  if (!packet)
    return;

  if (crc != packet->crc32 || size < sizeof(MACHeader) + sizeof(uint8_t))
  {
    free(packet);
    return;
  }

  const uint8_t type = ((LCMMPacketUknownTypeReceive *)packet)->type;

  switch (type)
  {
  case PACKET_TYPE_DATA_NOACK:
    if (size >= sizeof(LCMMPacketDataReceive))
      LCMM::getInstance()->handleDataNoACK((LCMMPacketDataReceive *)packet, size);
    else
      free(packet);
    break;

  case PACKET_TYPE_DATA_ACK:
    if (size >= sizeof(LCMMPacketDataReceive))
      LCMM::getInstance()->handleDataACK((LCMMPacketDataReceive *)packet, size);
    else
      free(packet);
    break;

  case PACKET_TYPE_ACK:
    if (size >= sizeof(LCMMPacketResponseReceive) + sizeof(uint16_t))
      LCMM::getInstance()->handleACK((LCMMPacketResponseReceive *)packet, size);
    free(packet);
    break;

  default:
    free(packet);
    break;
  }
}

void LCMM::clearSendingPacket()
{
  if (LCMM::ackWaitingSingle.packet != NULL)
    free(LCMM::ackWaitingSingle.packet);

  LCMM::ackWaitingSingle.packet = NULL;
  LCMM::ackWaitingSingle.callback = NULL;
  LCMM::waitingForACKSingle = false;
  LCMM::sending = false;
}

void LCMM::completeSendingPacket(bool success)
{
  // Release the completed transaction before application code can start the
  // next one. Moving the callback also keeps it alive if that code replaces it.
  AcknowledgmentCallback callback = std::move(ackWaitingSingle.callback);
  const uint16_t id = ackWaitingSingle.id;
  clearSendingPacket();
  if (callback)
    callback(id, success);
}

void LCMM::handleDataNoACK(LCMMPacketDataReceive *packet, uint16_t size)
{
  LCMM::getInstance()->dataReceived(packet, size);
}

void LCMM::linkAckTransmitDone()
{
  // The link ACK is an LCMM-owned transmission. Releasing this flag before the
  // next DTPK scheduler turn prevents an unrelated control frame from stealing
  // the radio callback, while payload delivery remains owned by the queue.
  LCMM::sending = false;
  MAC::getInstance()->setTransmitDone(dummyFunction);
}

void LCMM::deliverPendingReceived()
{
  if (MAC::getInstance()->getMode() == SENDING || pendingReceived.empty())
    return;

  PendingReceive pending = pendingReceived.front();
  pendingReceived.pop();
  if (pending.packet)
    dataReceived(pending.packet, pending.size);
}

void LCMM::handleDataACK(LCMMPacketDataReceive *packet, uint16_t size)
{
  if (!packet)
    return;

  // The received payload is valid independently of whether we can allocate or
  // transmit its link ACK. Queue it first; a sender retry is harmless because
  // DTPK performs replay suppression using sender incarnation + packet id.
  pendingReceived.push(PendingReceive{packet, size});

  const uint16_t target = packet->mac.sender;
  const uint16_t id = packet->id;
#if defined(HOST_SIM) || defined(DTP_DEFER_LINK_ACK)
  // Only a directed request can create an ACK debt. A duplicate retries
  // immediately but never consumes a second slot or refreshes the deadline.
  if (deferLinkAcks && packet->mac.target == MAC::getInstance()->getId() &&
      target && id)
  {
    const uint32_t now = millis();
    expireAcks(now);
    uint8_t i = 0;
    while (i < pendingAckCount &&
           (pendingAcks[i].target != target || pendingAcks[i].id != id))
      ++i;
    const uint8_t result = sendLinkAck(target, id);
    if (!transientMacFailure(result))
    {
      if (i < pendingAckCount) removeAck(i);
    }
    else if (i == pendingAckCount && i < ackCapacity)
      pendingAcks[pendingAckCount++] = PendingAck{target, id, now};
    return;
  }
#endif
  sendLinkAck(target, id);
}

uint8_t LCMM::sendLinkAck(uint16_t target, uint16_t id)
{
  // sendData copies its input synchronously. Keep the existing wire format.
  uint8_t response[sizeof(LCMMPacketResponse) + sizeof(id)] = {PACKET_TYPE_ACK};
  memcpy(response + sizeof(LCMMPacketResponse), &id, sizeof(id));
  MAC *mac = MAC::getInstance();
  if (mac->getMode() == SENDING)
    return MAC_SEND_BUSY; // Never replace an active transmit callback.
  sending = true;
  mac->setTransmitDone(linkAckTransmitDone);
  const uint8_t result = mac->sendData(target, response, sizeof(response), 5000);
  if (result != MAC_SEND_OK)
  {
    sending = false;
    mac->setTransmitDone(dummyFunction);
  }
  return result;
}

#if defined(HOST_SIM) || defined(DTP_DEFER_LINK_ACK)
void LCMM::removeAck(uint8_t index)
{
  --pendingAckCount;
  for (; index < pendingAckCount; ++index)
    pendingAcks[index] = pendingAcks[index + 1];
}

void LCMM::expireAcks(uint32_t now)
{
  // Leave margin before the normal 3 s link retry. No peer clock required.
  while (pendingAckCount && now - pendingAcks[0].received >= 2600u)
    removeAck(0);
}

void LCMM::serviceAcks()
{
  if (!pendingAckCount) return;
  expireAcks(millis());
  if (!pendingAckCount || (sending && !waitingForACKSingle) ||
      MAC::getInstance()->getTransmitWaitMs() ||
      MAC::getInstance()->getMode() == SENDING)
    return;
  const PendingAck ack = pendingAcks[0];
  if (!transientMacFailure(sendLinkAck(ack.target, ack.id)))
    removeAck(0);
}
#endif

void LCMM::handleACK(LCMMPacketResponseReceive *packet, uint16_t size)
{
  // This implementation emits one ID per ACK. Reject a trailing partial ID
  // instead of accepting it after integer division rounds the length down.
  if (size != sizeof(LCMMPacketResponseReceive) + sizeof(uint16_t) ||
      packet->mac.target != MAC::getInstance()->getId())
    return;

  if (waitingForACKSingle &&
      ackWaitingSingle.id == packet->packetIds[0] &&
      ackWaitingSingle.target == packet->mac.sender)
  {
    completeSendingPacket(true);
  }
}

bool LCMM::retireRetry(uint16_t id)
{
  if (!id || !waitingForACKSingle || ackWaitingSingle.id != id)
    return false;
  if (MAC::getInstance()->getMode() == SENDING)
  {
    // Preserve the MAC callback of a frame that has already started.
    ackWaitingSingle.attemptsLeft = 1;
    return false;
  }
  clearSendingPacket();
  return true;
}

bool LCMM::isSending()
{
  return LCMM::sending || LCMM::waitingForACKSingle;
}

LCMM *LCMM::getInstance()
{
  return lcmm;
}

bool LCMM::timeoutHandler()
{
  if (LCMM::waitingForACKSingle)
  {
    const uint32_t currTime = millis();
    const uint32_t elapsed = currTime - LCMM::getInstance()->lastTick;
    LCMM::ackWaitingSingle.timeLeft =
        elapsed >= static_cast<uint32_t>(
                       std::max(LCMM::ackWaitingSingle.timeLeft, 0))
            ? 0
            : LCMM::ackWaitingSingle.timeLeft - static_cast<int>(elapsed);

    if (LCMM::ackWaitingSingle.timeLeft <= 0)
    {
      if (--LCMM::ackWaitingSingle.attemptsLeft <= 0)
      {
        LCMM::getInstance()->completeSendingPacket(false);
        return false;
      }

      const uint32_t timeBeforeSending = millis();
      const uint8_t result = MAC::getInstance()->sendData(
          LCMM::ackWaitingSingle.target,
          (unsigned char *)LCMM::ackWaitingSingle.packet,
          static_cast<uint8_t>(sizeof(LCMMPacketData) + LCMM::ackWaitingSingle.size),
          static_cast<uint32_t>(LCMM::ackWaitingSingle.timeout));
      const uint32_t timeAfterSending = millis();
      LCMM::getInstance()->lastSendResult = result;

      if (result == MAC_SEND_OK)
      {
        LCMM::ackWaitingSingle.timeLeft = waitAfterSubmission(
            LCMM::ackWaitingSingle.timeout, timeBeforeSending, timeAfterSending);
      }
      else if (transientMacFailure(result))
      {
        // No RF attempt happened. Restore the reliability attempt and wake when
        // the MAC policy permits a real retry instead of consuming retry budget.
        LCMM::ackWaitingSingle.attemptsLeft++;
        const uint32_t macWait = MAC::getInstance()->getTransmitWaitMs();
        LCMM::ackWaitingSingle.timeLeft =
            macWait > 0 ? clampTimeoutToInt(macWait) : 1;
      }
      else
      {
        // Allocation/config/radio errors are not carrier contention. Retrying
        // forever hides a real hardware fault and can permanently wedge LCMM.
        LCMM::getInstance()->completeSendingPacket(false);
        return false;
      }
    }
    // Submission time was already deducted above. Start the next interval
    // after synchronous carrier sensing so it is not counted twice.
    LCMM::getInstance()->lastTick = millis();
  }
  return true;
}

void LCMM::initialize(DataReceivedCallback dataReceived,
                      AcknowledgmentCallback transmissionComplete)
{
  if (lcmm == nullptr)
    lcmm = new LCMM(dataReceived, transmissionComplete);

  MAC::getInstance()->setRXCallback(LCMM::ReceivePacket);
}

LCMM::LCMM(DataReceivedCallback dataReceived,
           AcknowledgmentCallback transmissionComplete)
{
  this->dataReceived = dataReceived;
  this->transmissionComplete = transmissionComplete;
  this->lastTick = millis();
  this->lastSendResult = MAC_SEND_OK;
}

LCMM::~LCMM()
{
}

void LCMM::loop()
{
  MAC::getInstance()->loop();
  deliverPendingReceived();
#if defined(HOST_SIM) || defined(DTP_DEFER_LINK_ACK)
  serviceAcks();
  // Delay timeout callbacks while a link ACK owns the transmitter. The
  // elapsed time is still charged on the next turn.
  if (deferLinkAcks && MAC::getInstance()->getMode() == SENDING)
    return;
#endif
  this->timeoutHandler();
}

void LCMM::noAckTransmitDone()
{
  AcknowledgmentCallback callback = std::move(noAckAcknowledgmentCallback);
  const uint16_t id = noAckId;
  noAckId = 0;
  LCMM::sending = false;
  MAC::getInstance()->setTransmitDone(dummyFunction);
  if (callback)
    callback(id, true);
}

uint16_t LCMM::sendPacketSingle(bool needACK, uint16_t target,
                                unsigned char *data, uint8_t size,
                                AcknowledgmentCallback callback,
                                uint32_t timeout, uint8_t attempts)
{
  if (LCMM::sending || LCMM::waitingForACKSingle)
  {
    this->lastSendResult = MAC_SEND_BUSY;
    return 0;
  }

  // Avoid packet allocation/churn while the MAC already knows it cannot send.
  if (MAC::getInstance()->getTransmitWaitMs() > 0)
  {
    this->lastSendResult = MAC_SEND_CHANNEL_BUSY_TIMEOUT;
    return 0;
  }

  const size_t macPayloadBytes = sizeof(LCMMPacketData) + static_cast<size_t>(size);
  if (macPayloadBytes > DATASIZE_MAC || macPayloadBytes > UINT8_MAX)
  {
    this->lastSendResult = MAC_SEND_TOO_LARGE;
    if (callback)
      callback(0, false);
    return 0;
  }


  LCMMPacketData *packet =
      (LCMMPacketData *)malloc(sizeof(LCMMPacketData) + size);
  if (!packet)
  {
    this->lastSendResult = MAC_SEND_ALLOC_FAILED;
    if (callback)
      callback(0, false);
    return 0;
  }

  packet->id = LCMM::packetId;
  ++LCMM::packetId;
  if (LCMM::packetId == 0)
    LCMM::packetId = 1;
  packet->type = needACK ? PACKET_TYPE_DATA_ACK : PACKET_TYPE_DATA_NOACK;
  memcpy(packet->data, data, size);
  const uint16_t outgoingId = packet->id;

  LCMM::sending = true;
  const uint32_t timeBeforeSending = millis();

  if (!needACK)
  {
    LCMM::noAckAcknowledgmentCallback = callback;
    LCMM::noAckId = outgoingId;
    MAC::getInstance()->setTransmitDone(LCMM::noAckTransmitDone);
  }
  else
  {
    MAC::getInstance()->setTransmitDone(dummyFunction);
  }

  const uint8_t result = MAC::getInstance()->sendData(
      target,
      (unsigned char *)packet,
      static_cast<uint8_t>(macPayloadBytes),
      timeout);
  const uint32_t timeAfterSending = millis();
  this->lastSendResult = result;

  if (result != MAC_SEND_OK)
  {
    if (!needACK)
    {
      LCMM::noAckAcknowledgmentCallback = nullptr;
      MAC::getInstance()->setTransmitDone(dummyFunction);
    }
    LCMM::sending = false;
    free(packet);

    // Policy denial is not a failed RF attempt. The owner still has the DTPK
    // bytes and can retry after getTransmitWaitMs(). Fatal errors are surfaced.
    if (!transientMacFailure(result) && callback)
      callback(outgoingId, false);
    return 0;
  }

  if (needACK)
  {
    waitingForACKSingle = true;
    ackWaitingSingle = prepareAckWaitingSingle(
        callback, timeout, packet, attempts, target, size,
        timeBeforeSending, timeAfterSending);
    lastTick = millis();
  }
  else
  {
    free(packet);
  }

  return outgoingId;
}

LCMM::ACKWaitingSingle LCMM::prepareAckWaitingSingle(
    AcknowledgmentCallback callback, uint32_t timeout, LCMMPacketData *packet,
    uint8_t attemptsLeft, uint16_t target, uint8_t size,
    uint32_t timeBeforeSending, uint32_t timeAfterSending)
{
  ACKWaitingSingle callbackStruct;
  callbackStruct.callback = callback;

  // MAC actually transmits MAC header + LCMM header + DTPK payload. The old
  // calculation omitted sizeof(LCMMPacketData), underestimating TX completion
  // by up to a complete LoRa symbol group.
  const uint16_t fullFrameBytes = static_cast<uint16_t>(
      MAC_OVERHEAD + sizeof(LCMMPacketData) + static_cast<size_t>(size));
  const uint16_t ackFrameBytes = static_cast<uint16_t>(
      MAC_OVERHEAD + sizeof(LCMMPacketResponse) + sizeof(uint16_t));
  const uint32_t dataAirtimeMs =
      MAC::getInstance()->estimateFrameAirtimeMs(fullFrameBytes);
  const uint32_t ackAirtimeMs =
      MAC::getInstance()->estimateFrameAirtimeMs(ackFrameBytes);
  const uint64_t exchangeAirtimeMs =
      static_cast<uint64_t>(dataAirtimeMs) + ackAirtimeMs;

  const uint64_t timeoutWithAirtime =
      static_cast<uint64_t>(timeout) + exchangeAirtimeMs;
  callbackStruct.timeout = clampTimeoutToInt(timeoutWithAirtime);
  callbackStruct.id = packet->id;
  callbackStruct.packet = packet;
  callbackStruct.attemptsLeft = attemptsLeft;

  callbackStruct.timeLeft = waitAfterSubmission(
      callbackStruct.timeout, timeBeforeSending, timeAfterSending);
  callbackStruct.target = target;
  callbackStruct.size = size;
  return callbackStruct;
}
