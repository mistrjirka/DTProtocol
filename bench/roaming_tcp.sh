#!/bin/bash
# Run in the directory containing vREV/trace.log and tcp.py on Grammetry.
# Start alongside roaming_rf.py REV --tcp. The private network stacks
# exchange synthetic bytes and a SHA-256 digest.
set -eu
rev=${1:?revision}
[[ $rev =~ ^[0-9]+$ ]]
cd "v$rev"
for i in {1..885}; do
    if grep -q ' TCP_BEGIN' trace.log; then break; fi
    if grep -q ' STOP' trace.log && grep -q ' 1 STOP' trace.log; then exit 1;fi
    sleep 1
done
grep -q ' TCP_BEGIN' trace.log
run_flow() {
    local src=$1 dst=$2 size=$3 gap=$4
    local output="tcp-$src-$dst-$size-$gap.log"
    if ! DTP_SYN_GAP="$gap" unshare -Ur python3 ../tcp.py trace.log "$src" "$dst" "$size" >"$output" 2>&1; then
        echo "Failed trial in $output"
    fi
    sleep 14
}
run_flow 1 4 480 0
run_flow 4 6 160 0
run_flow 4 6 160 5
touch tcp-done
