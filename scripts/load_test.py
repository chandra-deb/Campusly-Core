#!/usr/bin/env python3
"""
Load Testing Script for CAMS Registration Endpoint

Tests concurrent user capacity and provides performance analysis.
Usage: python scripts/load_test.py --help
"""

import asyncio
import time
import statistics
import argparse
from dataclasses import dataclass, field
from typing import Optional
import aiohttp


@dataclass
class RequestResult:
    """Result of a single request."""
    success: bool
    status_code: int
    response_time: float  # in milliseconds
    error: Optional[str] = None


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
        if self.duration == 0:
            return 0
        return self.total_requests / self.duration

    @property
    def success_rate(self) -> float:
        if self.total_requests == 0:
            return 0
        return (self.successful_requests / self.total_requests) * 100

    @property
    def avg_response_time(self) -> float:
        if not self.response_times:
            return 0
        return statistics.mean(self.response_times)

    @property
    def min_response_time(self) -> float:
        if not self.response_times:
            return 0
        return min(self.response_times)

    @property
    def max_response_time(self) -> float:
        if not self.response_times:
            return 0
        return max(self.response_times)

    @property
    def median_response_time(self) -> float:
        if not self.response_times:
            return 0
        return statistics.median(self.response_times)

    @property
    def p95_response_time(self) -> float:
        if len(self.response_times) < 2:
            return self.avg_response_time
        sorted_times = sorted(self.response_times)
        idx = int(len(sorted_times) * 0.95)
        return sorted_times[idx]

    @property
    def p99_response_time(self) -> float:
        if len(self.response_times) < 2:
            return self.avg_response_time
        sorted_times = sorted(self.response_times)
        idx = int(len(sorted_times) * 0.99)
        return sorted_times[idx]

    @property
    def std_dev_response_time(self) -> float:
        if len(self.response_times) < 2:
            return 0
        return statistics.stdev(self.response_times)


