
import os
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

client = OpenAI(
    base_url="https://integrate.api.nvidia.com/v1",
    api_key=os.getenv("NVIDIA_API_KEY")
)

# Change this to a model currently available
# in your NVIDIA API Catalog
MODEL = "minimaxai/minimax-m3.1-flash" #"qwen/qwen4-35b-a3b"

print("NVIDIA NIM Chatbot is ready!")
print("Type 'exit' to quit.\n")

while True:
    user_input = input("You: ")

    if user_input.lower() == "exit":
        print("NVIDIA: Goodbye!")
        break

    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "user", "content": user_input}
            ],
            temperature=0.7,
            max_tokens=512
        )

        print(
            "NVIDIA:",
            response.choices[0].message.content,
            "\n"
        )

    except Exception as e:
        print(f"API Error: {e}\n")
