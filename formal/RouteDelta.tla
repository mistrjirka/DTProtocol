----------------------------- MODULE RouteDelta -----------------------------
EXTENDS Naturals, FiniteSets

(*
One sender, one receiving neighbor, two advertised destinations.
0 means absent. Nonzero values are opaque, distinct route records.
The sender identifies immutable snapshots by (epoch, version). The message's
target.table is a reference copy for checking, NOT part of the delta payload.
The receiver reads only the selected keys for a delta. A full message models
a completely assembled snapshot. The set permits arbitrary order and loss.
*)
CONSTANTS MaxChanges, MaxInFlight, Fault, Batch
Keys == {1, 2}
Tables == [Keys -> 0..2]
Empty == <<0, 0>>
Snapshot(e, v, t) == [epoch |-> e, ver |-> v, table |-> t]
Unknown == Snapshot(0, 0, Empty)
Full(s) == [target |-> s, base |-> 0, keys |-> {}]

VARIABLES current, changes, applied, installed, air, stable
vars == <<current, changes, applied, installed, air, stable>>

Init ==
    /\ current = Snapshot(1, 1, <<1, 0>>)
    /\ changes = 0
    /\ applied = Unknown
    /\ installed = Empty
    /\ air = {}
    /\ stable = FALSE

Encode(before, after) ==
    LET edits == {k \in Keys : before.table[k] # after.table[k]}
        writes == {k \in edits : after.table[k] # 0}
        payload == IF Fault = "omitRemoval" THEN writes ELSE edits
    IN IF Batch \/ (Cardinality(writes) = 1 /\ writes = payload)
       THEN [target |-> after, base |-> before.ver, keys |-> payload]
       ELSE Full(after)

Change(t, gap) ==
    LET next == Snapshot(current.epoch, current.ver + gap, t)
    IN /\ ~stable /\ changes < MaxChanges
       /\ t # current.table
       /\ current' = next
       /\ changes' = changes + 1
       /\ air' \in {air, air \cup {Encode(current, next)}}
       /\ Cardinality(air') <= MaxInFlight
       /\ UNCHANGED <<applied, installed, stable>>

Restart ==
    /\ ~stable /\ current.epoch = 1
    /\ current' = Snapshot(2, 1, <<0, 2>>)
    /\ UNCHANGED <<changes, applied, installed, air, stable>>

SendFull ==
    /\ Cardinality(air) < MaxInFlight
    /\ air' = air \cup {Full(current)}
    /\ UNCHANGED <<current, changes, applied, installed, stable>>

Forget ==
    /\ ~stable
    /\ applied' = Unknown
    /\ installed' = Empty
    /\ UNCHANGED <<current, changes, air, stable>>

Newer(s) ==
    \/ s.epoch > applied.epoch
    \/ s.epoch = applied.epoch /\ s.ver > applied.ver

Accept(m) ==
    /\ Newer(m.target)
    /\ \/ m.base = 0
       \/ /\ applied.ver > 0
          /\ (Fault = "skipBase" \/ m.base = applied.ver)
          /\ (Fault = "skipEpoch" \/ m.target.epoch = applied.epoch)

Deliver(m) ==
    /\ m \in air
    /\ air' \in {air, air \ {m}}
    /\ IF Accept(m)
       THEN /\ applied' = m.target
            /\ installed' = IF m.base = 0 THEN m.target.table
                            ELSE [k \in Keys |-> IF k \in m.keys
                                  THEN m.target.table[k] ELSE installed[k]]
       ELSE UNCHANGED <<applied, installed>>
    /\ UNCHANGED <<current, changes, stable>>

Drop(m) ==
    /\ m \in air
    /\ air' = air \ {m}
    /\ UNCHANGED <<current, changes, applied, installed, stable>>

Next ==
    \/ \E t \in Tables, gap \in 1..2 : Change(t, gap)
    \/ Restart \/ Forget \/ SendFull
    \/ \E m \in air : Deliver(m) \/ Drop(m)
    \/ /\ ~stable /\ stable' = TRUE
       /\ UNCHANGED <<current, changes, applied, installed, air>>

Spec == Init /\ [][Next]_vars

SnapshotEquivalent == installed = applied.table
CurrentConsistent ==
    (current.epoch = applied.epoch /\ current.ver = applied.ver)
        => installed = current.table
TypeOK ==
    /\ installed \in Tables /\ current.table \in Tables /\ applied.table \in Tables
    /\ Cardinality(air) <= MaxInFlight
    /\ changes \in 0..MaxChanges
    /\ applied.epoch <= current.epoch
    /\ (applied.epoch = current.epoch => applied.ver <= current.ver)

(*
After changes and expiry cease, assume the latest complete snapshot is
eventually sent and delivered if still needed. Release channel capacity
under contention. No fairness is assumed for deltas or other messages.
*)
Need == stable /\ applied # current
ClearSpace == /\ Need /\ Cardinality(air) = MaxInFlight
              /\ \E m \in air \ {Full(current)} : Drop(m)
Offer == /\ Need /\ Full(current) \notin air /\ SendFull
ReceiveFull == /\ Need /\ Deliver(Full(current))
FairSpec == Spec /\ WF_vars(ClearSpace) /\ WF_vars(Offer) /\ SF_vars(ReceiveFull)
Converges == stable ~> (applied = current /\ installed = current.table)
=============================================================================