class LoadTester:
    """Load tester for API endpoints."""

    def __init__(
        self,
        base_url: str,
        endpoint: str,
        method: str = "POST",
        headers: Optional[dict] = None,
        timeout: int = 30,
    ):
        self.base_url = base_url.rstrip("/")
        self.endpoint = endpoint
        self.method = method.upper()
        self.headers = headers or {}
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.results = LoadTestResults()

    async def make_request(
        self,
        session: aiohttp.ClientSession,
        request_id: int,
        token: Optional[str] = None,
    ) -> RequestResult:
        """Make a single request and return the result."""
        url = f"{self.base_url}{self.endpoint}"
        headers = self.headers.copy()
        
        if token:
            headers["Authorization"] = f"Bearer {token}"

        start = time.perf_counter()
        try:
            async with session.request(
                self.method,
                url,
                headers=headers,
                ssl=False,
            ) as response:
                await response.read()
                elapsed = (time.perf_counter() - start) * 1000  # Convert to ms
                
                return RequestResult(
                    success=response.status < 400,
                    status_code=response.status,
                    response_time=elapsed,
                )
        except asyncio.TimeoutError:
            elapsed = (time.perf_counter() - start) * 1000
            return RequestResult(
                success=False,
                status_code=0,
                response_time=elapsed,
                error="Timeout",
            )
        except aiohttp.ClientError as e:
            elapsed = (time.perf_counter() - start) * 1000
            return RequestResult(
                success=False,
                status_code=0,
                response_time=elapsed,
                error=str(e),
            )
        except Exception as e:
            elapsed = (time.perf_counter() - start) * 1000
            return RequestResult(
                success=False,
                status_code=0,
                response_time=elapsed,
                error=f"Unexpected error: {e}",
            )

    async def run_concurrent_batch(
        self,
        num_requests: int,
        tokens: Optional[list[str]] = None,
    ) -> list[RequestResult]:
        """Run a batch of concurrent requests."""
        connector = aiohttp.TCPConnector(limit=0, force_close=False)
        
        async with aiohttp.ClientSession(
            connector=connector,
            timeout=self.timeout,
        ) as session:
            tasks = []
            for i in range(num_requests):
                token = tokens[i % len(tokens)] if tokens else None
                tasks.append(self.make_request(session, i, token))
            
            return await asyncio.gather(*tasks)

    async def run_load_test(
        self,
        total_requests: int,
        concurrent_users: int,
        tokens: Optional[list[str]] = None,
        ramp_up_time: float = 0,
    ) -> LoadTestResults:
        """
        Run the load test.
        
        Args:
            total_requests: Total number of requests to make
            concurrent_users: Number of concurrent users (batch size)
            tokens: List of auth tokens for different users
            ramp_up_time: Time in seconds to gradually ramp up users
        """
        self.results = LoadTestResults()
        self.results.start_time = time.perf_counter()

        print(f"\n🚀 Starting load test...")
        print(f"   Target: {self.base_url}{self.endpoint}")
        print(f"   Total requests: {total_requests}")
        print(f"   Concurrent users: {concurrent_users}")
        print(f"   Method: {self.method}")
        print("-" * 60)

        requests_made = 0
        batch_num = 0

        while requests_made < total_requests:
            batch_num += 1
            batch_size = min(concurrent_users, total_requests - requests_made)
            
            # Show progress
            progress = (requests_made / total_requests) * 100
            print(f"\r   Progress: {progress:.1f}% ({requests_made}/{total_requests})", end="", flush=True)

            results = await self.run_concurrent_batch(batch_size, tokens)
            
            for result in results:
                self.results.total_requests += 1
                self.results.response_times.append(result.response_time)
                
                if result.success:
                    self.results.successful_requests += 1
                else:
                    self.results.failed_requests += 1
                    if result.error:
                        self.results.errors.append(result.error)
                
                status = result.status_code
                self.results.status_codes[status] = self.results.status_codes.get(status, 0) + 1

            requests_made += batch_size

            # Small delay between batches to avoid overwhelming
            if ramp_up_time > 0 and batch_num == 1:
                await asyncio.sleep(ramp_up_time / 10)

        self.results.end_time = time.perf_counter()
        print(f"\r   Progress: 100.0% ({total_requests}/{total_requests})")
        
        return self.results

    def print_results(self) -> None:
        """Print formatted test results."""
        r = self.results
        
        print("\n" + "=" * 60)
        print("📊 LOAD TEST RESULTS")
        print("=" * 60)
        
        print("\n📈 THROUGHPUT")
        print("-" * 40)
        print(f"   Total Duration:      {r.duration:.2f} seconds")
        print(f"   Total Requests:      {r.total_requests}")
        print(f"   Requests/Second:     {r.requests_per_second:.2f} req/s")
        
        print("\n✅ SUCCESS METRICS")
        print("-" * 40)
        print(f"   Successful:          {r.successful_requests} ({r.success_rate:.1f}%)")
        print(f"   Failed:              {r.failed_requests} ({100 - r.success_rate:.1f}%)")
        
        print("\n⏱️  RESPONSE TIMES (ms)")
        print("-" * 40)
        print(f"   Min:                 {r.min_response_time:.2f} ms")
        print(f"   Max:                 {r.max_response_time:.2f} ms")
        print(f"   Average:             {r.avg_response_time:.2f} ms")
        print(f"   Median (p50):        {r.median_response_time:.2f} ms")
        print(f"   95th Percentile:     {r.p95_response_time:.2f} ms")
        print(f"   99th Percentile:     {r.p99_response_time:.2f} ms")
        print(f"   Std Deviation:       {r.std_dev_response_time:.2f} ms")
        
        print("\n📋 STATUS CODE DISTRIBUTION")
        print("-" * 40)
        for code, count in sorted(r.status_codes.items()):
            percentage = (count / r.total_requests) * 100
            status_name = self._get_status_name(code)
            print(f"   {code} ({status_name}): {count} ({percentage:.1f}%)")
        
        if r.errors:
            print("\n❌ ERRORS (first 10)")
            print("-" * 40)
            unique_errors = list(set(r.errors))[:10]
            for error in unique_errors:
                count = r.errors.count(error)
                print(f"   [{count}x] {error}")
        
        print("\n" + "=" * 60)
        self._print_analysis()
        print("=" * 60)

    def _get_status_name(self, code: int) -> str:
        """Get human-readable status code name."""
        names = {
            0: "Connection Error",
            200: "OK",
            201: "Created",
            202: "Accepted",
            204: "No Content",
            400: "Bad Request",
            401: "Unauthorized",
            403: "Forbidden",
            404: "Not Found",
            409: "Conflict",
            422: "Validation Error",
            429: "Too Many Requests",
            500: "Server Error",
            502: "Bad Gateway",
            503: "Service Unavailable",
            504: "Gateway Timeout",
        }
        return names.get(code, "Unknown")

    def _print_analysis(self) -> None:
        """Print analysis and recommendations."""
        r = self.results
        
        print("\n💡 ANALYSIS & RECOMMENDATIONS")
        print("-" * 40)
        
        # Throughput analysis
        if r.requests_per_second >= 1000:
            print("   ✅ Excellent throughput (1000+ req/s)")
        elif r.requests_per_second >= 500:
            print("   ✅ Good throughput (500+ req/s)")
        elif r.requests_per_second >= 100:
            print("   ⚠️  Moderate throughput (100-500 req/s)")
        else:
            print("   ❌ Low throughput (<100 req/s)")
        
        # Success rate analysis
        if r.success_rate >= 99:
            print("   ✅ Excellent reliability (99%+ success)")
        elif r.success_rate >= 95:
            print("   ✅ Good reliability (95%+ success)")
        elif r.success_rate >= 90:
            print("   ⚠️  Moderate reliability (90-95% success)")
        else:
            print("   ❌ Poor reliability (<90% success)")
        
        # Response time analysis
        if r.p95_response_time <= 100:
            print("   ✅ Excellent response times (p95 < 100ms)")
        elif r.p95_response_time <= 500:
            print("   ✅ Good response times (p95 < 500ms)")
        elif r.p95_response_time <= 1000:
            print("   ⚠️  Moderate response times (p95 < 1s)")
        else:
            print("   ❌ Slow response times (p95 > 1s)")
        
        # Consistency analysis
        if r.std_dev_response_time < r.avg_response_time * 0.5:
            print("   ✅ Consistent response times (low variance)")
        else:
            print("   ⚠️  Inconsistent response times (high variance)")
        
        # Calculate estimated capacity
        if r.success_rate > 90 and r.p95_response_time < 1000:
            estimated_capacity = int(r.requests_per_second * 0.8)
            print(f"\n   📊 Estimated safe capacity: ~{estimated_capacity} req/s")


