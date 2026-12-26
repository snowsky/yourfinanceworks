"""
Performance and load tests for tenant database encryption.

Tests throughput, memory use, key caching and high-volume operations of the
encryption service.
"""

import base64
import pytest
import time
import asyncio
import threading
import json
import statistics
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Any
from unittest.mock import Mock, patch
import psutil
import gc

from core.services.encryption_service import EncryptionService
from core.services.key_management_service import KeyManagementService
from core.models.database import set_tenant_context, clear_tenant_context
from encryption_config import EncryptionConfig

def _material(text: str) -> str:
    """Key material as the key service returns it: base64 text."""
    return base64.b64encode(text.encode()).decode("ascii")


class TestEncryptionPerformance:
    """Performance tests for encryption operations."""

    @pytest.fixture
    def encryption_service(self):
        """Create encryption service with real cryptographic operations."""
        with patch('core.services.encryption_service.KeyManagementService') as mock_kms:
            mock_kms_instance = Mock()
            mock_kms_instance.retrieve_tenant_key.return_value = _material("performance-test-key-material")
            mock_kms.return_value = mock_kms_instance
            
            return EncryptionService()

    @pytest.fixture
    def tenant_context(self):
        """Set up tenant context for performance testing."""
        tenant_id = 1
        set_tenant_context(tenant_id)
        yield tenant_id
        clear_tenant_context()

    def test_encryption_throughput(self, encryption_service, tenant_context):
        """Test encryption throughput with various data sizes."""
        data_sizes = [
            ("small", "A" * 100),      # 100 bytes
            ("medium", "B" * 1000),    # 1KB
            ("large", "C" * 10000),    # 10KB
            ("xlarge", "D" * 100000),  # 100KB
        ]
        
        results = {}
        
        for size_name, data in data_sizes:
            # Measure encryption performance
            start_time = time.time()
            iterations = 100 if len(data) <= 10000 else 10  # Fewer iterations for large data
            
            for _ in range(iterations):
                encrypted = encryption_service.encrypt_data(data, tenant_context)
                decrypted = encryption_service.decrypt_data(encrypted, tenant_context)
                assert decrypted == data
            
            end_time = time.time()
            duration = end_time - start_time
            
            results[size_name] = {
                'data_size_bytes': len(data),
                'iterations': iterations,
                'total_time_seconds': duration,
                'ops_per_second': (iterations * 2) / duration,  # 2 ops per iteration (encrypt + decrypt)
                'bytes_per_second': (len(data) * iterations * 2) / duration
            }
        
        # Log performance results
        for size_name, metrics in results.items():
            print(f"\n{size_name.upper()} DATA PERFORMANCE:")
            print(f"  Data size: {metrics['data_size_bytes']:,} bytes")
            print(f"  Operations per second: {metrics['ops_per_second']:.2f}")
            print(f"  Throughput: {metrics['bytes_per_second']:,.0f} bytes/sec")
        
        # Basic performance assertions
        assert results['small']['ops_per_second'] > 100  # Should handle small data quickly
        assert results['medium']['ops_per_second'] > 50   # Medium data should be reasonable
        assert results['large']['bytes_per_second'] > 100000  # Should maintain good throughput

    def test_json_encryption_performance(self, encryption_service, tenant_context):
        """Test JSON encryption performance with complex structures."""
        # Create complex JSON structures of different sizes
        json_data_sets = [
            ("simple", {"id": 1, "name": "test", "active": True}),
            ("nested", {
                "user": {"id": 1, "profile": {"name": "test", "settings": {"theme": "dark"}}},
                "permissions": ["read", "write"],
                "metadata": {"created": "2023-01-01", "tags": ["important"]}
            }),
            ("large_array", {
                "items": [{"id": i, "name": f"item_{i}", "value": i * 10} for i in range(100)]
            }),
            ("deep_nested", {
                f"level_{i}": {f"sublevel_{j}": f"value_{i}_{j}" for j in range(10)}
                for i in range(10)
            })
        ]
        
        results = {}
        
        for data_name, json_data in json_data_sets:
            start_time = time.time()
            iterations = 50
            
            for _ in range(iterations):
                encrypted = encryption_service.encrypt_json(json_data, tenant_context)
                decrypted = encryption_service.decrypt_json(encrypted, tenant_context)
                assert decrypted == json_data
            
            end_time = time.time()
            duration = end_time - start_time
            
            json_size = len(json.dumps(json_data))
            results[data_name] = {
                'json_size_bytes': json_size,
                'iterations': iterations,
                'total_time_seconds': duration,
                'ops_per_second': (iterations * 2) / duration,
                'json_bytes_per_second': (json_size * iterations * 2) / duration
            }
        
        # Log JSON performance results
        for data_name, metrics in results.items():
            print(f"\n{data_name.upper()} JSON PERFORMANCE:")
            print(f"  JSON size: {metrics['json_size_bytes']:,} bytes")
            print(f"  Operations per second: {metrics['ops_per_second']:.2f}")
            print(f"  JSON throughput: {metrics['json_bytes_per_second']:,.0f} bytes/sec")
        
        # Performance assertions
        assert results['simple']['ops_per_second'] > 50
        assert results['nested']['ops_per_second'] > 20

    def test_concurrent_encryption_performance(self, encryption_service, tenant_context):
        """Test encryption performance under concurrent load."""
        def encrypt_decrypt_worker(worker_id: int, iterations: int) -> Dict[str, Any]:
            """Worker function for concurrent encryption testing."""
            start_time = time.time()
            data = f"Worker {worker_id} test data " * 10  # ~200 bytes per operation
            
            for i in range(iterations):
                encrypted = encryption_service.encrypt_data(f"{data} iteration {i}", tenant_context)
                decrypted = encryption_service.decrypt_data(encrypted, tenant_context)
                assert f"{data} iteration {i}" in decrypted
            
            end_time = time.time()
            return {
                'worker_id': worker_id,
                'iterations': iterations,
                'duration': end_time - start_time,
                'ops_per_second': (iterations * 2) / (end_time - start_time)
            }
        
        # Test with different numbers of concurrent workers
        worker_counts = [1, 2, 4, 8]
        iterations_per_worker = 50
        
        for num_workers in worker_counts:
            print(f"\nTesting with {num_workers} concurrent workers...")
            
            start_time = time.time()
            
            with ThreadPoolExecutor(max_workers=num_workers) as executor:
                futures = [
                    executor.submit(encrypt_decrypt_worker, worker_id, iterations_per_worker)
                    for worker_id in range(num_workers)
                ]
                
                results = [future.result() for future in as_completed(futures)]
            
            end_time = time.time()
            total_duration = end_time - start_time
            
            # Calculate aggregate metrics
            total_operations = sum(r['iterations'] * 2 for r in results)  # 2 ops per iteration
            aggregate_ops_per_second = total_operations / total_duration
            avg_worker_ops_per_second = statistics.mean(r['ops_per_second'] for r in results)
            
            print(f"  Total operations: {total_operations}")
            print(f"  Total time: {total_duration:.2f} seconds")
            print(f"  Aggregate ops/sec: {aggregate_ops_per_second:.2f}")
            print(f"  Average worker ops/sec: {avg_worker_ops_per_second:.2f}")
            
            # Performance should scale reasonably with workers
            if num_workers == 1:
                baseline_ops_per_second = aggregate_ops_per_second
            else:
                # Should achieve at least 50% of linear scaling
                expected_min = baseline_ops_per_second * num_workers * 0.5
                assert aggregate_ops_per_second >= expected_min, \
                    f"Concurrent performance degraded too much: {aggregate_ops_per_second} < {expected_min}"

    def test_key_cache_performance_impact(self, encryption_service, tenant_context):
        """Test performance impact of key caching."""
        data = "Test data for cache performance analysis"
        
        # Test with cold cache (first access)
        encryption_service.clear_cache()
        
        cold_cache_times = []
        for _ in range(10):
            start_time = time.time()
            encrypted = encryption_service.encrypt_data(data, tenant_context)
            decrypted = encryption_service.decrypt_data(encrypted, tenant_context)
            end_time = time.time()
            cold_cache_times.append(end_time - start_time)
            encryption_service.clear_cache()  # Clear cache each time
        
        # Test with warm cache (subsequent accesses)
        encryption_service.clear_cache()
        encryption_service.get_tenant_key(tenant_context)  # Prime the cache
        
        warm_cache_times = []
        for _ in range(10):
            start_time = time.time()
            encrypted = encryption_service.encrypt_data(data, tenant_context)
            decrypted = encryption_service.decrypt_data(encrypted, tenant_context)
            end_time = time.time()
            warm_cache_times.append(end_time - start_time)
        
        # Calculate statistics
        cold_avg = statistics.mean(cold_cache_times)
        warm_avg = statistics.mean(warm_cache_times)
        cache_speedup = cold_avg / warm_avg
        
        print(f"\nKEY CACHE PERFORMANCE IMPACT:")
        print(f"  Cold cache average: {cold_avg:.6f} seconds")
        print(f"  Warm cache average: {warm_avg:.6f} seconds")
        print(f"  Cache speedup: {cache_speedup:.2f}x")
        
        # Cache should provide meaningful speedup
        assert cache_speedup > 1.2, f"Cache speedup too low: {cache_speedup:.2f}x"

    @pytest.mark.slow
    def test_memory_usage_under_load(self, encryption_service, tenant_context):
        """Test memory usage patterns under encryption load."""
        import psutil
        import os
        
        process = psutil.Process(os.getpid())
        
        # Baseline memory usage
        gc.collect()  # Force garbage collection
        baseline_memory = process.memory_info().rss
        
        # Generate load with various data sizes
        large_data_sets = [
            "Small data " * 100,      # ~1KB
            "Medium data " * 1000,    # ~10KB  
            "Large data " * 10000,    # ~100KB
        ]
        
        memory_measurements = []
        
        for i, data in enumerate(large_data_sets * 10):  # 30 total operations
            # Perform encryption/decryption
            encrypted = encryption_service.encrypt_data(data, tenant_context)
            decrypted = encryption_service.decrypt_data(encrypted, tenant_context)
            
            # Measure memory every few operations
            if i % 5 == 0:
                current_memory = process.memory_info().rss
                memory_measurements.append(current_memory - baseline_memory)
        
        # Force garbage collection and final measurement
        gc.collect()
        final_memory = process.memory_info().rss
        
        # Calculate memory statistics
        max_memory_increase = max(memory_measurements)
        final_memory_increase = final_memory - baseline_memory
        
        print(f"\nMEMORY USAGE ANALYSIS:")
        print(f"  Baseline memory: {baseline_memory / 1024 / 1024:.2f} MB")
        print(f"  Max memory increase: {max_memory_increase / 1024 / 1024:.2f} MB")
        print(f"  Final memory increase: {final_memory_increase / 1024 / 1024:.2f} MB")
        
        # Memory usage should be reasonable (less than 50MB increase)
        assert max_memory_increase < 50 * 1024 * 1024, \
            f"Memory usage too high: {max_memory_increase / 1024 / 1024:.2f} MB"
        
        # Memory should not continuously grow (memory leak check)
        allowance = 5 * 1024 * 1024
        assert final_memory_increase < max_memory_increase * 1.5 + allowance, \
            "Potential memory leak detected"


