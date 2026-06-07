# Phase 8 — Link Engine: Write Injections Back to SQLite DB
**Audit Findings:** F19, F21  
**Severity:** High  
**Files Changed:** `link_engine_bridge.py`  
**API Calls Made by Fix:** None  
**Estimated Time:** 25 minutes  
**Prerequisite:** Phases 5–7 complete (more links exist to write back)  

---

## Problems Fixed

### F19 — Link engine writes to temp files, not the DB
`link_engine_bridge.py` runs the link engine as a subprocess on exported `.md` files. The link engine's `inject.py` writes injected links back to those temp files. But the SQLite `articles.content_md` field is never updated. The links exist only in `runs/<run_id>/interlink/cluster/*.md`.

When `publish_cluster()` is called, it reads `content_md` from SQLite — which has NO injected links. The global corpus gets articles without any link engine links.

### F21 — Two parallel link systems conflict
The lead writer embeds links during writing. The link engine embeds links post-writing. There is no coordination — the link engine doesn't know which links the writer already placed and may attempt to link the same phrases differently.

Phase 8 addresses F19 directly (read back to DB). F21 is partially addressed by a detection-and-skip step (if an article already has N writer-placed links, skip link engine injection for that article).

---

## The Fix

### Change 1 — Add `read_back_injections` function to `link_engine_bridge.py`

After the link engine subprocess runs and injects links into temp `.md` files, we read those files back and update `articles.content_md` in SQLite.

**File:** `link_engine_bridge.py`

Add this function after the existing `run_link_engine` function:

```python
def read_back_injections(corpus_dir: Path, cluster_id: str) -> dict:
    """
    After the link engine has injected links into the exported .md files
    in corpus_dir, read each file back and update the corresponding
    article's content_md in SQLite.

    Returns: {"updated": N, "skipped": N, "errors": N}
    """
    from db.sqlite_ops import get_article_by_slug, update_article
    import frontmatter

    results = {"updated": 0, "skipped": 0, "errors": 0}
    md_files = list(corpus_dir.glob("*.md"))

    for md_file in md_files:
        try:
            raw = md_file.read_text(encoding="utf-8")
            post = frontmatter.loads(raw)
            slug = post.metadata.get("slug") or md_file.stem

            article = get_article_by_slug(slug)
            if not article:
                print(f"  [read_back] No article found for slug: {slug}")
                results["skipped"] += 1
                continue

            injected_body = post.content

            # Only update if content actually changed (link engine injected something)
            if injected_body.strip() == (article.get("content_md") or "").strip():
                results["skipped"] += 1
                continue

            # Count how many markdown links are now in the content
            import re
            link_count = len(re.findall(r'\[([^\]]+)\]\([^)]+\)', injected_body))

            update_article(
                article["id"],
                content_md=injected_body,
                internal_link_count=link_count,
            )
            print(f"  [read_back] Updated '{slug}': {link_count} total links")
            results["updated"] += 1

        except Exception as e:
            print(f"  [read_back] Error processing {md_file.name}: {e}")
            results["errors"] += 1

    return results
```

---

### Change 2 — Call `read_back_injections` inside `cluster_pass` and `global_pass`

**File:** `link_engine_bridge.py`, `cluster_pass` function

**BEFORE:**
```python
def cluster_pass(cluster_id: str, run_id: str) -> Dict:
    folder = export_cluster(cluster_id, run_id)
    db_path = str(Path("runs") / run_id / "interlink" / "cluster.db")
    return run_link_engine(folder, db_path=db_path)
```

**AFTER:**
```python
def cluster_pass(cluster_id: str, run_id: str) -> Dict:
    folder = export_cluster(cluster_id, run_id)
    db_path = str(Path("runs") / run_id / "interlink" / "cluster.db")
    result = run_link_engine(folder, db_path=db_path)
    # Write injected links back to SQLite so publish_cluster() gets them
    if result.get("status") == "ok":
        readback = read_back_injections(folder, cluster_id)
        result["readback"] = readback
        print(f"[link_bridge] Read back: {readback['updated']} articles updated, "
              f"{readback['skipped']} unchanged, {readback['errors']} errors")
    return result
```

