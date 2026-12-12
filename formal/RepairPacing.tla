---------------------------- MODULE RepairPacing ----------------------------
EXTENDS Naturals, FiniteSets
CONSTANT AlwaysLowest
\* One sender. A round is one eligible scheduling opportunity, after any
\* rate limit. Other destinations may become due or recover at any time.
\* We count skipped choices while a destination remains continuously due.
Ids == {1, 2, 65535}
N == Cardinality(Ids)
VARIABLES due, cursor, skipped
vars == <<due, cursor, skipped>>
Init == /\ due \in SUBSET Ids
        /\ cursor = 0
        /\ skipped = [d \in Ids |-> 0]
Rank(d) == IF AlwaysLowest THEN d ELSE (d + 65535 - cursor) % 65536
Chosen == CHOOSE d \in due : \A e \in due : Rank(d) <= Rank(e)
Change ==
    /\ due' \in SUBSET Ids
    /\ skipped' = [d \in Ids |-> IF d \in due \cap due' THEN skipped[d] ELSE 0]
    /\ UNCHANGED cursor
Select ==
    /\ due # {}
    /\ cursor' = Chosen
    /\ skipped' = [d \in Ids |-> IF d \in due \ {Chosen} THEN skipped[d] + 1 ELSE 0]
    \* A selected destination may be due again at the next opportunity.
    /\ due' \in {due, due \ {Chosen}}
Next == Change \/ Select
Spec == Init /\ [][Next]_vars
BoundedWait == \A d \in Ids : skipped[d] < N
=============================================================================
