# This experiment shows the difference between token-level representations and the final sentence embedding produced by our Sentence Transformer model.
from sentence_transformers import SentenceTransformer

model = SentenceTransformer("all-MiniLM-L6-v2")

sentence = "Federated learning keeps data local."

tokenized = model.tokenize([sentence])

print("Input token IDs shape:", tokenized["input_ids"].shape)

embeddings = model.encode([sentence])

print("Sentence embedding shape:", embeddings.shape)