async def main():
    parser = argparse.ArgumentParser(
        description="Load test the CAMS registration endpoint",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Basic test with 100 requests, 10 concurrent users
  python scripts/load_test.py -n 100 -c 10

  # Heavy load test
  python scripts/load_test.py -n 1000 -c 100

  # Test specific endpoint
  python scripts/load_test.py -n 500 -c 50 -e /api/activities/76/register

  # With authentication token
  python scripts/load_test.py -n 100 -c 10 -t "your-jwt-token"
        """
    )
    
    parser.add_argument(
        "-u", "--url",
        default="http://127.0.0.1:8000",
        help="Base URL of the API (default: http://127.0.0.1:8000)"
    )
    parser.add_argument(
        "-e", "--endpoint",
        default="/api/activities/76/register",
        help="API endpoint to test (default: /api/activities/76/register)"
    )
    parser.add_argument(
        "-m", "--method",
        default="POST",
        choices=["GET", "POST", "PUT", "PATCH", "DELETE"],
        help="HTTP method (default: POST)"
    )
    parser.add_argument(
        "-n", "--num-requests",
        type=int,
        default=100,
        help="Total number of requests to make (default: 100)"
    )
    parser.add_argument(
        "-c", "--concurrent",
        type=int,
        default=10,
        help="Number of concurrent users/requests (default: 10)"
    )
    parser.add_argument(
        "-t", "--token",
        help="JWT authentication token"
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="Request timeout in seconds (default: 30)"
    )
    parser.add_argument(
        "--ramp-up",
        type=float,
        default=0,
        help="Ramp-up time in seconds (default: 0)"
    )

    args = parser.parse_args()

    # Create tester
    headers = {"Content-Type": "application/json"}
    tester = LoadTester(
        base_url=args.url,
        endpoint=args.endpoint,
        method=args.method,
        headers=headers,
        timeout=args.timeout,
    )

    # Prepare tokens
    tokens = [args.token] if args.token else None

    # Run test
    try:
        await tester.run_load_test(
            total_requests=args.num_requests,
            concurrent_users=args.concurrent,
            tokens=tokens,
            ramp_up_time=args.ramp_up,
        )
        tester.print_results()
    except KeyboardInterrupt:
        print("\n\n⚠️  Test interrupted by user")
        if tester.results.total_requests > 0:
            tester.results.end_time = time.perf_counter()
            tester.print_results()


if __name__ == "__main__":
    asyncio.run(main())
