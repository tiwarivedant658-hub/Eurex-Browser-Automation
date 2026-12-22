"""
agent_form.py
-------------
An AI agent that fills and submits web forms automatically.
Demonstrates login flow and form interaction.

Usage:
    python agent_form.py
"""

import asyncio
from dotenv import load_dotenv
from browser_use import Agent, Browser, ChatGoogle

load_dotenv()

llm = ChatGoogle(model="gemini-3.5-flash-lite")
browser = Browser("chromium", headless=False)


async def fill_contact_form():
    """Fill a sample contact form on a demo website."""
    print("📝 Filling contact form...")

    agent = Agent(
        task=(
            "Go to https://demoqa.com/automation-practice-form. "
            "Fill in the following fields: "
            "First Name: John, Last Name: Doe, Email: john.doe@example.com, "
            "Gender: Male, Mobile: 9876543210, "
            "Select Subject: Maths, "
            "Current Address: 123 Main Street, New York. "
            "Then take a screenshot before submitting. "
            "Do NOT actually submit the form."
        ),
        llm=llm,
        browser=browser,
        reasoning="low",
    )

    result = await agent.run()
    print("\n✅ Form filled!")
    print(result)


async def demo_login():
    """Demonstrate a login flow on a test site."""
    print("🔐 Demonstrating login flow...")

    agent = Agent(
        task=(
            "Go to https://the-internet.herokuapp.com/login. "
            "Enter username 'tomsmith' and password 'SuperSecretPassword!'. "
            "Click the login button. "
            "Tell me what message appears after login."
        ),
        llm=llm,
        browser=browser,
        reasoning="low",
    )

    result = await agent.run()
    print("\n✅ Login Result:")
    print(result)


async def main():
    print("🤖 browser-use Form Automation")
    print("=" * 50)

    # Pick a task to run
    await demo_login()
    # await fill_contact_form()


if __name__ == "__main__":
    asyncio.run(main())
