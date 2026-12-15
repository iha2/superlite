# superlite build report

projection: fixed forecast saved at lint 2026-12-14T00:00:50 (plan edited since)

                         Projected    Actual  Delta
wall-clock (min)              16.3       5.5  -10.8 (-66%)
agent cost (USD, +rework)      1.65      1.30  -0.34 (-21%)
task-minutes                  59.8      11.0  -48.8 (-82%)
agents                          11        11  +0 (+0%)
cost split: agents $1.16, rework $0.14, coordinator $33.87, total $35.18
concurrency: peak 4 at once (projected 7); critical path actual T3 T7 T10; projected T8 > T7 > T10 (16.3 min)
model mix: haiku 1 tasks $0.01, sonnet 5 tasks $1.15, unknown 1 tasks $0.14, coordinator opus $33.87, coordinator sonnet $0.00
quality: tests 218 passed, 0 failed; first-time pass n/a; rework dispatches 1; open incidents 83

task  model      pred  actual  delta             cost
T9    ?           5.4     0.0  -5.4 (-100%)    $0.143
T7    sonnet      5.4     0.7  -4.8 (-88%)     $0.090
T0    haiku       5.4     0.7  -4.7 (-87%)     $0.009
T10   sonnet      5.4     1.3  -4.1 (-76%)     $0.127
T8    sonnet      5.4     2.2  -3.2 (-59%)     $0.297
(+2 smaller misses; `superlite-cli report --json` lists all)

agent cost table:
| agent | model | wall_min | tokens | usd |
| --- | --- | --- | --- | --- |
| a06e3f19c7364ccf8 | sonnet | 3.0379 | 891900 | 0.387 |
| a0c6c6b2710854a6b | sonnet | 11.1377 | 187070 | 0.1434 |
| a12bab57eea6b02bf | opus | 16.5851 | 1548394 | 1.1639 |
| a2f4b5d9d8abc48c5 | sonnet | 29953752.5932 | 0 | 0.0 |
| a463dfff84f74b440 | sonnet | 3.8141 | 732666 | 0.3396 |
| a4f94044183f66249 | haiku | 0.6946 | 170856 | 0.0086 |
| a7b13ed9139453915 | opus | 35.6862 | 2089366 | 1.5342 |
| a7b37d5c64c1e355f | sonnet | 5.5355 | 1133111 | 0.4262 |
| a960db83af877e057 | opus | 0.6709 | 30866 | 0.1949 |
| acc12d059b53677a4 | sonnet | 3.2857 | 581408 | 0.3364 |
| ae80d4b5b48dbc436 | sonnet | 4.2078 | 378907 | 0.1854 |
| totals |  | 29953837.2487 | 7744544 | 4.7196 |
cost source: est

trend (last 3 runs): first-time pass n/a -> n/a -> n/a; findings 1 -> 0 -> 0; rework+fixer cost 0% -> 10% -> 11%
lessons: 9 cached, 0 proven
takeaway: ran 66% faster than projected; cost 21% under; biggest miss T9
