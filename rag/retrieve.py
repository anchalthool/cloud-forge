from dotenv import load_dotenv
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_chroma import Chroma


load_dotenv()

embeddings = GoogleGenerativeAIEmbeddings(
    model="models/gemini-embedding-001"
)

db = Chroma(
    persist_directory="chroma_db",
    embedding_function=embeddings
)

query = "Create a secure S3 bucket"

results = db.similarity_search(query, k=2)

for i, doc in enumerate(results, start=1):
    print("\n--- RESULT", i + 1, "---")
    print(f"\nResult {i}:")
    print(doc.page_content)