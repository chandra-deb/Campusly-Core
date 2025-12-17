#!/usr/bin/env python3
"""
Load Testing Script for CAMS Index Route (/)

Simple test to benchmark the root endpoint performance.
Usage: python scripts/load_test_index.py [options]
"""

import asyncio
import time
import statistics
from dataclasses import dataclass, field
from typing import Optional
import aiohttp


@dataclass
class LoadTestResults:
    """Aggregated results from load test."""
    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    response_times: list[float] = field(default_factory=list)
    status_codes: dict[int, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    start_time: float = 0
    end_time: float = 0

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time

    @property
    def requests_per_second(self) -> float:
        return self.total_requests / self.duration if self.duration > 0 else 0

    @property
    def success_rate(self) -> float:
        return (self.successful_requests / self.total_requests) * 100 if self.total_requests > 0 else 0

    @property
    def avg_response_time(self) -> float:
        return statistics.mean(self.response_times) if self.response_times else 0

    @property
    def min_response_time(self) -> float:
        return min(self.response_times) if self.response_times else 0

    @property
    def max_response_time(self) -> float:
        return max(self.response_times) if self.response_times else 0

    @property
    def median_response_time(self) -> float:
        return statistics.median(self.response_times) if self.response_times else 0

    @property
    def p95_response_time(self) -> float:
        if len(self.response_times) < 2:
            return self.avg_response_time
        sorted_times = sorted(self.response_times)
        return sorted_times[int(len(sorted_times) * 0.95)]

    @property
    def p99_response_time(self) -> float:
        if len(self.response_times) < 2:
            return self.avg_response_time
        sorted_times = sorted(self.response_times)
        return sorted_times[int(len(sorted_times) * 0.99)]

    @property
    def std_dev(self) -> float:
        return statistics.stdev(self.response_times) if len(self.response_times) >= 2 else 0


async def make_request(session: aiohttp.ClientSession, url: str) -> tuple[bool, int, float, Optional[str]]:
    """Make a single GET request."""
    start = time.perf_counter()
    try:
        async with session.get(url, ssl=False) as response:
            await response.read()
            elapsed = (time.perf_counter() - start) * 1000
            return True, response.status, elapsed, None
    except asyncio.TimeoutError:
        elapsed = (time.perf_counter() - start) * 1000
        return False, 0, elapsed, "Timeout"
    except Exception as e:
        elapsed = (time.perf_counter() - start) * 1000
        return False, 0, elapsed, str(e)


async def run_load_test(
    url: str,
    total_requests: int,
    concurrent: int,
    timeout: int = 30,
) -> LoadTestResults:
    """Run the load test."""
    results = LoadTestResults()
    results.start_time = time.perf_counter()

    print(f"\n🚀 Load Testing: {url}")
    print(f"   Requests: {total_requests} | Concurrent: {concurrent}")
    print("-" * 50)

    connector = aiohttp.TCPConnector(limit=0)
    timeout_config = aiohttp.ClientTimeout(total=timeout)

    async with aiohttp.ClientSession(connector=connector, timeout=timeout_config) as session:
        requests_made = 0

        while requests_made < total_requests:
            batch_size = min(concurrent, total_requests - requests_made)
            tasks = [make_request(session, url) for _ in range(batch_size)]
            
            batch_results = await asyncio.gather(*tasks)
            
            for success, status, response_time, error in batch_results:
                results.total_requests += 1
                results.response_times.append(response_time)
                
                if success and status < 400:
                    results.successful_requests += 1
                else:
                    results.failed_requests += 1
                    if error:
                        results.errors.append(error)
                
                results.status_codes[status] = results.status_codes.get(status, 0) + 1

            requests_made += batch_size
            progress = (requests_made / total_requests) * 100
            print(f"\r   Progress: {progress:.0f}% ({requests_made}/{total_requests})", end="", flush=True)

    results.end_time = time.perf_counter()
    print()
    return results


def print_results(r: LoadTestResults) -> None:
    """Print formatted results."""
    print("\n" + "=" * 50)
    print("📊 LOAD TEST RESULTS - INDEX ROUTE")
    print("=" * 50)
    
    print(f"\n⏱️  DURATION: {r.duration:.2f}s")
    print(f"📈 THROUGHPUT: {r.requests_per_second:.2f} req/s")
    
    print(f"\n✅ SUCCESS: {r.successful_requests}/{r.total_requests} ({r.success_rate:.1f}%)")
    print(f"❌ FAILED: {r.failed_requests}")
    
    print(f"\n⏱️  RESPONSE TIMES (ms):")
    print(f"   Min:     {r.min_response_time:.2f}")
    print(f"   Max:     {r.max_response_time:.2f}")
    print(f"   Avg:     {r.avg_response_time:.2f}")
    print(f"   Median:  {r.median_response_time:.2f}")
    print(f"   p95:     {r.p95_response_time:.2f}")
    print(f"   p99:     {r.p99_response_time:.2f}")
    print(f"   StdDev:  {r.std_dev:.2f}")
    
    print(f"\n📋 STATUS CODES:")
    for code, count in sorted(r.status_codes.items()):
        pct = (count / r.total_requests) * 100
        print(f"   {code}: {count} ({pct:.1f}%)")
    
    if r.errors:
        print(f"\n❌ ERRORS (first 5):")
        for err in list(set(r.errors))[:5]:
            print(f"   - {err}")
    
    # Quick assessment
    print("\n" + "=" * 50)
    print("💡 ASSESSMENT")
    print("=" * 50)
    
    if r.requests_per_second >= 1000:
        print("   ✅ Throughput: EXCELLENT (1000+ req/s)")
    elif r.requests_per_second >= 500:
        print("   ✅ Throughput: GOOD (500+ req/s)")
    elif r.requests_per_second >= 100:
        print("   ⚠️  Throughput: MODERATE (100-500 req/s)")
    else:
        print("   ❌ Throughput: LOW (<100 req/s)")
    
    if r.success_rate >= 99:
        print("   ✅ Reliability: EXCELLENT (99%+)")
    elif r.success_rate >= 95:
        print("   ✅ Reliability: GOOD (95%+)")
    else:
        print("   ❌ Reliability: POOR (<95%)")
    
    if r.p95_response_time <= 50:
        print("   ✅ Latency: EXCELLENT (p95 < 50ms)")
    elif r.p95_response_time <= 200:
        print("   ✅ Latency: GOOD (p95 < 200ms)")
    elif r.p95_response_time <= 500:
        print("   ⚠️  Latency: MODERATE (p95 < 500ms)")
    else:
        print("   ❌ Latency: HIGH (p95 > 500ms)")
    
    print("=" * 50)


async def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Load test the index route (/)")
    parser.add_argument("-u", "--url", default="http://127.0.0.1:8000/", help="URL to test")
    parser.add_argument("-n", "--num-requests", type=int, default=1000, help="Total requests")
    parser.add_argument("-c", "--concurrent", type=int, default=50, help="Concurrent users")
    parser.add_argument("--timeout", type=int, default=30, help="Request timeout (seconds)")
    
    args = parser.parse_args()
    
    try:
        results = await run_load_test(
            url=args.url,
            total_requests=args.num_requests,
            concurrent=args.concurrent,
            timeout=args.timeout,
        )
        print_results(results)
    except KeyboardInterrupt:
        print("\n\n⚠️  Test interrupted")


if __name__ == "__main__":
    asyncio.run(main())
