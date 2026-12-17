
import os
from groq import Groq

from dotenv import load_dotenv

load_dotenv()

api_key=os.getenv("GROQ_API_KEY")

client = Groq(
    api_key=api_key
)

print("Groq chatbot ready! Type 'exit' to quit.\n")

while True:
    user_input = input("You: ")

    if user_input.lower() == "exit":
        break

    response = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[
            {"role": "user", "content": user_input}
        ],
        temperature=0.7,
        max_tokens=512
    )

    print("Groq:", response.choices[0].message.content, "\n")
