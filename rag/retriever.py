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

def get_context(user_request):

    docs = db.similarity_search(
        user_request,
        k=2
    )

    context = "\n\n".join(
        [doc.page_content for doc in docs]
    )

    return context