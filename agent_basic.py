"""
agent_basic.py
--------------
A simple browser-use agent that performs a Google search
and summarizes the top results.

Usage:
    python agent_basic.py
"""

import asyncio
from dotenv import load_dotenv
from browser_use import Agent, Browser, ChatGoogle

# --- Load environment variables from .env ---
load_dotenv()

# --- LLM: Google Gemini (uses GOOGLE_API_KEY from .env) ---
llm = ChatGoogle(model="gemini-3.5-flash-lite")
browser = Browser("chromium", headless=False)


async def main():
    print("🤖 Starting browser-use agent...")
    print("=" * 50)

    agent = Agent(
        task=(
            "Go to google.com, search for 'Python browser automation 2025', "
            "open the first result, and give me a 3-sentence summary of the page."
        ),
        llm=llm,
        browser=browser,
        reasoning="low",
    )

    result = await agent.run()

    print("\n✅ Task Complete!")
    print("=" * 50)
    print(result)


if __name__ == "__main__":
    asyncio.run(main())
