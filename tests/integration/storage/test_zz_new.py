import json, sys, pytest
from datetime import UTC, datetime
sys.path.insert(0, "/scratch/haoran/tmp/trajectory-spans/cmp7b")
from seed import seeded, OWNER
from tests.support.attempt_ledger import read_events
from cloud_agent.context.context_view import assemble_thread_context
from cloud_agent.context.context_timing import assemble_timing
from cloud_agent.context.context_dna import window_bands
from cloud_agent.context.context_request import assemble_request
from cloud_agent.domain.span_ids import read_span_id
pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]
async def test_new(ledger_db, ledger_store):
    q = ledger_store.conversation_contexts; out = {}
    turns = await seeded(ledger_db, ledger_store)
    await read_events(ledger_store)
    for stored in (True, False):
        if not stored:
            async with ledger_db.acquire() as c:
                await c.execute("UPDATE agent_attempt_totals SET requests=NULL, recorded=NULL")
        for name, jobs in turns.items():
            read = await q.overview(jobs[0], user_id=OWNER, newest=5000)
            v = assemble_thread_context(read, generated_at=datetime(2026,1,1,tzinfo=UTC)).model_dump(mode="json")
            reqs = [assemble_request(await q.request(jobs[0], user_id=OWNER, answer=read_span_id(p["span_id"]), previews=300)).model_dump(mode="json") for p in v["requests"]]
            for r in reqs:
                for e in r["reconstructed"]["entries"]:
                    if e["span_id"]:
                        text = await q.text(jobs[0], user_id=OWNER, span=read_span_id(e["span_id"]), side=e["side"], offset=0, limit=20000)
                        assert " ".join(text.text[:200].split()) == e["preview"], (name, e, text)
                        extra = len(e["name"] or "") if e["side"] == "input" and e["category"] == "tool_calls" else 0
                        assert text.chars + extra == e["chars"], (name, e, text)
            bands = window_bands(await q.carried(jobs[0], user_id=OWNER, first=0, last=59)).model_dump(mode="json")
            for p, b in zip(v["requests"], bands["requests"], strict=True):
                assert sum(i[2] for i in b["items"]) + b["folded_tokens"] == sum(p["categories"]), (name, p["index"])
            got = {"view": v, "timing": assemble_timing(await q.times(jobs[0], user_id=OWNER)).model_dump(mode="json"), "requests": reqs, "bands": bands}
            if stored: out[name] = got
            else: assert out[name] == got, name
    json.dump(out, open("/scratch/haoran/tmp/trajectory-spans/cmp7b/new.json", "w"), indent=1)
