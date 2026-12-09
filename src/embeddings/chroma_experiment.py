# This experiment creates three sentence embeddings, stores them with metadata in ChromaDB, then searches the collection using a new query to retrieve the most semantically similar sentences.
import chromadb
from sentence_transformers import SentenceTransformer

model = SentenceTransformer("all-MiniLM-L6-v2")

sentences = [
    "Federated learning keeps training data decentralized.",
    "Neural networks can learn complex patterns from data.",
    "Football teams compete against each other on a field."
]

model_embeddings = model.encode(sentences).tolist()

client = chromadb.PersistentClient(path="data/chroma")
collection = client.get_or_create_collection(name="research_documents")

collection.upsert(
    ids=["doc1", "doc2", "doc3"],
    documents=sentences,
    embeddings=model_embeddings,
    metadatas=[
        {"topic": "federated learning"},
        {"topic": "machine learning"},
        {"topic": "sports"}
    ]
)

query = "How can machine learning work while keeping data distributed?"
query_embedding = model.encode([query]).tolist()

results = collection.query(
    query_embeddings=query_embedding,
    n_results=3
)

print("Query:", query)
print("\nRetrieved documents:")

for document, distance, metadata in zip(
    results["documents"][0],
    results["distances"][0],
    results["metadatas"][0]
):
    print("\nDocument:", document)
    print("Distance:", distance)
    print("Metadata:", metadata)

stored = collection.get()

print("\nStored IDs:", stored["ids"])
print("Stored documents:", stored["documents"])