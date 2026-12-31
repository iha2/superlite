# superlite build report

projection: fixed forecast saved at lint 2026-12-23T12:35:16 (plan edited since)

                         Projected    Actual  Delta
wall-clock (min)               2.2     490.0  +487.8 (+22051%)
agent cost (USD, +rework)      0.98      2.65  +1.68 (+171%)
task-minutes                  14.6      51.8  +37.2 (+254%)
agents                           8        17  +9 (+112%)
cost split: agents $2.21, rework $0.44, coordinator $8.22, total $10.87
concurrency: peak 8 at once (projected 8); critical path actual T1; projected T1 (2.2 min)
model mix: haiku 1 tasks $0.03, sonnet 8 tasks $2.63, coordinator opus $8.22, coordinator sonnet $0.00
quality: tests 3173 passed, 659 failed; first-time pass 4/6 (66%); rework dispatches 3; open incidents 773

task  model      pred  actual  delta             cost
T7    sonnet      1.9    12.5  +10.6 (+547%)   $0.361
T4    sonnet      1.9     9.2  +7.3 (+387%)    $0.441
T2    sonnet      1.6     5.2  +3.6 (+221%)    $0.329
T1    sonnet      2.2     4.9  +2.7 (+121%)    $0.606  first-time miss
T3    sonnet      1.7     3.8  +2.1 (+127%)    $0.313
(+4 smaller misses; `superlite-cli report --json` lists all)

agent cost table:
| agent | model | wall_min | tokens | usd |
| --- | --- | --- | --- | --- |
| a1034a8792312f66b | sonnet | 4.884 | 647750 | 0.4071 |
| a127045b19c09172c | sonnet | 1.3798 | 407280 | 0.1842 |
| a1d19c7881e36df96 | sonnet | 2.2505 | 324598 | 0.14 |
| a1ed33a4987f58f90 | sonnet | 2.7127 | 407685 | 0.2153 |
| a2ee271a96f3ab886 | sonnet | 0.0 | 287222 | 0.1644 |
| a43361ba1c5aa3e47 | sonnet | 0.5532 | 129009 | 0.0815 |
| a4f922f453d8c7907 | sonnet | 1.2234 | 361197 | 0.1954 |
| a5f68a7f8ac7fc4d2 | sonnet | 7.7915 | 519188 | 0.2563 |
| a765c3aa0574b9646 | sonnet | 2.9891 | 331461 | 0.2287 |
| a91177aa6d4dc41d4 | sonnet | 1.5737 | 218075 | 0.118 |
| ab1a8f9c6bdac2e9c | sonnet | 2.1457 | 344488 | 0.1382 |
| ac727b51a0148ef87 | sonnet | 11.3179 | 260361 | 0.1659 |
| ac73a457649fb666a | haiku | 11.5729 | 914091 | 0.0293 |
| ac83451cbdd717684 | sonnet | 2.3027 | 132435 | 0.0848 |
| ad00e1262bcd27a5a | opus | 0.4171 | 31382 | 0.1707 |
| ad69e290363f403b8 | sonnet | 2.5385 | 158204 | 0.114 |
| affaea3b48a8afb89 | sonnet | 1.7625 | 230441 | 0.1315 |
| totals |  | 57.4152 | 5704867 | 2.8253 |
cost source: est

trend (last 1 run): first-time pass 67%; findings 0; rework+fixer cost 17%
lessons: 3 cached, 0 proven
takeaway: ran 22051% slower than projected; cost 171% over; biggest miss T7
