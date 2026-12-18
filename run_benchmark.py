# Merge Sort vs Quick Sort benchmark runner.
# Usage: python run_benchmark.py --label "My laptop"
# Needs Python 3.9+ and g++ with C++20. No extra packages.

import argparse
import array
import csv
import gzip
import hashlib
import json
import os
import platform
import random
import re
import shutil
import statistics
import struct
import subprocess
import sys
import threading
import time
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "source_elevation_m.csv.gz")
METADATA_FILE = os.path.join(BASE_DIR, "source_metadata.json")
CPP_FILE = os.path.join(BASE_DIR, "benchmark.cpp")

MAIN_SIZES = (1_000, 10_000, 100_000, 500_000)
PIVOT_SIZES = (256, 1_024, 4_096)
ORDERS = ("shuffled", "ascending", "descending", "nearly_sorted")
DISTRIBUTIONS = ("unique", "elevation", "eight_keys")
MAIN_PATTERNS = tuple(f"{o}:{d}" for d in DISTRIBUTIONS for o in ORDERS) + ("constant:all_equal",)
PIVOT_PATTERNS = ("shuffled:unique", "ascending:unique", "descending:unique")
SAMPLES = 5
SOURCE_ROWS = 581_012

BUILD_FLAGS = ["-std=c++20", "-O3", "-fno-optimize-sibling-calls", "-DNDEBUG", "-Wall", "-Wextra", "-Wpedantic"]
SESSIONS = 5
PAIRS_PER_SESSION = 4
SESSION_GAP_SECONDS = 8
SESSION_TIMEOUT_SECONDS = 900
ARMS = {
    "main": ("recursive_merge", "recursive_quick_median3"),
    "pivot": ("recursive_quick_median3", "recursive_quick_last"),
}

# SHA-256 of all 305 arrays; the same on every machine.
EXPECTED_INPUT_SHA256 = "855d0d919079b072ddb760eaacc77f4c8b76a16085d6047ee98ecc9492b67185"


# --------- 1) Small helpers ---------


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2) + "\n")


