# Start DejaVu On-Call locally: .\run.ps1
Set-Location $PSScriptRoot
if (-not (Test-Path .env)) {
    Copy-Item .env.example .env
    Write-Host "Created .env - add HINDSIGHT_API_KEY and GROQ_API_KEY, then run again." -ForegroundColor Yellow
    exit 1
}
python -m uvicorn dejavu.main:app --reload --port 8000
