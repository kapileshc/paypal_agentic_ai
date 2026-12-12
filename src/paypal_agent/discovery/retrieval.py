"""Search ranking for reviewed capability descriptions."""
from collections import Counter
from math import log1p

from paypal_agent.catalog.registry import terms


def search_terms(text):
    words = terms(text) - {"to","a","an","the","of","my","is","for","in","on","by","with","i","and","it","me"}
    return {word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith(("ss","us")) else word for word in words}


def rank(query, tools, limit=5):
    if not 1 <= limit <= 20:
        raise ValueError("limit must be between 1 and 20")
    documents = [(tool, search_terms(tool.description + " " + tool.name)) for tool in tools]
    frequency = Counter(term for _, words in documents for term in words)
    query_terms = search_terms(query)
    weights = {term: log1p((len(documents) - frequency[term] + .5) /
                           (frequency[term] + .5)) for term in query_terms}
    hits = [(sum(weights[word] for word in sorted(query_terms & words)), tool)
            for tool, words in documents if query_terms & words]
    hits.sort(key=lambda item: (-item[0], item[1].name))
    return [tool for _, tool in hits[:limit]]
