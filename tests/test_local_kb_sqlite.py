"""Test: run_id column on facts table and run-scoped retrieval."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import init_db, insert_fact, get_fact_by_id, get_facts_by_run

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

print("=== Test: Local KB SQLite ===\n")
init_db()

# 1. insert_fact accepts run_id without crashing
try:
    fid = insert_fact(
        content="Sattva test fact for run scoping",
        run_id="prun-testlocal",
        tenant_id="alldoors",
    )
    check("insert_fact accepts run_id kwarg", fid is not None)
except TypeError as e:
    check("insert_fact accepts run_id kwarg", False, str(e))
    import sys; sys.exit(1)

# 2. run_id is persisted
fact = get_fact_by_id(fid)
check("run_id is stored in facts table", fact["run_id"] == "prun-testlocal",
      f"got: {fact.get('run_id')}")

# 3. insert_fact without run_id stays None (backward compat)
fid2 = insert_fact(content="Global fact no run", tenant_id="alldoors")
fact2 = get_fact_by_id(fid2)
check("insert_fact without run_id gives run_id=None", fact2["run_id"] is None,
      f"got: {fact2.get('run_id')}")

# 4. get_facts_by_run returns only run-scoped facts
fid3 = insert_fact(content="Another Sattva fact", run_id="prun-testlocal", tenant_id="alldoors")
results = get_facts_by_run("prun-testlocal", "alldoors")
result_ids = [f["id"] for f in results]
check("get_facts_by_run returns run-scoped facts", fid in result_ids and fid3 in result_ids)
check("get_facts_by_run excludes global facts", fid2 not in result_ids)

# 5. get_facts_by_run returns empty for unknown run
empty = get_facts_by_run("prun-doesnotexist", "alldoors")
check("get_facts_by_run returns [] for unknown run_id", empty == [])

# 6. get_facts_by_run respects tenant_id
fid_other = insert_fact("Vault fact", run_id="prun-testlocal", tenant_id="vault_proptech")
vault_results = get_facts_by_run("prun-testlocal", "vault_proptech")
alldoors_results = get_facts_by_run("prun-testlocal", "alldoors")
check("get_facts_by_run respects tenant_id isolation",
      fid_other in [f["id"] for f in vault_results] and
      fid_other not in [f["id"] for f in alldoors_results])

print(f"\nResults: {passed} passed, {failed} failed")
if failed:
    sys.exit(1)
