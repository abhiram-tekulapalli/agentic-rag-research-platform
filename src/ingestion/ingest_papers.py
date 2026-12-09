# This program retrieves real Semantic Scholar papers, removes papers without abstracts, creates embeddings for the remaining abstracts, and stores them with metadata in ChromaDB.
from sentence_transformers import SentenceTransformer
import chromadb
from src.retrieval.semantic_scholar import search_papers

model = SentenceTransformer("all-MiniLM-L6-v2")

papers = search_papers("federated learning", limit=10)

papers_with_abstracts = [
    paper for paper in papers
    if paper.get("abstract")
]

abstracts = [paper["abstract"] for paper in papers_with_abstracts]

embeddings = model.encode(abstracts).tolist()

client = chromadb.PersistentClient(path="data/chroma")

collection = client.get_or_create_collection(
    name="research_papers"
)

collection.upsert(
    ids=[paper["paperId"] for paper in papers_with_abstracts],
    documents=abstracts,
    embeddings=embeddings,
    metadatas=[
        {
            "title": paper["title"],
            "year": paper["year"] or 0
        }
        for paper in papers_with_abstracts
    ]
)

print("Papers retrieved:", len(papers))
print("Papers with abstracts:", len(papers_with_abstracts))
print("Papers stored:", len(abstracts))