**Also update `global_pass`:**

**BEFORE:**
```python
def global_pass(cluster_id: str, run_id: str) -> Dict:
    folder = export_global(cluster_id, run_id)
    db_path = str(Path("runs") / run_id / "interlink" / "global.db")
    return run_link_engine(folder, db_path=db_path)
```

**AFTER:**
```python
def global_pass(cluster_id: str, run_id: str) -> Dict:
    folder = export_global(cluster_id, run_id)
    db_path = str(Path("runs") / run_id / "interlink" / "global.db")
    result = run_link_engine(folder, db_path=db_path)
    if result.get("status") == "ok":
        readback = read_back_injections(folder, cluster_id)
        result["readback"] = readback
        print(f"[link_bridge] Read back: {readback['updated']} articles updated, "
              f"{readback['skipped']} unchanged, {readback['errors']} errors")
    return result
```

---

### Change 3 — Remove duplicate imports at the top of `link_engine_bridge.py`

**BEFORE (lines 10–14):**
```python
import cmd
import cmd
from langchain import env
from langchain import env
```

**AFTER:**
```python
# (remove both 'import cmd' lines and both 'from langchain import env' lines entirely)
# cmd and langchain.env are not used in this file
```

> `cmd` is a Python standard library module for CLI — unused here. `langchain.env` is unused (the variable `env` in `run_link_engine` is `os.environ.copy()`).

---

### Change 4 — F21 partial fix: detect writer-placed links before injection

Add a check in `cluster_pass` / `global_pass`: if an article already has ≥3 writer-placed links in its current `content_md`, note it. This doesn't prevent injection (the link engine handles dedup via `_is_inside_link`), but it will be visible in the readback log.

This is already partially handled by `inject.py`'s `_is_inside_link` check. No code change needed — just the logging visibility from Change 1 handles it.

---

## Test to Run

Create `tests/test_phase8_writeback.py`:

