// The Messenger of Allah (Peace and blessings be upon him) said: "Whoever is humble for the sake of Allah, Allah will raise him".

/*
  Recursive Merge Sort vs recursive Quick Sort benchmark.

  Usage:
    benchmark time  arrays.bin output.csv session
    benchmark count arrays.bin output.csv

  time:  times both algorithms on every array (1 warm-up pair + 4 measured pairs).
  count: counts comparisons, moves and max recursion depth (not timed).

  Build: g++ -std=c++20 -O3 -fno-optimize-sibling-calls -DNDEBUG benchmark.cpp -o benchmark
*/

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#elif defined(__linux__)
#include <sched.h>
#endif

#include <bits/stdc++.h>

using namespace std;

#define endl '\n'
#define ll long long // ll = long long.

// ---------------- Counters (used only in count mode) ----------------

struct Counters {
  ll comparisons = 0, moves = 0;
  int depth = 0, maxDepth = 0;
};
Counters counters;

// Key that counts every comparison and every copy / move.
struct CountedKey {
  ll v = 0;
  CountedKey() = default;
  explicit CountedKey(ll value) : v(value) {}
  CountedKey(const CountedKey& o) : v(o.v) { counters.moves++; }
  CountedKey(CountedKey&& o) noexcept : v(o.v) { counters.moves++; }
  CountedKey& operator=(const CountedKey& o) { v = o.v; counters.moves++; return *this; }
  CountedKey& operator=(CountedKey&& o) noexcept { v = o.v; counters.moves++; return *this; }
  friend bool operator<(const CountedKey& a, const CountedKey& b) { counters.comparisons++; return a.v < b.v; }
  friend bool operator==(const CountedKey& a, const CountedKey& b) { counters.comparisons++; return a.v == b.v; }
};

template <class T> constexpr bool isCounted = is_same_v<T, CountedKey>;

// Tracks the recursion depth while counting.
struct DepthGuard {
  bool active;
  explicit DepthGuard(bool on) : active(on) {
    if (active) counters.maxDepth = max(counters.maxDepth, ++counters.depth);
  }
  ~DepthGuard() {
    if (active) counters.depth--;
  }
};

// ---------------- The algorithms ----------------

template <class T>
void MergeSort(T* first, T* last, T* buffer) {
  DepthGuard guard(isCounted<T>);
  if (last - first < 2) return;

  T* mid = first + (last - first) / 2;
  MergeSort(first, mid, buffer);
  MergeSort(mid, last, buffer);

  merge(first, mid, mid, last, buffer);
  copy_n(buffer, last - first, first);
}

template <class T>
const T& MedianOfThree(const T& a, const T& b, const T& c) {
  if (b < a) return c < b ? b : (c < a ? c : a);
  return c < a ? a : (c < b ? c : b);
}

// 3-way partition: [< pivot] [== pivot] [> pivot], recurse on both outer parts.
template <class T>
void QuickSort(T* first, T* last, bool lastPivot) {
  DepthGuard guard(isCounted<T>);
  if (last - first < 2) return;

  const T pivot = lastPivot ? *(last - 1) : MedianOfThree(*first, first[(last - first) / 2], *(last - 1));
  T* lessEnd = partition(first, last, [&pivot](const T& key) { return key < pivot; });
  T* greaterBegin = partition(lessEnd, last, [&pivot](const T& key) { return key == pivot; });

  QuickSort(first, lessEnd, lastPivot);
  QuickSort(greaterBegin, last, lastPivot);
}

// ---------------- Timer ----------------

