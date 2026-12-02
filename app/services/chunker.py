import re
from dataclasses import dataclass
from app.services.extractor import ExtractedPage


@dataclass
class TextChunk:
    """Represents a text chunk ready for embedding and indexing."""
    text: str
    page_number: int
    section: str
    chunk_index: int


def _is_heading(line: str) -> bool:
    """Detect if a line looks like a section heading."""
    cleaned = line.strip()
    if not cleaned or len(cleaned) > 100:
        return False
    # Markdown heading: # Title, ## Subtitle
    if re.match(r"^#{1,6}\s+\S+", cleaned):
        return True
    # Numbered heading: 1. Introduction, 1.2 Overview, 2.3.1 Setup
    if re.match(r"^(\d+\.)+\s+[A-Za-z]", cleaned):
        return True
    # Explicit section label: Section 1, Chapter 2, Part A, Appendix B
    if re.match(r"^(Section|Chapter|Part|Appendix)\s+[\dA-Z]", cleaned, re.IGNORECASE):
        return True
    # Short all-caps heading: e.g. "EXECUTIVE SUMMARY", "ABSTRACT"
    if cleaned.isupper() and len(cleaned) >= 3 and any(c.isalpha() for c in cleaned):
        return True
    return False


def _clean_heading_title(line: str) -> str:
    """Strip markdown markers and extra whitespace from a heading line."""
    cleaned = re.sub(r"^#+\s*", "", line.strip())
    return cleaned[:100]


def _recursive_split(text: str, separators: list[str], max_size: int) -> list[str]:
    """
    Recursively split text using a hierarchy of natural separators until
    all segments fit within max_size or cannot be split further.
    """
    if len(text) <= max_size or not separators:
        return [text] if text else []

    separator = separators[0]
    next_separators = separators[1:]

    if separator == "":
        # Character fallback: chunk strictly by character slices
        return [text[i : i + max_size] for i in range(0, len(text), max_size)]

    splits = text.split(separator)
    final_pieces: list[str] = []

    for piece in splits:
        if not piece:
            continue
        if len(piece) <= max_size:
            final_pieces.append(piece)
        else:
            final_pieces.extend(_recursive_split(piece, next_separators, max_size))

    return final_pieces


def _merge_pieces_with_overlap(
    pieces: list[str],
    chunk_size: int,
    chunk_overlap: int,
    separator: str = " "
) -> list[str]:
    """
    Combines granular pieces into chunks up to chunk_size,
    retaining chunk_overlap characters between successive chunks.
    """
    chunks: list[str] = []
    current_chunk: list[str] = []
    current_length = 0

    for piece in pieces:
        piece_len = len(piece) + (len(separator) if current_chunk else 0)

        if current_length + piece_len <= chunk_size:
            current_chunk.append(piece)
            current_length += piece_len
        else:
            if current_chunk:
                merged_text = separator.join(current_chunk).strip()
                if merged_text:
                    chunks.append(merged_text)

                # Retain tail pieces as overlap for the next chunk
                overlap_pieces: list[str] = []
                overlap_len = 0
                for p in reversed(current_chunk):
                    p_len = len(p) + (len(separator) if overlap_pieces else 0)
                    if overlap_len + p_len <= chunk_overlap:
                        overlap_pieces.insert(0, p)
                        overlap_len += p_len
                    else:
                        break
                current_chunk = overlap_pieces
                current_length = overlap_len

            current_chunk.append(piece)
            current_length += len(piece) + (len(separator) if len(current_chunk) > 1 else 0)

    if current_chunk:
        merged_text = separator.join(current_chunk).strip()
        if merged_text and (not chunks or chunks[-1] != merged_text):
            chunks.append(merged_text)

    return chunks


def chunk_pages(
    pages: list[ExtractedPage],
    chunk_size: int = 800,
    chunk_overlap: int = 150,
) -> list[TextChunk]:
    """
    Recursively chunks extracted pages into semantically cohesive units:
    1. Tracks section headings across document pages.
    2. Recursively splits text by natural boundaries (paragraphs -> newlines -> sentences -> words).
    3. Merges pieces with chunk_overlap to preserve context across boundaries.
    4. Attaches page_number, section heading, and sequential chunk_index to each chunk.
    """
    if chunk_size <= chunk_overlap:
        raise ValueError("chunk_size must be strictly greater than chunk_overlap.")

    separators = ["\n\n", "\n", ". ", " ", ""]
    chunks: list[TextChunk] = []
    current_chunk_index = 0
    current_section = "General"

    for page in pages:
        text = page.text.strip()
        if not text:
            continue

        # Inspect lines on this page to detect any section heading
        lines = text.split("\n")
        page_sections: list[tuple[str, str]] = []
        current_block: list[str] = []

        for line in lines:
            if _is_heading(line):
                if current_block:
                    page_sections.append((current_section, "\n".join(current_block)))
                    current_block = []
                current_section = _clean_heading_title(line)
            current_block.append(line)

        if current_block:
            page_sections.append((current_section, "\n".join(current_block)))

        # Chunk each section block recursively
        for section_name, block_text in page_sections:
            clean_block = block_text.strip()
            if not clean_block:
                continue

            if len(clean_block) <= chunk_size:
                chunks.append(
                    TextChunk(
                        text=clean_block,
                        page_number=page.page_number,
                        section=section_name,
                        chunk_index=current_chunk_index,
                    )
                )
                current_chunk_index += 1
            else:
                pieces = _recursive_split(clean_block, separators, chunk_size)
                merged_chunks = _merge_pieces_with_overlap(pieces, chunk_size, chunk_overlap)
                for c_text in merged_chunks:
                    chunks.append(
                        TextChunk(
                            text=c_text,
                            page_number=page.page_number,
                            section=section_name,
                            chunk_index=current_chunk_index,
                        )
                    )
                    current_chunk_index += 1

    return chunks
