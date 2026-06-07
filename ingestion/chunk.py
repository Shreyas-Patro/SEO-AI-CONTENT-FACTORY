"""
Semantic text chunking.
"""

from langchain_text_splitters import RecursiveCharacterTextSplitter


def chunk_text(text, chunk_size=1000, chunk_overlap=150):
    """Split text into semantically meaningful chunks.

    Default 1000 chars / 150 overlap — handles typical research doc paragraphs
    (150-200 words) without cutting facts mid-sentence.
    """
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", " "],
        length_function=len,
    )
    chunks = splitter.split_text(text)
    return chunks