class TestResourceConsumption:
    """Test resource consumption patterns."""

    def test_encryption_scalability_limits(self):
        """Test encryption system behavior at scale limits."""
        with patch('core.services.encryption_service.KeyManagementService') as mock_kms:
            mock_kms_instance = Mock()
            mock_kms_instance.retrieve_tenant_key.return_value = _material("test-key-material")
            mock_kms.return_value = mock_kms_instance
            
            service = EncryptionService()
            set_tenant_context(1)
            
            # Test with increasingly large data sizes
            data_sizes = [1024, 10240, 102400, 1024000]  # 1KB to 1MB
            
            performance_metrics = {}
            
            for size in data_sizes:
                data = "X" * size
                
                # Measure encryption time
                start_time = time.time()
                encrypted = service.encrypt_data(data, 1)
                encryption_time = time.time() - start_time
                
                # Measure decryption time
                start_time = time.time()
                decrypted = service.decrypt_data(encrypted, 1)
                decryption_time = time.time() - start_time
                
                assert decrypted == data
                
                performance_metrics[size] = {
                    'encryption_time': encryption_time,
                    'decryption_time': decryption_time,
                    'total_time': encryption_time + decryption_time,
                    'throughput_mbps': (size * 2) / (encryption_time + decryption_time) / 1024 / 1024
                }
            
            # Analyze scalability
            print(f"\nSCALABILITY ANALYSIS:")
            for size, metrics in performance_metrics.items():
                print(f"  {size:,} bytes:")
                print(f"    Encryption: {metrics['encryption_time']:.4f}s")
                print(f"    Decryption: {metrics['decryption_time']:.4f}s")
                print(f"    Throughput: {metrics['throughput_mbps']:.2f} MB/s")
            
            # Verify reasonable performance scaling
            small_throughput = performance_metrics[1024]['throughput_mbps']
            large_throughput = performance_metrics[1024000]['throughput_mbps']
            
            # Large data should maintain at least 50% of small data throughput
            assert large_throughput >= small_throughput * 0.5, \
                f"Throughput degradation too severe: {large_throughput:.2f} vs {small_throughput:.2f} MB/s"
            
            clear_tenant_context()

    def test_cache_efficiency_under_load(self):
        """Test cache efficiency under various load patterns."""
        with patch('core.services.encryption_service.KeyManagementService') as mock_kms:
            mock_kms_instance = Mock()
            mock_kms_instance.retrieve_tenant_key.return_value = _material("test-key-material")
            mock_kms.return_value = mock_kms_instance
            
            service = EncryptionService()
            
            # Test cache efficiency with multiple tenants
            tenant_ids = [1, 2, 3, 4, 5]
            operations_per_tenant = 20
            
            # Clear cache and measure cache misses
            service.clear_cache()
            initial_call_count = mock_kms_instance.retrieve_tenant_key.call_count
            
            # Perform operations for each tenant
            for tenant_id in tenant_ids:
                set_tenant_context(tenant_id)
                
                for i in range(operations_per_tenant):
                    data = f"Cache test data for tenant {tenant_id} operation {i}"
                    encrypted = service.encrypt_data(data, tenant_id)
                    decrypted = service.decrypt_data(encrypted, tenant_id)
                    assert decrypted == data
                
                clear_tenant_context()
            
            # Calculate cache efficiency
            total_operations = len(tenant_ids) * operations_per_tenant * 2  # encrypt + decrypt
            key_retrievals = mock_kms_instance.retrieve_tenant_key.call_count - initial_call_count
            cache_hit_rate = (total_operations - key_retrievals) / total_operations * 100
            
            print(f"\nCACHE EFFICIENCY ANALYSIS:")
            print(f"  Total operations: {total_operations}")
            print(f"  Key retrievals: {key_retrievals}")
            print(f"  Cache hit rate: {cache_hit_rate:.1f}%")
            
            # Cache should be highly effective
            assert cache_hit_rate > 90, f"Cache hit rate too low: {cache_hit_rate:.1f}%"
            
            # Verify cache stats
            stats = service.get_cache_stats()
            assert stats['cached_keys'] == len(tenant_ids)
            assert stats['cache_size_bytes'] > 0
