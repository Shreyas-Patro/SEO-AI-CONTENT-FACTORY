import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.sqlite_ops import (
    init_db, db_conn, create_cluster, create_article,
    compute_claim_key, upsert_web_verification, get_web_verifications_for_article,
    mark_claim_verified, is_claim_verified,
    MAX_ARTICLE_VERSIONS, list_article_versions, save_article_version,
    get_article_version, delete_article_version,
)

init_db()


def _make_test_article():
    cluster_id = create_cluster("Review Companion Test Cluster", "test-seed", tenant_id="alldoors")
    article_id = create_article(
        title="Test Article", slug=f"rc-test-{compute_claim_key(cluster_id, 'seed')}",
        cluster_id=cluster_id, article_type="spoke",
    )
    return article_id


def _cleanup(article_id):
    with db_conn() as conn:
        conn.execute("DELETE FROM web_verifications WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM article_versions WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM verification_queue WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))
        conn.commit()


def test_compute_claim_key_is_stable_and_article_scoped():
    k1 = compute_claim_key("art-1", "some claim")
    k2 = compute_claim_key("art-1", "some claim")
    k3 = compute_claim_key("art-2", "some claim")
    assert k1 == k2
    assert k1 != k3


def test_upsert_web_verification_inserts_then_updates():
    article_id = _make_test_article()
    try:
        upsert_web_verification(article_id, "claim A", "unclear", source_url="")
        rows = get_web_verifications_for_article(article_id)
        assert rows["claim A"]["status"] == "unclear"

        upsert_web_verification(article_id, "claim A", "confirmed",
                                 source_url="https://example.com", source_title="Example")
        rows = get_web_verifications_for_article(article_id)
        assert rows["claim A"]["status"] == "confirmed"
        assert rows["claim A"]["source_url"] == "https://example.com"

        with db_conn() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM web_verifications WHERE article_id = ? AND claim_text = ?",
                (article_id, "claim A"),
            ).fetchone()[0]
        assert count == 1  # updated in place, not duplicated
    finally:
        _cleanup(article_id)


def test_mark_claim_verified_is_durable():
    article_id = _make_test_article()
    try:
        assert is_claim_verified(article_id, "claim B") is False
        mark_claim_verified(article_id, "claim B", resolved_by="tester")
        assert is_claim_verified(article_id, "claim B") is True
    finally:
        _cleanup(article_id)


def test_mark_claim_verified_works_for_a_claim_never_queued_before():
    """A claim that was never flagged by the KB pass (e.g. yellow only from an
    unclear web verdict) has no pre-existing verification_queue row."""
    article_id = _make_test_article()
    try:
        with db_conn() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM verification_queue WHERE article_id = ?", (article_id,)
            ).fetchone()[0]
        assert count == 0
        mark_claim_verified(article_id, "never queued claim")
        assert is_claim_verified(article_id, "never queued claim") is True
    finally:
        _cleanup(article_id)


def test_save_article_version_caps_at_four():
    article_id = _make_test_article()
    try:
        for i in range(MAX_ARTICLE_VERSIONS):
            result = save_article_version(article_id, f"content v{i}", version_label=f"v{i}")
            assert result["ok"] is True

        blocked = save_article_version(article_id, "content v5", version_label="v5")
        assert blocked["ok"] is False
        assert len(blocked["versions"]) == MAX_ARTICLE_VERSIONS
    finally:
        _cleanup(article_id)


def test_get_and_delete_article_version():
    article_id = _make_test_article()
    try:
        result = save_article_version(article_id, "some content", version_label="v1")
        version = get_article_version(result["id"])
        assert version["content_md"] == "some content"

        delete_article_version(result["id"])
        assert get_article_version(result["id"]) is None
    finally:
        _cleanup(article_id)