struct Timer {
#ifdef _WIN32
  ll frequency;
  Timer() {
    LARGE_INTEGER value;
    if (!QueryPerformanceFrequency(&value)) throw runtime_error("No performance counter.");
    frequency = value.QuadPart;
  }
  ll Now() const {
    LARGE_INTEGER value;
    QueryPerformanceCounter(&value);
    return value.QuadPart;
  }
  ll Nanoseconds(ll start, ll stop) const { return (stop - start) * 1'000'000'000 / frequency; }
  ll Frequency() const { return frequency; }
#else
  using Clock = chrono::steady_clock;
  Clock::time_point Now() const { return Clock::now(); }
  ll Nanoseconds(Clock::time_point start, Clock::time_point stop) const {
    return chrono::duration_cast<chrono::nanoseconds>(stop - start).count();
  }
  double Frequency() const { return double(Clock::period::den) / Clock::period::num; }
#endif
};

// ---------------- Helpers ----------------

// Runs the process on one logical CPU only.
int PinOneCpu() {
#ifdef _WIN32
  DWORD_PTR processMask = 0, systemMask = 0;
  if (GetProcessAffinityMask(GetCurrentProcess(), &processMask, &systemMask) and processMask) {
    DWORD_PTR firstCpu = DWORD_PTR{1} << countr_zero(processMask);
    if (SetThreadAffinityMask(GetCurrentThread(), firstCpu)) return countr_zero(firstCpu);
  }
#elif defined(__linux__)
  cpu_set_t allowed;
  if (sched_getaffinity(0, sizeof(allowed), &allowed) == 0) {
    for (int cpu = 0; cpu < CPU_SETSIZE; ++cpu) {
      if (!CPU_ISSET(cpu, &allowed)) continue;
      cpu_set_t only;
      CPU_ZERO(&only);
      CPU_SET(cpu, &only);
      if (sched_setaffinity(0, sizeof(only), &only) == 0) return cpu;
      break;
    }
  }
#endif
  return -1;
}

struct Input {
  bool pivotTest;
  vector<ll> keys, expected;
};

// Arrays of up to 1000 keys are sorted 32 times per measurement (timer resolution).
size_t BatchSize(size_t n) {
  return n <= 1000 ? 32 : 1;
}

uint32_t ReadU32(istream& in) {
  uint32_t x = 0;
  if (!in.read(reinterpret_cast<char*>(&x), sizeof(x))) throw runtime_error("Could not read the input header.");
  return x;
}

// File format: count, then for each array: size, pivotTest flag, keys (int64, little endian).
vector<Input> ReadInputs(const char* path) {
  ifstream in(path, ios::binary);
  if (!in) throw runtime_error("Could not open the input file.");

  uint32_t count = ReadU32(in);
  if (!count or count > 1000) throw runtime_error("Invalid array count.");

  vector<Input> inputs;
  inputs.reserve(count);
  for (uint32_t i = 0; i < count; ++i) {
    uint32_t n = ReadU32(in), pivotTest = ReadU32(in);
    if (!n or n > 500000 or pivotTest > 1 or (pivotTest == 1 and n > 4096)) {
      throw runtime_error("Input exceeds the size limits.");
    }

    vector<ll> keys(n);
    if (!in.read(reinterpret_cast<char*>(keys.data()), n * sizeof(ll))) throw runtime_error("Input file ended early.");

    vector<ll> expected = keys;
    sort(expected.begin(), expected.end());
    inputs.push_back({pivotTest == 1, move(keys), move(expected)});
  }
  if (in.peek() != EOF) throw runtime_error("Unexpected data at the end of the input file.");

  return inputs;
}

// ---------------- Count mode ----------------

// algorithm: 0 = merge, 1 = quick (median-of-three), 2 = quick (last element).
void CountMode(const vector<Input>& inputs, const char* outputPath) {
  ofstream out(outputPath);
  if (!out) throw runtime_error("Could not open the output file.");
  out << "array_index,algorithm,comparisons,moves,max_recursion_depth" << endl;

  const string NAMES[] = {"recursive_merge", "recursive_quick_median3", "recursive_quick_last"};
  for (size_t i = 0; i < inputs.size(); ++i) {
    const Input& input = inputs[i];
    int arms[2] = {input.pivotTest ? 1 : 0, input.pivotTest ? 2 : 1};

    for (int algorithm : arms) {
      vector<CountedKey> a(input.keys.begin(), input.keys.end()), buffer(a.size());
      counters = Counters{};
      if (algorithm == 0) {
        MergeSort(a.data(), a.data() + a.size(), buffer.data());
      } else {
        QuickSort(a.data(), a.data() + a.size(), algorithm == 2);
      }
      Counters result = counters;

      for (size_t j = 0; j < a.size(); ++j) {
        if (a[j].v != input.expected[j]) throw runtime_error("Counted sort gave a wrong answer.");
      }
      out << i << ',' << NAMES[algorithm] << ',' << result.comparisons << ',' << result.moves << ','
          << result.maxDepth << endl;
    }
  }
  cout << "count arrays=" << inputs.size() << endl;
}

// ---------------- Time mode ----------------

void TimeMode(const vector<Input>& inputs, const char* outputPath, int session) {
  int pinnedCpu = PinOneCpu();
  Timer timer;

  size_t largest = 0, largestBatch = 0;
  for (const Input& input : inputs) {
    largest = max(largest, input.keys.size());
    largestBatch = max(largestBatch, input.keys.size() * BatchSize(input.keys.size()));
  }
  vector<ll> working(largestBatch), buffer(largest);

  // candidate = Quick Sort (main test) or last-element Quick Sort (pivot test).
  auto Run = [&](const Input& input, bool candidate) {
    size_t n = input.keys.size(), batch = BatchSize(n);
    for (size_t i = 0; i < batch; ++i) copy(input.keys.begin(), input.keys.end(), working.data() + i * n);

    auto start = timer.Now();
    for (size_t i = 0; i < batch; ++i) {
      ll* first = working.data() + i * n;
      if (candidate or input.pivotTest) {
        QuickSort(first, first + n, input.pivotTest and candidate);
      } else {
        MergeSort(first, first + n, buffer.data());
      }
    }
    auto stop = timer.Now();

    for (size_t i = 0; i < batch; ++i) {
      if (!equal(input.expected.begin(), input.expected.end(), working.data() + i * n)) {
        throw runtime_error("Sort gave a wrong answer.");
      }
    }
    return timer.Nanoseconds(start, stop);
  };

  ofstream out(outputPath);
  if (!out) throw runtime_error("Could not open the output file.");
  out << "session,array_index,pair,first_arm,sorts_per_batch,reference_batch_ns,candidate_batch_ns" << endl;

  const int WARMUP_ROUNDS = 1, MEASURED_ROUNDS = 4;
  vector<size_t> order(inputs.size());
  iota(order.begin(), order.end(), 0);
  mt19937 rng(91347 + session);
  vector<bool> candidateFirst(inputs.size());

  for (int round = 0; round < WARMUP_ROUNDS + MEASURED_ROUNDS; ++round) {
    shuffle(order.begin(), order.end(), rng);
    for (size_t i : order) {
      // In each block of 2 measured pairs, each algorithm goes first once.
      if (round == 0 or round % 2 == 1) {
        candidateFirst[i] = rng() % 2 != 0;
      } else {
        candidateFirst[i] = !candidateFirst[i];
      }

      bool c = candidateFirst[i];
      ll firstTime = Run(inputs[i], c);
      ll secondTime = Run(inputs[i], !c);
      if (firstTime <= 0 or secondTime <= 0) throw runtime_error("Non-positive elapsed time.");

      if (round >= WARMUP_ROUNDS) {
        out << session << ',' << i << ',' << round - WARMUP_ROUNDS + 1 << ',' << (c ? "candidate" : "reference")
            << ',' << BatchSize(inputs[i].keys.size()) << ',' << (c ? secondTime : firstTime) << ','
            << (c ? firstTime : secondTime) << endl;
      }
    }
  }
  out.close();
  if (!out) throw runtime_error("Could not finish the output file.");

  cout << "session=" << session << " arrays=" << inputs.size() << " pinned_logical_cpu=" << pinnedCpu
       << " warmup_pairs=" << WARMUP_ROUNDS << " measured_pairs=" << MEASURED_ROUNDS
       << " timer_hz=" << timer.Frequency() << endl;
}

void Solve(int argc, char** argv) {
  string mode = argc > 1 ? argv[1] : "";
  if (mode == "time" and argc == 5) {
    int session = stoi(argv[4]);
    if (session < 1) throw runtime_error("Session number must be positive.");
    TimeMode(ReadInputs(argv[2]), argv[3], session);
  } else if (mode == "count" and argc == 4) {
    CountMode(ReadInputs(argv[2]), argv[3]);
  } else {
    throw runtime_error("Usage: benchmark time arrays.bin out.csv session | benchmark count arrays.bin out.csv");
  }
}

int32_t main(int argc, char** argv) {
  ios_base::sync_with_stdio(0);
  cin.tie(0);
  cout.tie(0);

  try {
    Solve(argc, argv);
  } catch (const exception& error) {
    cerr << error.what() << endl;
    return 1;
  }

  cerr << "Basel Al-Jabari." << endl;

  return 0;
}
