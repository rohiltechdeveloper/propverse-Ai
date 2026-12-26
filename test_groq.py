import os
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

load_dotenv()

api_key = os.getenv("GROQ_API_KEY")
model = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")

if not api_key:
    raise RuntimeError("GROQ_API_KEY is missing from .env")

llm = ChatOpenAI(
    model=model,
    api_key=api_key,
    base_url="https://api.groq.com/openai/v1",
    temperature=0.2,
)

response = llm.invoke(
    "Classify this maintenance complaint in one sentence: "
    "Water is leaking from the bathroom ceiling."
)

print("Groq API connected successfully.")
print("Model:", model)
print("Response:", response.content)