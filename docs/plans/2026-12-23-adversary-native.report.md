# superlite build report

projection: fixed forecast saved at lint 2026-12-23T12:17:07 (plan edited since)

                         Projected    Actual  Delta
wall-clock (min)              25.5      68.0  +42.5 (+167%)
agent cost (USD, +rework)      2.09      7.89  +5.80 (+277%)
task-minutes                  96.9     154.7  +57.8 (+60%)
agents                          12        13  +1 (+8%)
feature flow (adversary-native): two builds
  prototype   time n/a -> n/a min, cost $n/a -> $n/a
  integration time 25.5 -> 68.0 min, cost $2.09 -> $7.89
cost split: agents $7.77, rework $0.12, coordinator $11.59, total $19.48
concurrency: peak 9 at once (projected 8); critical path actual T2; projected T1 > T4 > T12 (25.5 min)
model mix: haiku 2 tasks $0.04, sonnet 11 tasks $7.86, coordinator opus $11.59, coordinator sonnet $0.00
quality: tests 1899 passed, 1 failed; first-time pass 1/1 (100%); rework dispatches 1; open incidents 184

task  model      pred  actual  delta             cost
T2    sonnet     10.1    54.9  +44.8 (+443%)   $2.394
T1    sonnet     10.1    25.5  +15.4 (+152%)   $1.336
T9    haiku       5.2    19.6  +14.4 (+276%)   $0.018
T11   sonnet     10.1     1.7  -8.4 (-83%)     $0.189
T5    sonnet     10.1     2.6  -7.5 (-74%)     $0.655
(+8 smaller misses; `superlite-cli report --json` lists all)

agent cost table:
| agent | model | wall_min | tokens | usd |
| --- | --- | --- | --- | --- |
| a2eeb3d8dca9080de | sonnet | 16.8058 | 2308880 | 1.3069 |
| a406f99fbb003204d | sonnet | 29967442.6902 | 0 | 0.0 |
| a43e3379ef3597384 | sonnet | 29967449.8604 | 0 | 0.0 |
| a526c476c60a7dd4c | sonnet | 24.0747 | 3118719 | 1.1631 |
| a52dfe966f7ebb45a | opus | 16.8519 | 1179775 | 2.7312 |
| a5660c78eab01723a | sonnet | 0.8831 | 169143 | 0.1197 |
| a6c15836be0a2cc12 | sonnet | 29967454.0778 | 0 | 0.0 |
| a8de6db66a40f50c1 | sonnet | 23.1128 | 3833998 | 1.321 |
| a9ed6bb3f168175f3 | haiku | 19.6211 | 585360 | 0.0182 |
| a9f60d25c4d9e145b | sonnet | 33.3449 | 3573866 | 1.5364 |
| aa38bfe202b335f4a | sonnet | 25.074 | 2056884 | 1.1856 |
| ac4c27965099cba04 | haiku | 13.1705 | 461075 | 0.0173 |
| ae720567fabccc09b | sonnet | 21.9785 | 2250883 | 1.2228 |
| totals |  | 89902541.5457 | 19538583 | 10.6222 |
cost source: est

trend (last 4 runs): first-time pass n/a -> n/a -> n/a -> 100%; findings 1 -> 0 -> 0 -> 0; rework+fixer cost 0% -> 10% -> 11% -> 2%
lessons: 11 cached, 0 proven
takeaway: ran 167% slower than projected; cost 277% over; biggest miss T2
