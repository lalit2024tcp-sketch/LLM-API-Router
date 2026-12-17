
import os
from mistralai.client import Mistral

from dotenv import load_dotenv

load_dotenv()

api_key=os.getenv("MISTRAL_API_KEY")

client = Mistral(
    api_key=api_key
)

print("Mistral chatbot ready! Type 'exit' to quit.\n")

while True:
    user_input = input("You: ")

    if user_input.lower() == "exit":
        break

    response = client.chat.complete(
        model="mistral-small-latest",
        messages=[
            {"role": "user", "content": user_input}
        ],
        temperature=0.7,
        max_tokens=512
    )

    print("Mistral:", response.choices[0].message.content, "\n")
