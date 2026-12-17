import torch
from transformers import pipeline


# Load Hugging Face model
model_id = "HuggingFaceTB/SmolLM2-1.7B-Instruct"

chatbot = pipeline(
    "text-generation",
    model=model_id,
    torch_dtype="auto",
    device_map="auto",
)

print("Chatbot is ready! Type 'exit' to quit.\n")

while True:
    user_input = input("You: ")

    if user_input.lower() == "exit":
        print("Chatbot: Goodbye!")
        break

    messages = [{"role": "user", "content": user_input}]

    response = chatbot(
        messages,
        max_new_tokens=256,
        temperature=0.7,
        do_sample=True,
    )

    assistant_response = response[0]["generated_text"][-1]["content"]
    print(f"Chatbot: {assistant_response}\n")
