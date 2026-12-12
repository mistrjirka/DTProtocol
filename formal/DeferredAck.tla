------------------------------ MODULE DeferredAck ------------------------------
EXTENDS Naturals, Sequences, FiniteSets
CONSTANT IgnorePeer
\* Two peers can independently reuse an ID. Compare a bounded FIFO with an
\* unordered reference set of debts aged independently of the wrapping clock.
Keys == {1, 2} \X {1, 2}
Cap == 2
TTL == 2
Clock == 4
VARIABLES q, age, now
vars == <<q, age, now>>
Init == /\ q = <<>>
        /\ age = [k \in Keys |-> TTL]
        /\ now = 0
Live == {k \in Keys : age[k] < TTL}
Elapsed(a) == (now + Clock - a.at) % Clock
Match(a,k) == IF IgnorePeer THEN a.key[2] = k[2] ELSE a.key = k
Denied(k) ==
    /\ q' = IF Len(q) < Cap /\ ~ (\E i \in DOMAIN q : Match(q[i],k))
            THEN Append(q, [key |-> k, at |-> now]) ELSE q
    /\ age' = IF Cardinality(Live) < Cap /\ k \notin Live
              THEN [age EXCEPT ![k] = 0] ELSE age
    /\ UNCHANGED now
\* Successful immediate repeat or a permanent send error retires that pair.
Retire(k) ==
    /\ q' = SelectSeq(q, LAMBDA a : ~Match(a,k))
    /\ age' = [age EXCEPT ![k] = TTL]
    /\ UNCHANGED now
Drain ==
    /\ Len(q) > 0
    /\ q' = Tail(q)
    /\ age' = [age EXCEPT ![q[1].key] = TTL]
    /\ UNCHANGED now
Tick ==
    /\ now' = (now + 1) % Clock
    /\ age' = [k \in Keys |-> IF age[k] < TTL THEN age[k]+1 ELSE TTL]
    /\ q' = SelectSeq(q, LAMBDA a : Elapsed(a)+1 < TTL)
Next == Tick \/ Drain \/ (\E k \in Keys : Denied(k) \/ Retire(k))
Spec == Init /\ [][Next]_vars
QueueMatches ==
    /\ Len(q) <= Cap
    /\ Len(q) = Cardinality(Live)
    /\ {q[i].key : i \in DOMAIN q} = Live
    /\ \A i \in DOMAIN q : Elapsed(q[i]) = age[q[i].key]
    /\ \A i,j \in DOMAIN q : i < j => Elapsed(q[i]) >= Elapsed(q[j])
===============================================================================
