"""Test: ingest_document tags facts with run_id and updates state."""
import sys, os, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import inspect
from ingestion.pipeline import ingest_document
from db.sqlite_ops import init_db, get_facts_by_run

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  PASS  {label}")
        passed += 1
    else:
        print(f"  FAIL  {label} {detail}")
        failed += 1

print("=== Test: Local KB Ingestion Pipeline ===\n")
init_db()

# 1. ingest_document passes run_id down to insert_fact (source inspection)
src = inspect.getsource(ingest_document)
check("ingest_document passes run_id to insert_fact", "run_id=run_id" in src)
check("ingest_document passes run_id to store_fact_embedding", "run_id=run_id" in src)

# 2. After ingestion with run_id, facts are retrievable via get_facts_by_run
test_doc = tempfile.NamedTemporaryFile(suffix=".md", delete=False, mode="w")
test_doc.write("# Sattva Opus Test\n\nSattva Opus is located in North Bangalore near Hebbal flyover.\n")
test_doc.write("The project has 3BHK flats starting at Rs 1.2 crore.\n")
test_doc.flush()
test_doc.close()

RUN_ID = "prun-ingesttest01"

try:
    summary = ingest_document(
        test_doc.name,
        run_id=RUN_ID,
        topic="Sattva Opus",
        tenant_id="alldoors",
    )
    facts_extracted = summary.get("total_facts", 0)
    check("ingest_document returns total_facts > 0", facts_extracted > 0,
          f"got: {facts_extracted}")

    run_facts = get_facts_by_run(RUN_ID, "alldoors")
    check("run-scoped facts appear in get_facts_by_run",
          len(run_facts) > 0, f"got {len(run_facts)} facts")
    check("all returned facts have correct run_id",
          all(f["run_id"] == RUN_ID for f in run_facts),
          f"mismatched run_ids: {set(f['run_id'] for f in run_facts)}")
except Exception as e:
    check("ingest_document with run_id completes", False, str(e))
    import traceback; traceback.print_exc()
finally:
    os.unlink(test_doc.name)

# 3. INGESTED_FACT_IDS in state is populated after ingestion
try:
    from db.pipeline_state import PipelineState, StateKeys
    from db.artifacts import create_pipeline_run
    state = PipelineState.load(RUN_ID)
    fact_ids = state.get(StateKeys.INGESTED_FACT_IDS)
    check("INGESTED_FACT_IDS set in state after ingestion",
          fact_ids is not None and len(fact_ids) > 0,
          f"got: {fact_ids}")
except Exception as e:
    check("INGESTED_FACT_IDS set in state after ingestion", False, str(e))

print(f"\nResults: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
