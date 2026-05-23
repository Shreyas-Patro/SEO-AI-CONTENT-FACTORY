"""
Phase 8 test: Verify that read_back_injections updates SQLite content_md.
No API calls. Creates a temp article, simulates injection to a temp file,
and verifies the DB is updated.
"""
import sys, os, re, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import (
    init_db, create_cluster, create_article, get_article, update_article,
    db_conn, get_article_by_slug
)

init_db()

passed = 0
failed = 0

def check(label, condition, detail=""):
    global passed, failed
    if condition:
        print(f"  [PASS] {label}")
        passed += 1
    else:
        print(f"  [FAIL] {label} {detail}")
        failed += 1

print("=== Phase 8 Test: Link Engine Write-Back ===\n")

# 1. Create a test cluster + article in DB
test_cluster_id = create_cluster("Phase8 Test Cluster", "HSR Layout")
test_slug = "p8test-hsr-layout-guide"

# Clean up any leftover from prior runs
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
original_body = ("## Introduction\n\nHSR Layout is a popular locality in Bangalore.\n\n"
                 "## Property Prices\n\nProperties in HSR Layout cost around Rs 8,500 per sq ft.")
update_article(test_article_id, content_md=original_body, internal_link_count=0)

check("Test article created in DB", get_article(test_article_id) is not None)

# 2. Simulate the link engine writing an injected version to a temp file
injected_body = ("## Introduction\n\n"
                 "[HSR Layout](https://canvas-homes.com/hsr-layout) is a popular locality in Bangalore.\n\n"
                 "## Property Prices\n\n"
                 "Properties in HSR Layout cost around Rs 8,500 per sq ft. "
                 "See our [property price guide](https://canvas-homes.com/hsr-layout-prices).")

with tempfile.TemporaryDirectory() as tmpdir:
    corpus_dir = Path(tmpdir)
    injected_md = (
        "---\n"
        'title: "Phase8 Test: HSR Layout Guide"\n'
        f"slug: {test_slug}\n"
        f"url: /{test_slug}\n"
        "---\n\n"
        + injected_body
    )
    (corpus_dir / f"{test_slug}.md").write_text(injected_md, encoding="utf-8")

    # 3. Call read_back_injections
    from link_engine_bridge import read_back_injections
    result = read_back_injections(corpus_dir, test_cluster_id)

    check("read_back_injections returns a dict", isinstance(result, dict))
    check("1 article updated in DB",
          result.get("updated", 0) == 1,
          f"-- updated={result.get('updated')}, skipped={result.get('skipped')}, errors={result.get('errors')}")

    # 4. Verify SQLite was updated
    updated_article = get_article(test_article_id)
    updated_content = updated_article.get("content_md", "")
    check("SQLite content_md now contains injected links",
          "[HSR Layout]" in updated_content or "canvas-homes.com" in updated_content,
          f"-- content_md still original? {updated_content[:80]}")

    link_count = len(re.findall(r'\[([^\]]+)\]\([^)]+\)', updated_content))
    db_link_count = updated_article.get("internal_link_count", 0)
    check("internal_link_count updated correctly in DB",
          db_link_count == link_count,
          f"-- db has {db_link_count}, actual links in content: {link_count}")

# 5. Test that unchanged content is skipped
with tempfile.TemporaryDirectory() as tmpdir2:
    corpus_dir2 = Path(tmpdir2)
    same_md = (
        "---\n"
        'title: "Phase8 Test: HSR Layout Guide"\n'
        f"slug: {test_slug}\n"
        f"url: /{test_slug}\n"
        "---\n\n"
        + injected_body
    )
    (corpus_dir2 / f"{test_slug}.md").write_text(same_md, encoding="utf-8")

    result2 = read_back_injections(corpus_dir2, test_cluster_id)
    check("Unchanged content is skipped (not re-updated)",
          result2.get("skipped", 0) >= 1 and result2.get("updated", 0) == 0,
          f"-- skipped={result2.get('skipped')}, updated={result2.get('updated')}")

# 6. Test that unknown slug is skipped cleanly (no crash)
with tempfile.TemporaryDirectory() as tmpdir3:
    corpus_dir3 = Path(tmpdir3)
    unknown_md = (
        "---\n"
        'title: "Unknown Article"\n'
        "slug: p8-nonexistent-slug-xyz\n"
        "url: /p8-nonexistent-slug-xyz\n"
        "---\n\nSome content.\n"
    )
    (corpus_dir3 / "p8-nonexistent-slug-xyz.md").write_text(unknown_md, encoding="utf-8")
    result3 = read_back_injections(corpus_dir3, test_cluster_id)
    check("Unknown slug is skipped without crash",
          result3.get("errors", 0) == 0 and result3.get("skipped", 0) >= 1,
          f"-- errors={result3.get('errors')}, skipped={result3.get('skipped')}")

# 7. Verify duplicate imports are gone from link_engine_bridge
import inspect
import link_engine_bridge as bridge_module
source = inspect.getsource(bridge_module)
cmd_count = source.count("import cmd\n")
langchain_count = source.count("from langchain import env\n")
check("Duplicate 'import cmd' removed",
      cmd_count == 0,
      f"-- found {cmd_count} occurrence(s)")
check("Unused 'from langchain import env' removed",
      langchain_count == 0,
      f"-- found {langchain_count} occurrence(s)")

# 8. Verify cluster_pass and global_pass call read_back_injections
check("cluster_pass calls read_back_injections",
      "read_back_injections" in inspect.getsource(bridge_module.cluster_pass),
      f"-- not found in cluster_pass source")
check("global_pass calls read_back_injections",
      "read_back_injections" in inspect.getsource(bridge_module.global_pass),
      f"-- not found in global_pass source")

# Cleanup
with db_conn() as conn:
    conn.execute("DELETE FROM articles WHERE slug = ?", (test_slug,))
    conn.execute("DELETE FROM clusters WHERE id = ?", (test_cluster_id,))
    conn.commit()

print(f"\nResults: {passed} passed, {failed} failed")
if failed > 0:
    print("PHASE 8 TEST FAILED -- do not commit")
    sys.exit(1)
else:
    print("PHASE 8 TEST PASSED -- safe to commit")
