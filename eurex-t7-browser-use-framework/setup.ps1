# setup.ps1 — One-click setup for the Autonomous Browser Automation Framework (Windows PowerShell)

Write-Host "Setting up Autonomous Browser Automation Framework (Eurex T7)..." -ForegroundColor Cyan

# Step 1: Create & activate virtual environment
Write-Host "`n[1/5] Preparing virtual environment..." -ForegroundColor Yellow
if (-Not (Test-Path ".venv")) {
    python -m venv .venv
}
.\.venv\Scripts\Activate.ps1

# Step 2: Install Python packages
Write-Host "`n[2/5] Installing Python packages..." -ForegroundColor Yellow
pip install -r requirements.txt

# Step 3: Install Playwright Chromium browser
Write-Host "`n[3/5] Installing Chromium browser..." -ForegroundColor Yellow
python -m playwright install chromium

# Step 4: Ensure runtime directories exist
Write-Host "`n[4/5] Creating runtime directories..." -ForegroundColor Yellow
foreach ($dir in @("reports", "logs", "logs\sessions", "profiles", "workspaces")) {
    if (-Not (Test-Path $dir)) {
        New-Item -ItemType Directory -Path $dir | Out-Null
    }
}

# Step 5: Set up .env
if (-Not (Test-Path ".env")) {
    Write-Host "`n[5/5] Creating .env from template..." -ForegroundColor Yellow
    Copy-Item ".env.example" ".env"
    Write-Host "   .env created. Please open it and add your GOOGLE_API_KEY." -ForegroundColor Green
} else {
    Write-Host "`n[5/5] .env already exists. Skipping." -ForegroundColor Green
}

Write-Host "`nSetup complete!" -ForegroundColor Green
Write-Host "  Interactive NL CLI : python main.py  (or: python run.py)" -ForegroundColor Cyan
Write-Host "  Legacy menu        : python run.py --legacy" -ForegroundColor Cyan
Write-Host "  Run unit tests     : python -m unittest tests.test_safety_guard tests.test_intent_parser tests.test_planner_and_context tests.test_tools_and_verifier -v" -ForegroundColor Cyan