def write_csv(path: str, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_csv(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def run_text(command: list[str], timeout: int = 30):
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return done.stdout.strip() if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def step(message: str) -> None:
    print(f"\n== {message}", flush=True)


# --------- 2) Building the input arrays ---------


def read_elevations() -> list[int]:
    with gzip.open(DATA_FILE, "rt", encoding="ascii") as f:
        if f.readline().strip() != "elevation_m":
            raise ValueError("Unexpected column title in the data file.")
        elevations = [int(line) for line in f]

    if len(elevations) != SOURCE_ROWS:
        raise ValueError(f"Expected {SOURCE_ROWS} rows, got {len(elevations)}.")
    return elevations


def make_arrays(size: int, sample: int, elevations: list[int], patterns):
    seed = 730_000_000 + 10 * size + sample
    rng = random.Random(seed)
    rows = rng.sample(range(len(elevations)), size)
    raw = [elevations[r] for r in rows]

    base = {
        "unique": [v * 1_000_000 + r + 1 for v, r in zip(raw, rows)],  # unique = elevation * 10^6 + row number.
        "elevation": raw,
        "eight_keys": [v % 8 for v in raw],
        "all_equal": [raw[0]] * size,
    }

    sorted_keys = {}
    distinct = {}
    for pattern in patterns:
        order, distribution = pattern.split(":")
        if distribution not in sorted_keys:
            sorted_keys[distribution] = sorted(base[distribution])
            distinct[distribution] = len(set(base[distribution]))
        ascending = sorted_keys[distribution]

        if order in ("shuffled", "constant"):
            keys = base[distribution]
        elif order == "ascending":
            keys = ascending
        elif order == "descending":
            keys = ascending[::-1]
        elif order == "nearly_sorted":
            # Swap random pairs covering 2% of the positions.
            keys = ascending.copy()
            positions = random.Random(seed + 10_000_000).sample(range(size), 2 * (size // 100))
            for a, b in zip(positions[::2], positions[1::2]):
                keys[a], keys[b] = keys[b], keys[a]
        else:
            raise ValueError(f"Unknown pattern {pattern}.")

        moved = sum(x != y for x, y in zip(ascending, keys)) if order == "nearly_sorted" else ""
        yield pattern, seed, keys, distinct[distribution], moved


def to_bytes(keys: list[int]) -> bytes:
    values = array.array("q", keys)
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def prepare(out_dir: str, work_dir: str):
    metadata = json.load(open(METADATA_FILE, "r", encoding="utf-8"))
    if sha256_file(DATA_FILE) != metadata["projection_sha256"]:
        raise ValueError("The data file checksum does not match source_metadata.json.")
    elevations = read_elevations()

    suites = [("main", MAIN_SIZES, MAIN_PATTERNS), ("pivot", PIVOT_SIZES, PIVOT_PATTERNS)]
    count = SAMPLES * sum(len(sizes) * len(patterns) for _, sizes, patterns in suites)

    manifest = []
    fingerprint = hashlib.sha256()
    with open(os.path.join(work_dir, "arrays.bin"), "wb") as f:

        def put(data: bytes) -> None:
            f.write(data)
            fingerprint.update(data)

        put(struct.pack("<I", count))
        for suite, sizes, patterns in suites:
            for size in sizes:
                for sample in range(1, SAMPLES + 1):
                    for pattern, seed, keys, distinct, moved in make_arrays(size, sample, elevations, patterns):
                        data = to_bytes(keys)
                        order, distribution = pattern.split(":")
                        put(struct.pack("<II", size, int(suite == "pivot")))
                        put(data)
                        manifest.append(
                            {
                                "array_index": len(manifest),
                                "array_id": f"{suite}-{size:06d}-{order}-{distribution}-s{sample}",
                                "suite": suite,
                                "size": size,
                                "order": order,
                                "distribution": distribution,
                                "sample": sample,
                                "seed": seed,
                                "distinct_keys": distinct,
                                "positions_changed_from_ascending": moved,
                                "sha256_int64_le": hashlib.sha256(data).hexdigest(),
                                "first_8_keys": " ".join(map(str, keys[:8])),
                            }
                        )

    if len(manifest) != count:
        raise ValueError("Wrong number of arrays.")
    write_csv(os.path.join(out_dir, "array_manifest.csv"), manifest)

    digest = fingerprint.hexdigest()
    if digest != EXPECTED_INPUT_SHA256:
        raise ValueError("The arrays differ from the agreed arrays, so results would not be comparable.")
    print(f"Prepared {count} arrays, input fingerprint {digest[:16]}...")
    return manifest, digest


# --------- 3) Machine information ---------


def powershell_json(command: str):
    text = run_text(["powershell", "-NoProfile", "-Command", command + " | ConvertTo-Json -Compress"], 60)
    try:
        return json.loads(text) if text else None
    except json.JSONDecodeError:
        return None


def power_status():
    if os.name == "nt":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_byte),
                ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte),
                ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", ctypes.c_ulong),
                ("BatteryFullLifeTime", ctypes.c_ulong),
            ]

        s = Status()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return None
        percent = None if s.BatteryLifePercent in (-1, 255) else s.BatteryLifePercent
        return {"on_ac_power": {0: False, 1: True}.get(s.ACLineStatus), "battery_percent": percent}

    supplies = "/sys/class/power_supply"
    if os.path.isdir(supplies):
        for name in os.listdir(supplies):
            online = os.path.join(supplies, name, "online")
            if os.path.exists(online):
                return {"on_ac_power": open(online).read().strip() == "1"}
    return None


def machine_info() -> dict:
    info = {
        "os": platform.platform(),
        "machine": platform.machine(),
        "logical_cpu_count": os.cpu_count(),
        "python": platform.python_version(),
    }

    if os.name == "nt":
        info["computer"] = powershell_json(
            "Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer,Model,TotalPhysicalMemory"
        )
        info["cpu"] = powershell_json(
            "Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors,"
            "MaxClockSpeed,L2CacheSize,L3CacheSize"
        )
        info["os_detail"] = powershell_json(
            "Get-CimInstance Win32_OperatingSystem | Select-Object Caption,Version,BuildNumber"
        )
        info["power_scheme"] = run_text(["powercfg", "/GETACTIVESCHEME"])
    elif sys.platform.startswith("linux"):
        cpuinfo = open("/proc/cpuinfo", errors="replace").read() if os.path.exists("/proc/cpuinfo") else ""
        name = re.search(r"model name\s*:\s*(.*)", cpuinfo)
        info["cpu"] = {"Name": name.group(1).strip() if name else platform.processor()}
        meminfo = open("/proc/meminfo").read() if os.path.exists("/proc/meminfo") else ""
        mem = re.search(r"MemTotal:\s*(\d+)", meminfo)
        info["computer"] = {"TotalPhysicalMemory": int(mem.group(1)) * 1024 if mem else None}
    elif sys.platform == "darwin":
        info["cpu"] = {"Name": run_text(["sysctl", "-n", "machdep.cpu.brand_string"])}
        info["computer"] = {
            "Model": run_text(["sysctl", "-n", "hw.model"]),
            "TotalPhysicalMemory": run_text(["sysctl", "-n", "hw.memsize"]),
        }

    info["power"] = power_status()
    return info


def cpu_times():
    # Returns (busy, total) CPU time of the whole system.
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        t = [wintypes.FILETIME() for _ in range(3)]
        if not ctypes.windll.kernel32.GetSystemTimes(*(ctypes.byref(x) for x in t)):
            return None
        idle, kernel, user = [(x.dwHighDateTime << 32) + x.dwLowDateTime for x in t]
        return kernel + user - idle, kernel + user

    if os.path.exists("/proc/stat"):
        fields = [int(x) for x in open("/proc/stat").readline().split()[1:]]
        idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
        return sum(fields) - idle, sum(fields)
    return None


def busy_percent(before, after):
    if not before or not after or after[1] == before[1]:
        return None
    return round(100 * (after[0] - before[0]) / (after[1] - before[1]), 2)


def read_cpu_speed():
    # Windows: % of base clock. Linux: MHz.
    if os.name == "nt":
        text = run_text(["typeperf", r"\Processor Information(_Total)\% Processor Performance", "-sc", "1"], 10)
        if text:
            for line in text.splitlines():
                parts = [p.strip('" ') for p in line.split('","')]
                if len(parts) == 2:
                    try:
                        return float(parts[1])
                    except ValueError:
                        pass
        return None

    if os.path.exists("/proc/cpuinfo"):
        mhz = [float(x) for x in re.findall(r"cpu MHz\s*:\s*([\d.]+)", open("/proc/cpuinfo").read())]
        return round(statistics.mean(mhz), 1) if mhz else None
    return None


class SpeedSampler:
    # Reads the CPU speed once a second while a session runs.
    def __init__(self):
        self.samples = []
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def loop(self) -> None:
        while not self.stop_event.is_set():
            value = read_cpu_speed()
            if value is not None:
                self.samples.append(value)
            self.stop_event.wait(1.0)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop_event.set()
        self.thread.join(timeout=15)

    def summary(self):
        if not self.samples:
            return None
        return {
            "unit": "% of base clock" if os.name == "nt" else "MHz",
            "min": min(self.samples),
            "median": statistics.median(self.samples),
            "max": max(self.samples),
            "samples": len(self.samples),
        }


# --------- 4) Compile and run ---------


def compile_benchmark(work_dir: str):
    compiler = shutil.which("g++")
    if compiler is None:
        raise RuntimeError("g++ was not found. Install a C++20 g++ (for example MSYS2 or WinLibs).")

    version = run_text([compiler, "--version"]).splitlines()[0]
    exe = os.path.join(work_dir, "benchmark.exe" if os.name == "nt" else "benchmark")
    subprocess.run([compiler, *BUILD_FLAGS, CPP_FILE, "-o", exe], check=True)
    return exe, compiler, version


def count_operations(exe: str, work_dir: str, out_dir: str, manifest: list[dict]) -> None:
    path = os.path.join(work_dir, "counts.csv")
    subprocess.run([exe, "count", os.path.join(work_dir, "arrays.bin"), path], check=True, timeout=1800)

    rows = read_csv(path)
    for row in rows:
        row["array_id"] = manifest[int(row["array_index"])]["array_id"]
    write_csv(os.path.join(out_dir, "operation_counts.csv"), rows)


def measure(exe: str, work_dir: str, out_dir: str, manifest: list[dict]) -> list[dict]:
    sessions = []
    raw_rows = []

    for session in range(1, SESSIONS + 1):
        if session > 1:
            time.sleep(SESSION_GAP_SECONDS)

        raw_path = os.path.join(work_dir, f"session_{session}.csv")
        started = datetime.now(timezone.utc)
        before = cpu_times()
        with SpeedSampler() as speed:
            result = subprocess.run(
                [exe, "time", os.path.join(work_dir, "arrays.bin"), raw_path, str(session)],
                timeout=SESSION_TIMEOUT_SECONDS,
                capture_output=True,
                text=True,
            )
        after = cpu_times()

        if result.returncode != 0:
            raise RuntimeError(f"Session {session} failed: {result.stderr.strip()}")

        elapsed = (datetime.now(timezone.utc) - started).total_seconds()
        sessions.append(
            {
                "session": session,
                "start_utc": started.isoformat(),
                "process_elapsed_seconds": round(elapsed, 3),
                "system_cpu_busy_percent_during_session": busy_percent(before, after),
                "cpu_speed_during_session": speed.summary(),
                "power": power_status(),
                "benchmark_log": result.stdout.strip(),
            }
        )
        print(f"  session {session}/{SESSIONS}: {elapsed:.1f} s, CPU busy {sessions[-1]['system_cpu_busy_percent_during_session']}%", flush=True)
        raw_rows.extend(read_csv(raw_path))

    for row in raw_rows:
        entry = manifest[int(row["array_index"])]
        row["array_id"] = entry["array_id"]
        row["reference_algorithm"], row["candidate_algorithm"] = ARMS[entry["suite"]]
    write_csv(os.path.join(out_dir, "raw_timings.csv"), raw_rows)

    return sessions


# --------- 5) Summary ---------


def stats_ms(samples: list[float]) -> dict:
    q = statistics.quantiles(samples, n=4, method="inclusive")
    return {"median": statistics.median(samples) / 1e6, "q1": q[0] / 1e6, "q3": q[2] / 1e6}


def compare(reference: list[float], candidate: list[float], ratios: list[float]) -> dict:
    result = {}
    for name, samples in (("reference", reference), ("candidate", candidate)):
        for key, value in stats_ms(samples).items():
            result[f"{name}_{key}_ms"] = f"{value:.6f}"
    result["median_paired_candidate_over_reference"] = f"{statistics.median(ratios):.5f}"
    return result


def summarize(out_dir: str, manifest: list[dict], sessions: list[dict]) -> list[dict]:
    trials = defaultdict(dict)
    for row in read_csv(os.path.join(out_dir, "raw_timings.csv")):
        key = (int(row["session"]), int(row["pair"]))
        if key in trials[int(row["array_index"])]:
            raise ValueError("Repeated trial in the timing data.")
        trials[int(row["array_index"])][key] = row

    expected = {(s, p) for s in range(1, SESSIONS + 1) for p in range(1, PAIRS_PER_SESSION + 1)}

    counts = defaultdict(dict)
    for row in read_csv(os.path.join(out_dir, "operation_counts.csv")):
        counts[int(row["array_index"])][row["algorithm"]] = row

    busiest = max(sessions, key=lambda s: s["system_cpu_busy_percent_during_session"] or 0)["session"]

    # Level 1: median of the 20 timings of each array.
    per_array = []
    scenarios = defaultdict(list)
    for entry in manifest:
        i = int(entry["array_index"])
        reference, candidate = ARMS[entry["suite"]]
        pairs = trials[i]
        if pairs.keys() != expected:
            raise ValueError(f"Wrong number of trials for {entry['array_id']}.")

        batch = 32 if int(entry["size"]) <= 1000 else 1
        starts = Counter()
        runs = []
        for (session, pair), trial in pairs.items():
            starts[session, (pair - 1) // 2, trial["first_arm"]] += 1
            a = int(trial["reference_batch_ns"]) / batch
            b = int(trial["candidate_batch_ns"]) / batch
            if min(a, b) <= 0:
                raise ValueError("Non-positive time.")
            runs.append((session, a, b, b / a, trial["first_arm"]))

        if len(starts) != len(expected) or any(n != 1 for n in starts.values()):
            raise ValueError(f"Unbalanced trial order for {entry['array_id']}.")

        a_times = [r[1] for r in runs]
        b_times = [r[2] for r in runs]
        ratios = [r[3] for r in runs]
        fields = ("array_id", "suite", "size", "order", "distribution", "sample", "distinct_keys")
        per_array.append(
            {
                **{f: entry[f] for f in fields},
                "reference_algorithm": reference,
                "candidate_algorithm": candidate,
                "timed_pairs": len(pairs),
                **compare(a_times, b_times, ratios),
            }
        )

        scenario = (entry["suite"], int(entry["size"]), entry["order"], entry["distribution"])
        scenarios[scenario].append(
            (statistics.median(a_times), statistics.median(b_times), statistics.median(ratios), runs, counts[i])
        )
    write_csv(os.path.join(out_dir, "per_array_timings.csv"), per_array)

    # Level 2: median of the 5 array medians of each scenario.
    summary = []
    session_rows = []
    for (suite, size, order, distribution), items in scenarios.items():
        reference, candidate = ARMS[suite]
        a_times, b_times, ratios, all_runs, all_counts = zip(*items)
        fields = {
            "suite": suite,
            "size": size,
            "order": order,
            "distribution": distribution,
            "reference_algorithm": reference,
            "candidate_algorithm": candidate,
        }

        session_ratios = []
        for session in range(1, SESSIONS + 1):
            per_input = [statistics.median(r[3] for r in runs if r[0] == session) for runs in all_runs]
            session_ratios.append(statistics.median(per_input))
            session_rows.append(
                {**fields, "session": session, "median_paired_candidate_over_reference": f"{session_ratios[-1]:.5f}"}
            )

        if SESSIONS > 1:
            without_busiest = statistics.median(
                statistics.median(r[3] for r in runs if r[0] != busiest) for runs in all_runs
            )
        else:
            without_busiest = float("nan")

        operations = {}
        for arm, name in (("reference", reference), ("candidate", candidate)):
            for metric in ("comparisons", "moves", "max_recursion_depth"):
                operations[f"{arm}_median_{metric}"] = int(statistics.median(int(c[name][metric]) for c in all_counts))

        summary.append(
            {
                **fields,
                "arrays": len(items),
                "timed_pairs_per_algorithm": len(items) * len(expected),
                **compare(a_times, b_times, ratios),
                "session_ratio_min": f"{min(session_ratios):.5f}",
                "session_ratio_max": f"{max(session_ratios):.5f}",
                "sessions_candidate_faster": sum(r < 1 for r in session_ratios),
                "ratio_without_busiest_session": f"{without_busiest:.5f}",
                **operations,
            }
        )

    write_csv(os.path.join(out_dir, "comparison_tables.csv"), summary)
    write_csv(os.path.join(out_dir, "session_ratios.csv"), session_rows)
    return summary, busiest


# --------- 6) Main ---------


def main():
    global SESSIONS

    parser = argparse.ArgumentParser(description="Merge Sort vs Quick Sort benchmark.")
    parser.add_argument("--label", required=True, help='A name for this machine, e.g. "Laptop".')
    parser.add_argument("--quick", action="store_true", help="Smoke test: one session only.")
    args = parser.parse_args()
    if args.quick:
        SESSIONS = 1

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    label = re.sub(r"[^A-Za-z0-9]+", "_", args.label).strip("_") or "machine"
    out_dir = os.path.join(BASE_DIR, "results", f"{label}_{stamp}")
    work_dir = os.path.join(out_dir, "_work")
    os.makedirs(work_dir)
    started = time.time()

    step("Checking this machine")
    info = machine_info()
    if (info.get("power") or {}).get("on_ac_power") == False:
        print("  WARNING: running on battery. Plug in the charger.")
    before = cpu_times()
    time.sleep(3)
    idle_busy = busy_percent(before, cpu_times())
    print(f"  CPU busy before start: {idle_busy}%")
    if idle_busy is not None and idle_busy > 25:
        print("  WARNING: the computer is busy. Close other programs.")

    step("Preparing the 305 input arrays")
    manifest, input_hash = prepare(out_dir, work_dir)

    step("Compiling benchmark.cpp")
    exe, compiler, version = compile_benchmark(work_dir)
    print(f"  {version}  flags: {' '.join(BUILD_FLAGS)}")

    step("Counting comparisons and moves (not timed)")
    count_operations(exe, work_dir, out_dir, manifest)

    step(f"Running {SESSIONS} timed sessions")
    sessions = measure(exe, work_dir, out_dir, manifest)

    step("Summarizing")
    summary, busiest = summarize(out_dir, manifest, sessions)

    environment = {
        "label": args.label,
        "smoke_test_only": args.quick,
        "run_started_local": stamp,
        "machine": info,
        "cpu_busy_percent_before_start": idle_busy,
        "compiler": version,
        "compile_flags": BUILD_FLAGS,
        "clock": "QueryPerformanceCounter" if os.name == "nt" else "std::chrono::steady_clock",
        "pinned_to_one_logical_cpu": True,
        "sorts_per_batch": "32 for up to 1,000 keys, one above 1,000 keys",
        "sessions_count": SESSIONS,
        "measured_pairs_per_array_per_session": PAIRS_PER_SESSION,
        "warmup_pairs_per_array_per_session": 1,
        "between_session_pause_seconds": SESSION_GAP_SECONDS,
        "busiest_session": busiest,
        "input_fingerprint_sha256": input_hash,
        "source_projection_sha256": sha256_file(DATA_FILE),
        "benchmark_cpp_sha256": sha256_file(CPP_FILE),
        "run_benchmark_py_sha256": sha256_file(os.path.abspath(__file__)),
        "executable_sha256": sha256_file(exe),
        "total_wall_seconds": round(time.time() - started, 1),
        "sessions": sessions,
    }
    write_json(os.path.join(out_dir, "environment.json"), environment)
    shutil.rmtree(work_dir)

    zip_path = out_dir + ".zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(out_dir)):
            z.write(os.path.join(out_dir, name), f"{os.path.basename(out_dir)}/{name}")

    main_rows = [r for r in summary if r["suite"] == "main"]
    quick_wins = sum(float(r["median_paired_candidate_over_reference"]) < 1 for r in main_rows)
    print(f"\nDone in {environment['total_wall_seconds']} s.")
    print(f"Quick Sort had the lower paired time in {quick_wins} of {len(main_rows)} main cases.")
    print(f"Results folder: {out_dir}")
    print(f"Send this file back: {zip_path}")


if __name__ == "__main__":
    main()
