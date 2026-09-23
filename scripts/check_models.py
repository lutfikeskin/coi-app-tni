import os
import sys

import google.generativeai as genai


def get_key():
    return os.getenv("GEMINI_API_KEY", "")


api_key = get_key()
if not api_key:
    print("No API Key found.")
    sys.exit()

print(f"--- Diagnosing API Key: {api_key[:8]}... ---")
genai.configure(api_key=api_key)

try:
    print("Listing available models...")
    models = genai.list_models()
    count = 0
    for m in models:
        if "generateContent" in m.supported_generation_methods:
            print(f"  - {m.name} ({m.display_name})")
            count += 1

    if count == 0:
        print("No models found with 'generateContent' support.")
except Exception as e:
    print(f"Error: {e}")
