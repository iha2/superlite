# superlite build report

projection: fixed forecast saved at lint 2026-12-27T03:03:38 (plan edited since)

                         Projected    Actual  Delta
wall-clock (min)               2.2      10.4  +8.3 (+384%)
agent cost (USD, +rework)      1.30      2.81  +1.50 (+115%)
task-minutes                  19.0      22.1  +3.1 (+16%)
agents                          10        15  +5 (+50%)
cost split: agents $2.12, rework $0.69, coordinator $93.06, total $95.87
concurrency: peak 6 at once (projected 10); critical path actual T3; projected T2 (2.2 min)
model mix: sonnet 8 tasks $2.56, unknown 3 tasks $0.25, coordinator opus $93.06, coordinator sonnet $0.00
quality: tests n/a (no test-summary.json); first-time pass 0/1 (0%); rework dispatches 5; open incidents 6

task  model      pred  actual  delta             cost
T5    sonnet      2.0     5.5  +3.5 (+170%)    $0.892  first-time miss
T8    sonnet      1.9     5.0  +3.0 (+157%)    $0.303
T6    sonnet      1.7     0.0  -1.6 (-100%)    $0.002
T3    sonnet      1.7     3.1  +1.4 (+81%)     $0.559
T1    sonnet      2.1     3.3  +1.2 (+60%)     $0.446
(+6 smaller misses; `superlite-cli report --json` lists all)

agent cost table:
| agent | model | wall_min | tokens | usd |
| --- | --- | --- | --- | --- |
| a045d7f015bd88ee5 | sonnet | 1.2247 | 225305 | 0.1801 |
| a09e5b0ab2e6c0d25 | sonnet | 0.0 | 52771 | 0.0486 |
| a1b0cbca06df98d95 | sonnet | 3.0182 | 419483 | 0.2743 |
| a351080ec9d760908 | sonnet | 2.5026 | 1005364 | 0.3903 |
| a51fdcaeaddd0c1f3 | sonnet | 4.995 | 867090 | 0.3035 |
| a5471e288d669e2a7 | sonnet | 1.1413 | 93887 | 0.0799 |
| a7d6f0ab3ad8e99a1 | sonnet | 1.2582 | 121011 | 0.1087 |
| a8b15e28a48a10859 | sonnet | 2.6402 | 198204 | 0.118 |
| a8da7f568824af809 | opus | 0.0 | 21902 | 0.1145 |
| a946106b36d9ad0a3 | sonnet | 1.7015 | 182763 | 0.114 |
| a9df1752a63872992 | sonnet | 2.2547 | 194606 | 0.1359 |
| aae3c141247978542 | sonnet | 1.5864 | 262839 | 0.2176 |
| aaf90807045da5c29 | sonnet | 2.0703 | 334261 | 0.2658 |
| abae861d513a6251f | sonnet | 3.5407 | 686697 | 0.3439 |
| acdedc18952c95ac8 | sonnet | 2.5279 | 541428 | 0.227 |
| totals |  | 30.4617 | 5207611 | 2.9221 |
cost source: est

trend (last 1 run): first-time pass 0%; findings 0; rework+fixer cost 25%
lessons: 6 cached, 0 proven
takeaway: ran 384% slower than projected; cost 115% over; biggest miss T5
