"""Performance SLA Budgets, N+1 SQL Query Regression Guards, and Concurrency Safety Tests."""

from __future__ import annotations

import statistics
import time

import allure
import anyio
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from database import get_db
from main import app
from tests.factories import create_authenticated_user, create_sample_post


@allure.feature("Performance — N+1 Query Guard & Latency SLAs")
@pytest.mark.performance
class TestPerformanceAndScalability:
    @pytest.mark.anyio
    async def test_no_n_plus_1_queries_on_posts_api_and_ssr_home(
        self,
        client: AsyncClient,
        sql_query_counter: list[str],
    ):
        """Ensure eager-loading (selectinload) keeps query count O(1) as post count grows."""
        # Seed 3 authors x 4 posts = 12 posts
        authors = []
        for idx in range(3):
            user, _tok, headers = await create_authenticated_user(
                client,
                username=f"perfauthor_{idx}",
                email=f"perfauthor_{idx}@example.com",
            )
            authors.append(user)
            for p_idx in range(4):
                await create_sample_post(
                    client,
                    headers,
                    title=f"Perf Post {idx}-{p_idx}",
                    content="Constant query count check.",
                )

        # 1. GET /api/posts?limit=12 -> expect 3 SQL queries (count, posts, selectinload authors)
        sql_query_counter.clear()
        api_resp = await client.get("/api/posts?limit=12")
        assert api_resp.status_code == 200
        assert len(api_resp.json()["posts"]) == 12
        assert len(sql_query_counter) <= 4, (
            f"Possible N+1 regression on GET /api/posts: executed {len(sql_query_counter)} queries"
        )

        # 2. GET / (SSR home page) -> also O(1) queries
        sql_query_counter.clear()
        home_resp = await client.get("/")
        assert home_resp.status_code == 200
        assert len(sql_query_counter) <= 4, (
            f"Possible N+1 regression on GET /: executed {len(sql_query_counter)} queries"
        )

        # 3. GET /api/users/{id}/posts -> O(1) queries (user lookup + count + posts + author)
        sql_query_counter.clear()
        user_posts_resp = await client.get(f"/api/users/{authors[0]['id']}/posts")
        assert user_posts_resp.status_code == 200
        assert len(user_posts_resp.json()["posts"]) == 4
        assert len(sql_query_counter) <= 5, (
            f"Possible N+1 regression on user posts: executed {len(sql_query_counter)} queries"
        )

    @pytest.mark.anyio
    async def test_api_and_ssr_p95_latency_within_budget(self, client: AsyncClient):
        """Verify p95 latency stays well under production budgets across repeated calls."""
        _user, _tok, headers = await create_authenticated_user(client)
        for idx in range(5):
            await create_sample_post(client, headers, title=f"Latency Post {idx}")

        api_timings_ms: list[float] = []
        ssr_timings_ms: list[float] = []

        for _ in range(15):
            t0 = time.perf_counter()
            r = await client.get("/api/posts")
            assert r.status_code == 200
            api_timings_ms.append((time.perf_counter() - t0) * 1000)

            t1 = time.perf_counter()
            h = await client.get("/")
            assert h.status_code == 200
            ssr_timings_ms.append((time.perf_counter() - t1) * 1000)

        api_p95 = sorted(api_timings_ms)[int(len(api_timings_ms) * 0.95) - 1]
        ssr_p95 = sorted(ssr_timings_ms)[int(len(ssr_timings_ms) * 0.95) - 1]
        api_median = statistics.median(api_timings_ms)

        # Generous CI-safe ceiling (catches severe regressions without flaking on loaded runners)
        assert api_p95 < 500.0, f"GET /api/posts p95 too slow: {api_p95:.1f}ms (med {api_median:.1f}ms)"
        assert ssr_p95 < 600.0, f"GET / SSR p95 too slow: {ssr_p95:.1f}ms"

    @pytest.mark.anyio
    async def test_concurrent_paginated_reads_return_consistent_results(
        self,
        test_engine,
        setup_database,
    ):
        """Fire parallel async read requests using real per-request DB sessions."""
        session_factory = async_sessionmaker(
            bind=test_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

        async def _per_request_db():
            async with session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = _per_request_db
        user_id: int | None = None
        headers: dict[str, str] = {}
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
            ) as concurrent_client:
                user, _tok, headers = await create_authenticated_user(concurrent_client)
                user_id = user["id"]
                for idx in range(6):
                    await create_sample_post(
                        concurrent_client,
                        headers,
                        title=f"Concurrent Post {idx}",
                    )

                results: list[tuple[int, int]] = []

                async def _fetch_page(skip: int) -> None:
                    resp = await concurrent_client.get(
                        f"/api/users/{user_id}/posts?skip={skip}&limit=2",
                    )
                    results.append((resp.status_code, resp.json()["total"]))

                async with anyio.create_task_group() as tg:
                    for offset in (0, 2, 4, 0, 2, 4):
                        tg.start_soon(_fetch_page, offset)

                assert len(results) == 6
                assert all(status_code == 200 and total == 6 for status_code, total in results)
        finally:
            if user_id is not None and headers:
                async with AsyncClient(
                    transport=ASGITransport(app=app),
                    base_url="http://test",
                ) as cleanup_client:
                    await cleanup_client.delete(f"/api/users/{user_id}", headers=headers)
            app.dependency_overrides.clear()
