from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from rag.retriever import get_context

load_dotenv()

user_request = input("Enter your request: ")

context = get_context(user_request)

llm = ChatGoogleGenerativeAI(
    model="gemini-2.5-flash"
)

with open("prompts/yaml_prompt.txt", "r") as file:
    prompt_template = file.read()

prompt = prompt_template.format(
    context=context,
    user_request=user_request
)

response = llm.invoke(prompt)

print(response.content)