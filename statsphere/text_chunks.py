def split_words(text: str, size: int = 200, overlap: int = 30) -> list:
    words = text.split()
    if len(words) <= size:
        return [" ".join(words)]
    chunks, start = [], 0
    while start < len(words):
        chunks.append(" ".join(words[start:start + size]))
        if start + size >= len(words):
            break
        start += size - overlap
    return chunks
