# llm.py - LLM configuration for Groq API

import os
from dotenv import load_dotenv
from langchain_groq import ChatGroq

# Load environment variables from .env file
load_dotenv()

# Get Groq API key from environment
GROQ_API_KEY = os.getenv("GROQ_API_KEY")

if not GROQ_API_KEY:
    raise ValueError(
        "GROQ_API_KEY not found in environment variables. "
        "Please set it in your .env file: GROQ_API_KEY=your_key_here"
    )


def get_llm():
    """
    Initialize and return a ChatGroq LLM instance.
    
    Uses Mixtral 8x7B (120B equivalent in reasoning power) model with:
    - Temperature: 0 (deterministic output for consistent behavior)
    - Max tokens: 2048 (sufficient for tool calling and responses)
    - Timeout: 30 seconds
    
    Returns:
        ChatGroq: Configured language model instance
    """
    llm = ChatGroq(
        model="openai/gpt-oss-120b",
        temperature=0.5,
        # max_tokens=2048,
        timeout=30,
        api_key=GROQ_API_KEY,
    )
    return llm