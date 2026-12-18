# Merge Sort vs Quick Sort Benchmark

Benchmark code and results for our paper *"Experimental Performance Comparison of Recursive Merge Sort and Quick Sort"* (Methods of Scientific Research, Palestine Polytechnic University).

**Authors:** Basel Al-Jabari, Belal Al-Amleh, Abdalmajid Bregeith
**Language:** C++20 (sorting and timing) + Python 3 (input generation, running and summary)
**Data:** elevation column of the UCI Covertype dataset ([doi:10.24432/C50K5N](https://doi.org/10.24432/C50K5N), CC BY 4.0)

## What is tested

| | Main test | Pivot test |
|---|---|---|
| Algorithms | Recursive Merge Sort vs recursive Quick Sort (median-of-three pivot, 3-way partition) | Quick Sort with median-of-three pivot vs last-element pivot |
| Sizes | 1,000 / 10,000 / 100,000 / 500,000 | 256 / 1,024 / 4,096 |
| Inputs | unique, elevation, eight keys × shuffled, ascending, descending, nearly sorted + all equal | unique × shuffled, ascending, descending |
| Scenarios | 52 | 9 |
| Timings per algorithm per scenario | 100 (5 arrays × 5 sessions × 4 pairs) | 100 |

## How to run

Requirements: Python 3.9+ and g++ with C++20 support. No extra packages.

```text
python run_benchmark.py --label "My laptop"
```

The script builds the 305 input arrays (and checks their SHA-256 fingerprint), compiles `benchmark.cpp` with

```text
g++ -std=c++20 -O3 -fno-optimize-sibling-calls -DNDEBUG
```

counts comparisons, moves and recursion depth, runs 5 timed sessions on one pinned CPU core, records the machine details and writes everything to `results/<label>_<date>_<time>/`.

For fair results: plug in the charger, close other programs and do not use the computer while it runs (about 2 minutes).

## Files

```text
benchmark.cpp               Merge Sort, Quick Sort (2 pivots), timer and operation counter
run_benchmark.py            Builds the arrays, compiles, runs and summarizes
source_elevation_m.csv.gz   Elevation column of Covertype (581,012 rows)
source_metadata.json        Source, license and checksums of the data
results/
  Basel_laptop_20261218_230726/   Computer A: laptop, i7-12650H, Windows 11
  Second_PC_20261219_000008/      Computer B: desktop, i7-11700F, Windows 10
```

Each results folder contains:

- `comparison_tables.csv`: one row per scenario (median times, quartiles, paired ratio, sessions won, operation counts).
- `environment.json`: CPU, RAM, OS, compiler, flags, power state, CPU load and speed per session.
- `raw_timings.csv`, `per_array_timings.csv`, `session_ratios.csv`, `operation_counts.csv`, `array_manifest.csv`: every timing and count behind the summary.

## Results

- Quick Sort (median-of-three) had the lower paired time in **52 of 52** scenarios on both computers.
- Shuffled unique keys were the closest case (Quick/Merge ratio 0.82 to 0.92).
- With many equal keys Quick Sort was much faster (ratio 0.04 to 0.05 for all-equal keys).
- On sorted input, the last-element pivot was up to 112 times slower than median-of-three.
