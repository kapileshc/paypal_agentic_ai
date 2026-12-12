"""Small labeled baseline for docs retrieval, separate from tool selection."""
import argparse

from paypal_agent.interfaces.cli import passage_search


# Evidence anchors identify a relevant passage independently of its current line number.
CASES = [
    ("How many schemas should the planner initially see?", "Start with top 5 schemas"),
    ("What should happen after a payment times out?", "then use a documented same-key retry"),
    ("How is an approved action tied to its payload?", "Bind approval to principal"),
    ("Which database is acceptable for a single-process local demo?", "SQLite acceptable"),
    ("Why keep tool discovery and document search separate?", "The catalog describes actions"),
    ("What should we clarify when sending a $50 invoice?", "clarify recipient"),
    ("How do checkpoints help when the workflow resumes?", "persistent checkpointing"),
    ("How does the system prevent different currencies being added together?", "Do not sum different currencies"),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vector", action="store_true", help="Evaluate the BGE-M3/ChromaDB retriever")
    args = parser.parse_args()
    retrieve = passage_search
    if args.vector:
        from paypal_agent.ai.knowledge import search
        from paypal_agent.ai.models import Models
        model = Models()
        def retrieve(question):
            return search(question, model)
    top_one = top_three = 0
    for question, anchor in CASES:
        results = retrieve(question)
        ranks = [i for i, row in enumerate(results, 1) if anchor.lower() in row["passage"].lower()]
        rank = min(ranks) if ranks else None
        top_one += rank == 1
        top_three += rank is not None
        print(f"{rank or 'miss'}  {question}")
    print(f"Relevant passage at rank 1: {top_one}/{len(CASES)}")
    print(f"Relevant passage in top 3: {top_three}/{len(CASES)}")


if __name__ == "__main__":
    main()
