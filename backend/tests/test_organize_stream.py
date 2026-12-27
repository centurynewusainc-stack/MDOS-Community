import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.services import organize_stream as service
from app.services.organize_stream import stream_events


class OrganizeStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_heartbeat_reports_wait_without_claiming_document_completion(self):
        async def run(emit):
            await emit({"type": "progress", "stage": "classifying", "step": "model", "completed": 0})
            await asyncio.Event().wait()
        with patch.object(service, "HEARTBEAT_SECONDS", .001, create=True):
            stream = stream_events(run)
            await anext(stream)
            event = json.loads(await anext(stream))
            await stream.aclose()
        self.assertEqual(event["type"], "heartbeat")
        self.assertIn("message", event)
        self.assertIn("elapsed_seconds", event)
        self.assertNotIn("completed", event)

    async def test_progress_precedes_result_and_result_is_not_an_apply(self):
        async def run(emit):
            await emit({"type": "progress", "stage": "classifying", "documents": [{"id": "a", "title": "资料"}]})
            return {"plan": {"groups": [], "title_suggestions": []}, "stats": {"classified": 1}}
        events = [json.loads(line) async for line in stream_events(run)]
        self.assertEqual([e["type"] for e in events], ["progress", "complete"])
        self.assertEqual(events[1]["stats"]["classified"], 1)

    async def test_exception_is_terminal_and_does_not_expose_provider_secrets(self):
        async def run(emit):
            raise RuntimeError("sensitive provider information")
        events = [json.loads(line) async for line in stream_events(run)]
        self.assertEqual([e["type"] for e in events], ["error"])
        self.assertNotIn("sensitive", json.dumps(events))

    async def test_closing_stream_cancels_work_instead_of_leaving_hidden_run(self):
        stopped = asyncio.Event()
        async def run(emit):
            try:
                await emit({"type": "progress", "stage": "titles"})
                await asyncio.Event().wait()
            finally:
                stopped.set()
        stream = stream_events(run)
        await anext(stream)
        await stream.aclose()
        self.assertTrue(stopped.is_set())


class OrganizeDocumentProgressTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, classifier, count=4, timeout=75):
        docs = [SimpleNamespace(id=uuid4(), title=f"资料{i}") for i in range(count)]
        class DB:
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            rollback = AsyncMock()
            async def execute(self, query): return SimpleNamespace(all=lambda: docs)
        async def visible(db, org, user, role, ids):
            return {d.id: {"title": d.title} for d in docs if d.id in ids}
        events = []
        async def emit(event): events.append(event)
        with patch.object(service, "async_session", DB), \
             patch.object(service, "validate_organize_documents", side_effect=visible), \
             patch.object(service, "build_organize_plan", new=AsyncMock(return_value={"groups": [], "title_suggestions": []})), \
             patch.object(service, "DOCUMENT_SECONDS", timeout, create=True), \
             patch("app.services.automatic_classification.classify_pending_document", side_effect=classifier):
            try:
                result = await service.run_organize(uuid4(), uuid4(), "member", emit)
                return events, result, None
            except Exception as exc:
                return events, None, exc

    async def test_document_steps_and_saved_metadata_are_emitted_before_next_document(self):
        async def classify(*args, on_progress=None, **kwargs):
            if on_progress:
                await on_progress({"step": "model", "message": "等待模型分类"})
                await on_progress({"step": "saving", "message": "验证并保存"})
            return {"status": "classified", "reason": "预算与融资资料", "category": "财务", "labels": ["预算"], "folder_name": "财务目录"}
        events, _, error = await self._run(classify, count=2)
        self.assertIsNone(error)
        first_done = next(e for e in events if e.get("outcome") == "classified")
        self.assertEqual(first_done.get("details", {}).get("labels"), ["预算"])
        self.assertEqual(first_done["details"]["folder_name"], "财务目录")
        self.assertEqual([e.get("step") for e in events if e.get("documents")][:4], ["checking", "model", "saving", "done"])

    async def test_repeated_provider_failures_stop_instead_of_timing_out_all_documents(self):
        async def classify(*args, **kwargs):
            return {"status": "failed", "reason": "模型超时", "error_code": "model_timeout"}
        events, _, error = await self._run(classify)
        self.assertIsNotNone(error)
        self.assertEqual(len([e for e in events if e.get("outcome") == "failed"]), 3)

    async def test_hung_document_is_cancelled_and_reported_as_timeout(self):
        stopped = asyncio.Event()
        async def classify(*args, **kwargs):
            try: await asyncio.Event().wait()
            finally: stopped.set()
        # The provider ordinarily has its own timeout. Simulate an index/save
        # phase stalling beyond that deadline, without waiting in real time.
        task = asyncio.create_task(self._run(classify, count=1, timeout=.01))
        try:
            events, _, error = await asyncio.wait_for(task, timeout=.2)
        except TimeoutError:
            self.fail("hung classification had no document deadline")
        self.assertTrue(stopped.is_set())
        self.assertIsNone(error)
        self.assertEqual(next(e for e in events if e.get("outcome") == "failed")["details"]["error_code"], "document_timeout")
