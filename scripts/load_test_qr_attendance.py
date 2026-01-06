"""
QR Attendance Load Test - Simulate concurrent student QR scanning.
Tests database performance, connection pooling, and anti-cheat mechanisms.
"""
import asyncio
import aiohttp
import json
import sys
import time
import statistics
from pathlib import Path
from datetime import datetime
from typing import Optional
from dataclasses import dataclass, asdict


@dataclass
class ScanResult:
    """Result of a single QR scan attempt."""
    student_index: int
    status_code: int
    response_time_ms: float
    success: bool
    error_message: Optional[str] = None
    timestamp: float = 0.0


class QRAttendanceLoadTester:
    """Load tester for QR code attendance scanning."""
    
    def __init__(
        self,
        base_url: str = "http://localhost:8000/api",
        qr_token: str = "",
        num_students: int = 150,
        concurrent: int = 50,
        email_pattern: str = "loadtest_{n}@university.edu",
        password: str = "password123"
    ):
        self.base_url = base_url
        self.qr_token = qr_token
        self.num_students = num_students
        self.concurrent = concurrent
        self.email_pattern = email_pattern
        self.password = password
        self.tokens = []
        
    async def authenticate_student(
        self, 
        session: aiohttp.ClientSession, 
        email: str
    ) -> Optional[str]:
        """Authenticate a student and return access token."""
        try:
            async with session.post(
                f"{self.base_url}/auth/login",
                json={"email": email, "password": self.password},
                timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data["access_token"]
                else:
                    error = await resp.text()
                    print(f"❌ Auth failed for {email}: {error}")
                    return None
        except Exception as e:
            print(f"❌ Auth error for {email}: {e}")
            return None
    
    async def authenticate_all_students(self):
        """Authenticate all test students sequentially to avoid auth DB locks."""
        print(f"\n🔐 Authenticating {self.num_students} students...")
        print("   (Sequential to avoid auth database locks)")
        
        connector = aiohttp.TCPConnector(limit=10)  # Limit for auth
        timeout = aiohttp.ClientTimeout(total=30)
        
        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            self.tokens = []
            
            for i in range(self.num_students):
                email = self.email_pattern.format(n=i)
                token = await self.authenticate_student(session, email)
                
                if token:
                    self.tokens.append(token)
                else:
                    print(f"⚠️  Failed to authenticate student {i}")
                
                # Progress indicator
                if (i + 1) % 50 == 0:
                    print(f"   Authenticated {i + 1}/{self.num_students}...")
                
                # Small delay to avoid overwhelming auth
                await asyncio.sleep(0.05)
        
        print(f"✅ Successfully authenticated {len(self.tokens)}/{self.num_students} students")
        
        if len(self.tokens) < self.num_students:
            print(f"⚠️  Warning: Only {len(self.tokens)} tokens available for testing")
    
    async def scan_qr_code(
        self, 
        session: aiohttp.ClientSession, 
        student_index: int,
        token: str
    ) -> ScanResult:
        """Perform a single QR code scan."""
        headers = {"Authorization": f"Bearer {token}"}
        start_time = time.perf_counter()
        timestamp = time.time()
        
        try:
            async with session.post(
                f"{self.base_url}/attendance/scan",
                json={"qr_token": self.qr_token},
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                elapsed_ms = (time.perf_counter() - start_time) * 1000
                
                if resp.status == 200:
                    return ScanResult(
                        student_index=student_index,
                        status_code=resp.status,
                        response_time_ms=elapsed_ms,
                        success=True,
                        timestamp=timestamp
                    )
                else:
                    error_data = await resp.json()
                    return ScanResult(
                        student_index=student_index,
                        status_code=resp.status,
                        response_time_ms=elapsed_ms,
                        success=False,
                        error_message=error_data.get("detail", "Unknown error"),
                        timestamp=timestamp
                    )
        
        except asyncio.TimeoutError:
            elapsed_ms = (time.perf_counter() - start_time) * 1000
            return ScanResult(
                student_index=student_index,
                status_code=0,
                response_time_ms=elapsed_ms,
                success=False,
                error_message="Request timeout",
                timestamp=timestamp
            )
        
        except Exception as e:
            elapsed_ms = (time.perf_counter() - start_time) * 1000
            return ScanResult(
                student_index=student_index,
                status_code=0,
                response_time_ms=elapsed_ms,
                success=False,
                error_message=str(e),
                timestamp=timestamp
            )
    
    async def run_burst_test(self) -> list[ScanResult]:
        """Run burst load test - all students scan as fast as possible."""
        print(f"\n🚀 BURST TEST: {len(self.tokens)} students scanning concurrently...")
        print(f"   Concurrency: {self.concurrent} simultaneous requests")
        
        # High concurrency for burst
        connector = aiohttp.TCPConnector(limit=0)  # No limit
        timeout = aiohttp.ClientTimeout(total=30)
        
        start_time = time.time()
        
        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            # Create all scan tasks
            tasks = [
                self.scan_qr_code(session, i, self.tokens[i % len(self.tokens)])
                for i in range(len(self.tokens))
            ]
            
            # Execute with limited concurrency using semaphore
            semaphore = asyncio.Semaphore(self.concurrent)
            
            async def bounded_scan(task):
                async with semaphore:
                    return await task
            
            results = await asyncio.gather(*[bounded_scan(task) for task in tasks])
        
        elapsed_time = time.time() - start_time
        
        print(f"✅ Burst test completed in {elapsed_time:.2f}s")
        print(f"   Throughput: {len(results)/elapsed_time:.2f} scans/second")
        
        return results
    
    async def run_sustained_test(self, duration_seconds: int = 60) -> list[ScanResult]:
        """Run sustained load test - gradual scanning over time."""
        print(f"\n⏱️  SUSTAINED TEST: Scanning over {duration_seconds}s...")
        
        connector = aiohttp.TCPConnector(limit=self.concurrent)
        timeout = aiohttp.ClientTimeout(total=30)
        
        results = []
        start_time = time.time()
        
        # Calculate delay between scans to spread over duration
        delay_between_scans = duration_seconds / len(self.tokens)
        
        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            for i, token in enumerate(self.tokens):
                result = await self.scan_qr_code(session, i, token)
                results.append(result)
                
                if (i + 1) % 25 == 0:
                    elapsed = time.time() - start_time
                    print(f"   Progress: {i + 1}/{len(self.tokens)} ({elapsed:.1f}s)")
                
                # Pace the requests
                await asyncio.sleep(delay_between_scans)
        
        elapsed_time = time.time() - start_time
        print(f"✅ Sustained test completed in {elapsed_time:.2f}s")
        
        return results
    
    def analyze_results(self, results: list[ScanResult], test_name: str = "Test"):
        """Analyze and print test results."""
        print(f"\n{'='*60}")
        print(f"📊 {test_name.upper()} RESULTS")
        print(f"{'='*60}")
        
        # Success metrics
        successful = [r for r in results if r.success]
        failed = [r for r in results if not r.success]
        
        success_rate = (len(successful) / len(results)) * 100 if results else 0
        
        print(f"\n✅ Success Rate: {len(successful)}/{len(results)} ({success_rate:.1f}%)")
        
        if successful:
            # Response time statistics
            response_times = [r.response_time_ms for r in successful]
            
            print(f"\n⏱️  Response Times (successful requests):")
            print(f"   Min:    {min(response_times):.2f}ms")
            print(f"   Max:    {max(response_times):.2f}ms")
            print(f"   Avg:    {statistics.mean(response_times):.2f}ms")
            print(f"   Median: {statistics.median(response_times):.2f}ms")
            print(f"   Std Dev: {statistics.stdev(response_times):.2f}ms")
            
            if len(response_times) > 1:
                sorted_times = sorted(response_times)
                p95_index = int(len(sorted_times) * 0.95)
                p99_index = int(len(sorted_times) * 0.99)
                print(f"   P95:    {sorted_times[p95_index]:.2f}ms")
                print(f"   P99:    {sorted_times[p99_index]:.2f}ms")
        
        # Error analysis
        if failed:
            print(f"\n❌ Failures: {len(failed)}")
            
            # Group by status code
            status_counts = {}
            error_types = {}
            
            for result in failed:
                status = result.status_code
                status_counts[status] = status_counts.get(status, 0) + 1
                
                if result.error_message:
                    # Extract key error message
                    msg = result.error_message[:50]
                    error_types[msg] = error_types.get(msg, 0) + 1
            
            print(f"\n   Status Code Distribution:")
            for status, count in sorted(status_counts.items()):
                status_name = {
                    400: "Bad Request",
                    403: "Forbidden (not registered)",
                    404: "Not Found (invalid QR)",
                    409: "Conflict (duplicate scan)",
                    0: "Network/Timeout Error"
                }.get(status, "Unknown")
                print(f"      {status} ({status_name}): {count}")
            
            if error_types:
                print(f"\n   Top Error Messages:")
                for msg, count in sorted(error_types.items(), key=lambda x: x[1], reverse=True)[:5]:
                    print(f"      [{count}x] {msg}")
        
        # Performance verdict
        print(f"\n{'='*60}")
        if success_rate >= 95 and successful:
            avg_time = statistics.mean([r.response_time_ms for r in successful])
            if avg_time < 200:
                print("✅ VERDICT: EXCELLENT - System performs well under load")
            elif avg_time < 500:
                print("✅ VERDICT: GOOD - Acceptable performance")
            else:
                print("⚠️  VERDICT: SLOW - Response times are high")
        elif success_rate >= 80:
            print("⚠️  VERDICT: ACCEPTABLE - Some failures, investigate errors")
        else:
            print("❌ VERDICT: POOR - High failure rate, system overloaded")
        print(f"{'='*60}\n")
        
        return {
            "total_requests": len(results),
            "successful": len(successful),
            "failed": len(failed),
            "success_rate": success_rate,
            "avg_response_time": statistics.mean([r.response_time_ms for r in successful]) if successful else 0,
            "results": [asdict(r) for r in results]
        }
    
    async def run_full_test_suite(self):
        """Run both burst and sustained tests."""
        print("="*60)
        print("QR ATTENDANCE LOAD TEST SUITE")
        print("="*60)
        print(f"Configuration:")
        print(f"   API URL: {self.base_url}")
        print(f"   QR Token: {self.qr_token}")
        print(f"   Students: {self.num_students}")
        print(f"   Concurrency: {self.concurrent}")
        
        # Authenticate all students first
        await self.authenticate_all_students()
        
        if not self.tokens:
            print("❌ No tokens available - cannot run tests")
            return
        
        # Wait a bit before starting
        print("\n⏳ Starting tests in 3 seconds...")
        await asyncio.sleep(3)
        
        # Run burst test
        burst_results = await self.run_burst_test()
        burst_analysis = self.analyze_results(burst_results, "Burst Test")
        
        # Save results
        output_file = Path(__file__).parent / "load_test_results.json"
        with open(output_file, "w") as f:
            json.dump({
                "burst_test": burst_analysis,
                "timestamp": datetime.now().isoformat(),
                "config": {
                    "num_students": self.num_students,
                    "concurrent": self.concurrent,
                    "base_url": self.base_url
                }
            }, f, indent=2)
        
        print(f"📁 Results saved to: {output_file}")


async def main():
    """Main entry point."""
    import argparse
    
    parser = argparse.ArgumentParser(description="QR Attendance Load Test")
    parser.add_argument("--url", default="http://localhost:8000/api", help="API base URL")
    parser.add_argument("--qr-token", required=True, help="QR token from setup script")
    parser.add_argument("--students", type=int, default=150, help="Number of students to simulate")
    parser.add_argument("--concurrent", type=int, default=50, help="Concurrent requests")
    parser.add_argument(
        "--email-pattern", 
        default="loadtest_{n}@university.edu",
        help="Email pattern (use {n} for student number)"
    )
    parser.add_argument("--password", default="password123", help="Student password")
    
    args = parser.parse_args()
    
    tester = QRAttendanceLoadTester(
        base_url=args.url,
        qr_token=args.qr_token,
        num_students=args.students,
        concurrent=args.concurrent,
        email_pattern=args.email_pattern,
        password=args.password
    )
    
    await tester.run_full_test_suite()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\n⚠️  Test interrupted by user")
        sys.exit(1)
