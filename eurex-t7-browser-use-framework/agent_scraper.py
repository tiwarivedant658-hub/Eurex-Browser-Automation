"""
agent_scraper.py
----------------
An AI-powered web scraper that extracts structured data
from a website using natural language instructions.

Usage:
    python agent_scraper.py
"""

import asyncio
import json
from dotenv import load_dotenv
from browser_use import Agent, Browser, ChatGoogle

load_dotenv()

llm = ChatGoogle(model="gemini-3.5-flash-lite")
browser = Browser("chromium", headless=False)


async def scrape_news():
    """Scrape top headlines from a news site."""
    print("📰 Scraping news headlines...")

    agent = Agent(
        task=(
            "Go to https://news.ycombinator.com (Hacker News). "
            "Extract the top 5 story titles, their scores, and their links. "
            "Return the data as a JSON list with keys: title, score, url."
        ),
        llm=llm,
        browser=browser,
        reasoning="low",
    )

    result = await agent.run()
    print("\n📊 Scraped Data:")
    print(result)
    return result


async def scrape_github_trending():
    """Scrape trending GitHub repos."""
    print("🔥 Scraping GitHub trending repos...")

    agent = Agent(
        task=(
            "Go to https://github.com/trending?l=python. "
            "Find the top 5 trending Python repositories. "
            "For each, extract: repo name, description, and star count. "
            "Return as a formatted list."
        ),
        llm=llm,
        browser=browser,
        reasoning="low",
    )

    result = await agent.run()
    print("\n⭐ Trending Repos:")
    print(result)
    return result


async def main():
    print("🤖 browser-use Web Scraper")
    print("=" * 50)

    # Run one scraping task (comment/uncomment as needed)
    await scrape_news()
    # await scrape_github_trending()


if __name__ == "__main__":
    asyncio.run(main())
