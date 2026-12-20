# RelayFlow window measurements

Values are medians of completed trials. Each output passed SHA-256 verification.

| Trial mode | Window | Throughput (MiB/s) | CPU (s) | Sampled RSS (MiB) | Recovery (ms) |
|---|---:|---:|---:|---:|---:|
| loopback | 1 | 7.05 | 0.215 | 20.39 | — |
| loopback | 2 | 7.72 | 0.195 | 20.83 | — |
| loopback | 4 | 7.73 | 0.199 | 20.46 | — |
| loopback | 8 | 7.73 | 0.202 | 20.71 | — |
| delayed link | 1 | 1.18 | 0.257 | 20.64 | — |
| delayed link | 2 | 2.19 | 0.227 | 20.58 | — |
| delayed link | 4 | 3.93 | 0.208 | 20.33 | — |
| delayed link | 8 | 5.60 | 0.236 | 20.39 | — |
| restart | 1 | 4.61 | 0.238 | 20.65 | 309.6 |
| restart | 2 | 4.90 | 0.226 | 20.74 | 310.3 |
| restart | 4 | 4.89 | 0.228 | 20.83 | 312.6 |
| restart | 8 | 4.91 | 0.205 | 20.52 | 309.2 |
