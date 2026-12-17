
import os
from google import genai

from dotenv import load_dotenv

load_dotenv()

api_key=os.getenv("GEMINI_API_KEY")

client = genai.Client(
    api_key=api_key
)

print("Gemini chatbot ready! Type 'exit' to quit.\n")

while True:
    user_input = input("You: ")

    if user_input.lower() == "exit":
        break

    response = client.models.generate_content(
        model="gemini-3.8-flash",
        contents=user_input
    )

    print("Gemini:", response.text, "\n")
