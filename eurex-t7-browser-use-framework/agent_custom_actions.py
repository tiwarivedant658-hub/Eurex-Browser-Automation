"""
agent_custom_actions.py
-----------------------
Demonstrates how to extend browser-use with custom Python actions
that the AI agent can call during its workflow.

Usage:
    python agent_custom_actions.py
"""

import asyncio
import json
from datetime import datetime
from dotenv import load_dotenv
from browser_use import Agent, Browser, ChatGoogle, Controller
from pydantic import BaseModel

load_dotenv()

llm = ChatGoogle(model="gemini-3.5-flash-lite")
browser = Browser("chromium", headless=False)

# -------------------------------------------------------
# 1. Create a Controller to register custom actions
# -------------------------------------------------------
controller = Controller()

# -------------------------------------------------------
# 2. Define custom actions the agent can call
# -------------------------------------------------------

class SaveDataInput(BaseModel):
    filename: str
    data: str

@controller.action("Save extracted data to a file", param_model=SaveDataInput)
def save_to_file(params: SaveDataInput):
    """Custom action: saves scraped data to a local JSON file."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filepath = f"output_{timestamp}_{params.filename}.txt"
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(params.data)
    print(f"💾 Data saved to: {filepath}")
    return f"Data saved to {filepath}"


class NotifyInput(BaseModel):
    message: str

@controller.action("Print a notification message", param_model=NotifyInput)
def notify(params: NotifyInput):
    """Custom action: prints a highlighted notification."""
    print(f"\n🔔 NOTIFICATION: {params.message}\n")
    return "Notification sent"


# -------------------------------------------------------
# 3. Run the agent with custom actions
# -------------------------------------------------------
async def main():
    print("🤖 browser-use Agent with Custom Actions")
    print("=" * 50)

    agent = Agent(
        task=(
            "Go to https://quotes.toscrape.com. "
            "Find the first 3 quotes on the page along with their authors. "
            "Save the results to a file named 'quotes' using the save action. "
            "Then send a notification that the task is complete."
        ),
        llm=llm,
        browser=browser,
        controller=controller,
        reasoning="low",
    )

    result = await agent.run()
    print("\n✅ Done!")
    print(result)


if __name__ == "__main__":
    asyncio.run(main())