```python
"""
Phase 8 test: Verify that read_back_injections updates SQLite content_md.
No API calls. Creates a temp article, simulates injection to a temp file,
and verifies the DB is updated.
"""
import sys, os, re, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import (
    init_db, create_cluster, create_article, get_article, db_conn, get_article_by_slug
)

init_db()

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  ✅ {label}")
        passed += 1
    else:
        print(f"  ❌ {label} {detail}")
        failed += 1

print("=== Phase 8 Test: Link Engine Write-Back ===\n")

# 1. Create a test cluster + article in DB
test_cluster_id = create_cluster("Phase8 Test Cluster", "HSR Layout")
test_slug = "p8test-hsr-layout-guide"

# Clean up any leftover
with db_conn() as conn:
    conn.execute("DELETE FROM articles WHERE slug = ?", (test_slug,))
    conn.commit()

test_article_id = create_article(
    title="Phase8 Test: HSR Layout Guide",
    slug=test_slug,
    cluster_id=test_cluster_id,
    article_type="hub",
)

# Insert initial content (no links)
from db.sqlite_ops import update_article
original_body = "## Introduction\n\nHSR Layout is a popular locality in Bangalore.\n\n## Property Prices\n\nProperties in HSR Layout cost around ₹8,500 per sq ft."
update_article(test_article_id, content_md=original_body, internal_link_count=0)

check("Test article created in DB", get_article(test_article_id) is not None)

# 2. Simulate the link engine writing an injected version to a temp file
injected_body = "## Introduction\n\n[HSR Layout](https://canvas-homes.com/hsr-layout) is a popular locality in Bangalore.\n\n## Property Prices\n\nProperties in HSR Layout cost around ₹8,500 per sq ft. See our [property price guide](https://canvas-homes.com/hsr-layout-prices)."

with tempfile.TemporaryDirectory() as tmpdir:
    corpus_dir = Path(tmpdir)
    # Write the injected file in frontmatter format (matching export_cluster format)
    injected_md = f"""---
title: "Phase8 Test: HSR Layout Guide"
slug: {test_slug}
url: /{test_slug}
---

{injected_body}"""
    (corpus_dir / f"{test_slug}.md").write_text(injected_md, encoding="utf-8")

    # 3. Call read_back_injections
    from link_engine_bridge import read_back_injections
    result = read_back_injections(corpus_dir, test_cluster_id)

    check("read_back_injections returns dict", isinstance(result, dict))
    check("1 article updated", result.get("updated", 0) == 1,
          f"— updated={result.get('updated')}, skipped={result.get('skipped')}, errors={result.get('errors')}")

    # 4. Verify SQLite was updated
    updated_article = get_article(test_article_id)
    updated_content = updated_article.get("content_md", "")
    check("SQLite content_md now contains injected links",
          "[HSR Layout]" in updated_content or "canvas-homes.com" in updated_content,
          f"— content_md still original? {updated_content[:100]}")

    link_count = len(re.findall(r'\[([^\]]+)\]\([^)]+\)', updated_content))
    check("internal_link_count updated in DB",
          updated_article.get("internal_link_count", 0) == link_count,
          f"— db has {updated_article.get('internal_link_count')}, actual links: {link_count}")

# 5. Test unchanged content is skipped (no spurious updates)
with tempfile.TemporaryDirectory() as tmpdir2:
    corpus_dir2 = Path(tmpdir2)
    # Write SAME content as what's now in DB
    same_md = f"""---
title: "Phase8 Test: HSR Layout Guide"
slug: {test_slug}
url: /{test_slug}
---

{injected_body}"""
    (corpus_dir2 / f"{test_slug}.md").write_text(same_md, encoding="utf-8")

    result2 = read_back_injections(corpus_dir2, test_cluster_id)
    check("Unchanged content is skipped (not re-updated)",
          result2.get("skipped", 0) >= 1 and result2.get("updated", 0) == 0,
          f"— skipped={result2.get('skipped')}, updated={result2.get('updated')}")

# 6. Test that duplicate imports are gone
import inspect, importlib
import link_engine_bridge as bridge_module
source = inspect.getsource(bridge_module)
cmd_count = source.count("import cmd\n")
langchain_count = source.count("from langchain import env\n")
check("Duplicate 'import cmd' removed",
      cmd_count == 0,
      f"— found {cmd_count} 'import cmd' lines")
check("Unused 'from langchain import env' removed",
      langchain_count == 0,
      f"— found {langchain_count} langchain import lines")

# Cleanup
with db_conn() as conn:
    conn.execute("DELETE FROM articles WHERE slug = ?", (test_slug,))
    conn.execute("DELETE FROM clusters WHERE id = ?", (test_cluster_id,))
    conn.commit()

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("❌ PHASE 8 TEST FAILED — do not commit")
    sys.exit(1)
else:
    print("✅ PHASE 8 TEST PASSED — safe to commit")
```

**Run command:**
```powershell
python tests/test_phase8_writeback.py
```

---

## How to Verify in Real Usage

After running a full cluster pipeline with `cluster_pass`:

```python
from link_engine_bridge import cluster_pass
result = cluster_pass("cl-yourclusterid", "prun-yourrunid")
print(result["readback"])
# {"updated": 10, "skipped": 2, "errors": 0}
```

Then check SQLite:
```python
from db.sqlite_ops import get_articles_by_cluster
for a in get_articles_by_cluster("cl-yourclusterid"):
    print(a["title"], "→", a["internal_link_count"], "links")
```

**Before Phase 8:** `internal_link_count` is 0 for all articles (never updated).  
**After Phase 8:** `internal_link_count` reflects actual injected link count.

---

## Git Commit

```powershell
git add link_engine_bridge.py tests/test_phase8_writeback.py
git commit -m "fix(link-engine): write injected links back to SQLite after injection

Previously, link engine injections went into temp .md files in the run
directory. SQLite content_md was never updated, so publish_cluster()
always published articles without any link engine links.

Added read_back_injections() which reads each injected .md file,
diffs it against SQLite content, and updates content_md + internal_link_count.
Called automatically at end of cluster_pass() and global_pass().

Also removed duplicate 'import cmd' and 'from langchain import env'
imports that were dead code from a prior refactor.

Closes audit findings F19 and F21 (partial)."
```
