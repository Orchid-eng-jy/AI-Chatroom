"""Literal Unicode keyword matching and display-only phonetic sorting."""
import re
import unicodedata


def normalized(value):
    return unicodedata.normalize('NFKC', str(value)).casefold()


def keywords(query):
    return list(dict.fromkeys(normalized(query).split()))


def matches(query, *values):
    haystack = normalized(' '.join(str(value or '') for value in values))
    return all(token in haystack for token in keywords(query))


def match_spans(value, query):
    haystack, positions = '', []
    clusters = []
    start, current = 0, ''
    for index, char in enumerate(value):
        jamo = '\u1100' <= char <= '\u11ff'
        if current and (unicodedata.combining(char) or jamo and all('\u1100' <= item <= '\u11ff' for item in current)):
            current += char
        else:
            if current:
                clusters.append((start, index, current))
            start, current = index, char
    if current:
        clusters.append((start, len(value), current))
    for start, end, cluster in clusters:
        piece = normalized(cluster)
        haystack += piece
        positions.extend([(start, end)] * len(piece))
    spans = []
    for token in keywords(query):
        for found in re.finditer(re.escape(token), haystack):
            spans.append((positions[found.start()][0], positions[found.end() - 1][1]))
    result = []
    for start, end in sorted(spans):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def alphabetical_key(value):
    name = normalized(value).strip()
    try:
        from pypinyin import lazy_pinyin
        name = ''.join(lazy_pinyin(name))
    except ImportError:
        # Unicode ordering remains deterministic when the optional dependency is absent.
        pass
    return name, normalized(value)


def initial(value):
    key = alphabetical_key(value)[0]
    return key[0].upper() if key and key[0].isalpha() else '#'
