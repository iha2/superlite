# superlite build report

projection: fixed forecast saved at lint 2026-12-02T06:46:46 (plan edited since)

                         Projected    Actual  Delta
wall-clock (min)              11.1      16.6  +5.5 (+50%)
agent cost (USD, +rework)      0.90      1.71  +0.80 (+89%)
task-minutes                  33.3      40.2  +6.9 (+21%)
agents                           6        14  +8 (+133%)
cost split: agents $1.71, rework $0.00, coordinator $23.49, total $25.20
concurrency: peak 5 at once (projected 5); critical path actual T2 T3; projected T1 > T3 (11.1 min)
model mix: haiku 2 tasks $0.02, sonnet 4 tasks $1.68, coordinator opus $23.49
quality: tests 12 passed, 0 failed; first-time pass n/a; rework dispatches 0; open incidents 24

task  model      pred  actual  delta             cost
T1    sonnet      5.5     3.3  -2.3 (-41%)     $0.200
T5    sonnet      5.5     3.9  -1.7 (-30%)     $0.247
T4    haiku       5.5     4.0  -1.5 (-28%)     $0.004
T3    sonnet      5.5     6.9  +1.4 (+25%)     $0.748
T2    sonnet      5.5     6.0  +0.5 (+9%)      $0.490
(+1 smaller misses; `superlite-cli report --json` lists all)

agent cost table:
| agent | model | wall_min | tokens | usd |
| --- | --- | --- | --- | --- |
| a2501c59d552640b1 | haiku | 16.0395 | 554351 | 0.0184 |
| a2e9a85f51e655440 | opus | 0.428 | 19240 | 0.1042 |
| a543a0fc26e00499e | sonnet | 29937063.5675 | 0 | 0.0 |
| a7842004483c5c110 | sonnet | 0.9256 | 114045 | 0.0887 |
| a7f44319a86e8fb2c | sonnet | 2.3033 | 539255 | 0.2366 |
| a890e5a7dddb690a5 | sonnet | 13.8179 | 1444780 | 0.5987 |
| a8cc34b6c87127b45 | sonnet | 9.2508 | 270473 | 0.2634 |
| a91435d846425a56e | haiku | 4.0844 | 71190 | 0.0041 |
| a921e6d5c0f9fdf6a | sonnet | 29935620.1392 | 0 | 0.0 |
| a9a353cd12036ec70 | sonnet | 0.995 | 177991 | 0.1317 |
| ac2ee8e8ebbe8b1af | sonnet | 29937044.845 | 0 | 0.0 |
| ad5b5cc1c2623038e | sonnet | 9.2625 | 460335 | 0.3658 |
| af45babe84deabffc | sonnet | 29937055.4443 | 0 | 0.0 |
| afab125a7b4776a1e | sonnet | 29937049.433 | 0 | 0.0 |
| totals |  | 149683890.536 | 3651660 | 1.8116 |
cost source: est

trend (last 1 run): first-time pass n/a; findings 1; rework+fixer cost 0%
lessons: 6 cached, 0 proven
takeaway: ran 50% slower than projected; cost 89% over; biggest miss T1
