"""
agent_multi_tab.py
------------------
An agent that works across multiple browser tabs to
compare data from different sources.

Usage:
    python agent_multi_tab.py
"""

import asyncio
from dotenv import load_dotenv
from browser_use import Agent, Browser, ChatGoogle

load_dotenv()

llm = ChatGoogle(model="gemini-3.5-flash-lite")
browser = Browser("chromium", headless=False)


async def compare_prices():
    """Compare product info from two different sites."""
    print("🛒 Comparing data across multiple tabs...")

    agent = Agent(
        task=(
            "Open two tabs: "
            "Tab 1: Go to https://books.toscrape.com and find the price of the first book. "
            "Tab 2: Go to https://quotes.toscrape.com and get the first quote. "
            "Return both results in a structured format."
        ),
        llm=llm,
        browser=browser,
        reasoning="low",
    )

    result = await agent.run()
    print("\n📊 Multi-tab Result:")
    print(result)


async def research_task():
    """Research a topic across multiple sources."""
    print("🔍 Researching across multiple sources...")

    agent = Agent(
        task=(
            "1. Go to https://en.wikipedia.org/wiki/Python_(programming_language) "
            "and get the first paragraph summary. "
            "2. Then open a new tab, go to https://pypi.org/project/browser-use/ "
            "and get the description of browser-use. "
            "Combine both into a short comparison report."
        ),
        llm=llm,
        browser=browser,
        reasoning="low",
    )

    result = await agent.run()
    print("\n📋 Research Report:")
    print(result)


async def main():
    print("🤖 browser-use Multi-Tab Agent")
    print("=" * 50)

    await research_task()
    # await compare_prices()


if __name__ == "__main__":
    asyncio.run(main())
