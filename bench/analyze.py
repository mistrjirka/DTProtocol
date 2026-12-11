"""Recompute the reported metrics from the checked-in serial traces."""
from collections import Counter
import json
from pathlib import Path
from statistics import median

root = Path(__file__).resolve().parent
result = root / 'results'


def read(name):
    return [s.split() for s in (result / name).read_text().splitlines()]


def collision(rows, receiver):
    probes = [x for x in rows if x[2:4] == ['>', 'probe']]
    pairs = probes[-48:]
    out = {}
    for j in range(0, len(pairs), 2):
        a, b = pairs[j:j+2]
        delay = int(b[-1])
        assert a[-1] == '0' and {a[1], b[1]} == {'1', '4'}
        end = float(pairs[j+2][0]) if j+2 < len(pairs) else float(a[0])+.6
        tags = [x[3] for x in rows if x[1] == receiver and x[2] == 'HEARD'
                and float(a[0]) <= float(x[0]) < end and x[5] == '0']
        out.setdefault(delay, Counter())[''.join(sorted(tags)) or 'none'] += 1
    return out


def transfers(rows):
    # The admission failure at 52.0024 belongs to the rejected concurrent
    # request. Its synchronous ACK 0 precedes QUEUED 0 by one log line.
    pending = active = None
    samples = []
    for i, x in enumerate(rows):
        if x[1:4] == ['1', '>', 'send'] and x[5] == '1':
            pending = (float(x[0]), x[4], x[6])
        elif x[1:3] == ['1', 'QUEUED'] and pending:
            if x[3] != '0':
                assert active is None
                active = (*pending, x[3])
                copies = 0
            pending = None
        elif active and x[1:4] == [active[1], 'DATA', '1'] and x[4] == active[2]:
            copies += 1
        elif active and x[1:3] == ['1', 'ACK']:
            if rows[i+1][1:4] == ['1', 'QUEUED', '0']:
                continue
            start, dst, hexstr, ident = active
            seconds = float(x[0]) - start
            assert copies == int(x[3])
            samples.append((ident, dst, len(hexstr)//2, copies, round(seconds,4)))
            active = None
    assert not active and len(samples) == 9
    return samples


if __name__ == '__main__':
    rows = read('four.txt')
    assert {x[1] for x in rows if x[2]=='STOP'} == set('1246')
    for x in rows:
        if x[2] == 'NOISE':
            noise = [int(y)/2 for y in x[3:]]
            assert len(noise) == 200
            print('idle dBm', x[1], min(noise), median(noise), max(noise))
    for receiver in ('6','2'):
        print('four',receiver,collision(rows,receiver))
    print('triple',6,collision(read('triple.txt'),'6'))
    samples = transfers(rows)
    print(samples)
    for ids in [('24','25','26'),('2','29','30')]:
        seconds = [x[-1] for x in samples if x[0] in ids and x[3]==1]
        assert len(seconds)==3
        print('512 bytes',ids,median(seconds),512/median(seconds),'B/s')
    for p in sorted(result.glob('tcp-*.txt')):
        t = read(p.name)
        assert t[-1]==['PASS']
        events = [x for x in t if x[0]=='CLIENT']
        assert len(events)==1
        print(p.name,events[0])
    model = json.loads((root/'model.json').read_text())
    for hops in [1,2]:
        for mode in ['clear','binary','capture']:
            times = [s for row in model if row['hops']==hops and row['mode']==mode
                     for s in row['seconds']]
            success = [s for s in times if s is not None]
            print(hops,mode,len(success),len(times),median(success) if success else None)
