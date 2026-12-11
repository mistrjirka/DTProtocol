------------------------- MODULE RouteFeasibility -------------------------
EXTENDS Naturals, FiniteSets

(*
One-destination abstraction of CrystDatabase.cpp at protocol-v2 be70690.
Each router owns its candidates and advertised feasible distance. Advertisements
can be delayed, dropped, duplicated and delivered in any order. Expiry is local.
CRYST version filtering is deliberately omitted: accepting stale advertisements
is a conservative overapproximation for the no-restart safety check.
No RF timing, fragmentation, data forwarding or convergence claim is modeled.
*)

CONSTANTS Nodes, Origin, MaxSequence, Infinity, MaxInFlight,
          StrictFeasibility, AllowRestart, MaxRestarts, PreserveFeasibility

Relays == Nodes \ {Origin}
None == [seq |-> 0, metric |-> Infinity]
NoRoute == [hop |-> 0, seq |-> 0, distance |-> Infinity]
Candidates == [seq : 0..MaxSequence, metric : 0..Infinity]
Messages == [from : Nodes, to : Relays,
             seq : 1..MaxSequence, metric : 0..Infinity]

VARIABLES candidates, fdSeq, fdDistance, inFlight, originSeq, restarted
vars == <<candidates, fdSeq, fdDistance, inFlight, originSeq, restarted>>

Init ==
    /\ candidates = [n \in Relays |-> [p \in Nodes |-> None]]
    /\ fdSeq = [n \in Relays |-> 0]
    /\ fdDistance = [n \in Relays |-> Infinity]
    /\ inFlight = {}
    /\ originSeq = 1
    /\ restarted = {}

Feasible(n, p) ==
    LET c == candidates[n][p]
    IN /\ p # n
       /\ c.seq > 0
       /\ c.metric + 1 < Infinity
       /\ \/ fdSeq[n] = 0
          \/ c.seq > fdSeq[n]
          \/ /\ c.seq = fdSeq[n]
             /\ IF StrictFeasibility
                THEN c.metric < fdDistance[n]
                ELSE c.metric <= fdDistance[n]

Route(n) ==
    IF n = Origin THEN [hop |-> Origin, seq |-> originSeq, distance |-> 0]
    ELSE IF n = 0 THEN NoRoute
    ELSE LET peers == {p \in Nodes : Feasible(n, p)}
         IN IF peers = {} THEN NoRoute
            ELSE LET p == CHOOSE q \in peers :
                            \A r \in peers :
                                \/ candidates[n][q].metric <
                                   candidates[n][r].metric
                                \/ /\ candidates[n][q].metric =
                                      candidates[n][r].metric
                                   /\ q <= r
                 IN [hop |-> p, seq |-> candidates[n][p].seq,
                     distance |-> candidates[n][p].metric + 1]

Advertise(n, receiver) ==
    LET r == Route(n)
        m == [from |-> n, to |-> receiver,
              seq |-> IF r.hop = 0 THEN 1 ELSE r.seq,
              metric |-> r.distance]
    IN /\ n # receiver
       /\ Cardinality(inFlight) < MaxInFlight
       /\ inFlight' = inFlight \cup {m}
       /\ IF n = Origin \/ r.hop = 0
          THEN UNCHANGED <<fdSeq, fdDistance>>
          ELSE /\ fdSeq' = [fdSeq EXCEPT ![n] =
                      IF r.seq > @ THEN r.seq ELSE @]
               /\ fdDistance' = [fdDistance EXCEPT ![n] =
                      IF r.seq > fdSeq[n] THEN r.distance
                      ELSE IF r.seq = fdSeq[n] /\ r.distance < @
                           THEN r.distance ELSE @]
       /\ UNCHANGED <<candidates, originSeq, restarted>>

Receive(m, duplicate) ==
    /\ m \in inFlight
    /\ candidates' = [candidates EXCEPT ![m.to][m.from] =
          IF m.metric + 1 < Infinity
          THEN [seq |-> m.seq, metric |-> m.metric] ELSE None]
    /\ inFlight' = IF duplicate THEN inFlight ELSE inFlight \ {m}
    /\ UNCHANGED <<fdSeq, fdDistance, originSeq, restarted>>

Drop(m) ==
    /\ m \in inFlight
    /\ inFlight' = inFlight \ {m}
    /\ UNCHANGED <<candidates, fdSeq, fdDistance, originSeq, restarted>>

Expire(n, peer) ==
    /\ candidates[n][peer] # None
    /\ candidates' = [candidates EXCEPT ![n][peer] = None]
    /\ UNCHANGED <<fdSeq, fdDistance, inFlight, originSeq, restarted>>

AdvanceOrigin ==
    /\ originSeq < MaxSequence
    /\ originSeq' = originSeq + 1
    /\ UNCHANGED <<candidates, fdSeq, fdDistance, inFlight, restarted>>

Restart(n) ==
    /\ AllowRestart
    /\ n \notin restarted
    /\ Cardinality(restarted) < MaxRestarts
    /\ candidates' = [candidates EXCEPT ![n] = [p \in Nodes |-> None]]
    /\ fdSeq' = IF PreserveFeasibility THEN fdSeq ELSE [fdSeq EXCEPT ![n] = 0]
    /\ fdDistance' = IF PreserveFeasibility THEN fdDistance
                       ELSE [fdDistance EXCEPT ![n] = Infinity]
    /\ restarted' = restarted \cup {n}
    /\ UNCHANGED <<inFlight, originSeq>>

Next ==
    \/ \E n \in Nodes, receiver \in Relays : Advertise(n, receiver)
    \/ \E m \in inFlight, duplicate \in BOOLEAN : Receive(m, duplicate)
    \/ \E m \in inFlight : Drop(m)
    \/ \E n \in Relays, peer \in Nodes : Expire(n, peer)
    \/ AdvanceOrigin
    \/ \E n \in Relays : Restart(n)

Spec == Init /\ [][Next]_vars

RECURSIVE Follow(_, _)
Follow(n, length) ==
    IF length = 0 THEN n
    ELSE Route(Follow(n, length - 1)).hop

NoRoutingLoop ==
    \A n \in Relays :
        \A length \in 1..Cardinality(Relays) : Follow(n, length) # n

TypeOK ==
    /\ candidates \in [Relays -> [Nodes -> Candidates]]
    /\ fdSeq \in [Relays -> 0..MaxSequence]
    /\ fdDistance \in [Relays -> 0..Infinity]
    /\ inFlight \subseteq Messages
    /\ Cardinality(inFlight) <= MaxInFlight
    /\ originSeq \in 1..MaxSequence
    /\ restarted \subseteq Relays
=============================================================================
