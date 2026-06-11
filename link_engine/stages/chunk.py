import re
import uuid
from hashlib import md5
from typing import List, Tuple, Optional

from link_engine.db.models import Article, Chunk, Error
from link_engine.db.session import get_session


def compute_chunk_hash(text: str, position_index: int = 0) -> str:
    return md5(f"{position_index}:{text}".encode()).hexdigest()


def _split_into_sections(body: str) -> List[Tuple[Optional[str], str, int]]:
    """
    Split markdown body by ## and ### headings.
    Returns list of (heading, text, char_start_of_text).
    """
    # Regex finds headings at start of line
    pattern = re.compile(r'^(#{2,3} .+)$', re.MULTILINE)
    matches = list(pattern.finditer(body))

    sections = []

    if not matches:
        # No headings — treat whole body as one section
        sections.append((None, body.strip(), 0))
        return sections

    # Text before first heading (intro)
    if matches[0].start() > 0:
        intro = body[:matches[0].start()].strip()
        if intro:
            sections.append((None, intro, 0))

    for i, match in enumerate(matches):
        heading = match.group(1).lstrip('#').strip()
        text_start = match.end() + 1  # +1 for newline
        text_end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        text = body[text_start:text_end].strip()

        # char_start is where the heading line starts
        section_char_start = match.start()
        sections.append((heading, text, section_char_start))

    return sections


def _split_on_paragraphs(text: str, char_offset: int, max_words: int = 300) -> List[Tuple[str, int, int]]:
    """
    Further split a large text block on paragraph boundaries.
    Returns list of (chunk_text, char_start, char_end).
    """
    paragraphs = re.split(r'\n\n+', text)
    chunks = []
    current_text = ""
    current_start = char_offset
    cursor = char_offset

    for para in paragraphs:
        para_word_count = len(para.split())
        combined_words = len((current_text + " " + para).split()) if current_text else para_word_count

        if current_text and combined_words > max_words:
            # Flush current
            chunks.append((current_text.strip(), current_start, cursor))
            current_start = cursor
            current_text = para
        else:
            current_text = (current_text + "\n\n" + para).strip() if current_text else para

        cursor += len(para) + 2  # +2 for \n\n separator

    if current_text.strip():
        chunks.append((current_text.strip(), current_start, cursor))

    return chunks


def chunk_article(article: Article, session) -> List[Chunk]:
    """
    Chunk a single article's body text.
    Deletes old chunks and creates fresh ones.
    Uses a savepoint so a failure on one article doesn't poison the session
    for subsequent articles in the same batch.
    """
    # Delete stale chunks for this article
    # Delete stale chunks + their dependents (embeddings, matches, anchors, injections).
    # Must delete children before parent or SQLite's FK constraint blocks us.
    from link_engine.db.models import Embedding, Match, Anchor, Injection

    # Savepoint: if anything below fails, only this article's work is rolled back.
    # The outer session transaction remains alive for the next article.
    sp = session.begin_nested()
    try:
        return _chunk_article_inner(article, session)
    except Exception as e:
        sp.rollback()
        try:
            session.add(Error(
                stage="chunking",
                article_id=article.article_id,
                error_type="chunk_error",
                message=str(e),
                rerun_eligible=True,
            ))
            session.flush()
        except Exception:
            pass
        return []


def _chunk_article_inner(article: Article, session) -> List[Chunk]:
    from link_engine.db.models import Embedding, Match, Anchor, Injection

    stale_chunk_ids = [
        c.chunk_id for c in
        session.query(Chunk).filter(Chunk.article_id == article.article_id).all()
    ]
    if stale_chunk_ids:
        # Find all matches involving these chunks (as source OR target)
        stale_match_ids = [
            m.match_id for m in session.query(Match).filter(
                (Match.source_chunk_id.in_(stale_chunk_ids)) |
                (Match.target_chunk_id.in_(stale_chunk_ids))
            ).all()
        ]
        if stale_match_ids:
            # Anchors → Injections (deepest children first)
            stale_anchor_ids = [
                a.anchor_id for a in session.query(Anchor).filter(
                    Anchor.match_id.in_(stale_match_ids)
                ).all()
            ]
            if stale_anchor_ids:
                session.query(Injection).filter(
                    Injection.anchor_id.in_(stale_anchor_ids)
                ).delete(synchronize_session=False)
                session.query(Anchor).filter(
                    Anchor.anchor_id.in_(stale_anchor_ids)
                ).delete(synchronize_session=False)
            session.query(Match).filter(
                Match.match_id.in_(stale_match_ids)
            ).delete(synchronize_session=False)

        # Embeddings (direct child of Chunk)
        session.query(Embedding).filter(
            Embedding.chunk_id.in_(stale_chunk_ids)
        ).delete(synchronize_session=False)

        # Finally, the chunks themselves
        session.query(Chunk).filter(
            Chunk.chunk_id.in_(stale_chunk_ids)
        ).delete(synchronize_session=False)

    session.flush()
    # Read the body text (strip frontmatter)
    import frontmatter as fm
    raw = open(article.file_path, encoding="utf-8").read()
    post = fm.loads(raw)
    body = post.content

    # Store char offsets relative to body; inject.py adds frontmatter length back
    sections = _split_into_sections(body)
    chunks = []
    position_index = 0

    for heading, section_text, section_start in sections:
        word_count = len(section_text.split())

        if word_count <= 300:
            # Single chunk
            chunk_text = section_text
            char_start = section_start
            char_end = section_start + len(section_text)
            chunk = Chunk(
                chunk_id=str(uuid.uuid4()),
                article_id=article.article_id,
                heading=heading,
                text=chunk_text,
                char_start=char_start,
                char_end=char_end,
                word_count=len(chunk_text.split()),
                chunk_hash=compute_chunk_hash(chunk_text, position_index),
                position_index=position_index,
            )
            session.add(chunk)
            chunks.append(chunk)
            position_index += 1
        else:
            # Split large section into paragraph-based sub-chunks
            sub_chunks = _split_on_paragraphs(section_text, section_start)
            for i, (sub_text, sub_start, sub_end) in enumerate(sub_chunks):
                chunk = Chunk(
                    chunk_id=str(uuid.uuid4()),
                    article_id=article.article_id,
                    heading=heading if i == 0 else f"{heading} (cont.)",
                    text=sub_text,
                    char_start=sub_start,
                    char_end=sub_end,
                    word_count=len(sub_text.split()),
                    chunk_hash=compute_chunk_hash(sub_text, position_index),
                    position_index=position_index,
                )
                session.add(chunk)
                chunks.append(chunk)
                position_index += 1

    session.flush()
    return chunks


def chunk_all_articles(articles: List[Article], session) -> int:
    total = 0
    for article in articles:
        chunks = chunk_article(article, session)
        total += len(chunks)
    return total