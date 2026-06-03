# NeuronVault Dev Server Startup Script
# Run from: c:\Users\Anurag shukla\fileorg\nurovault

$rootDir = "c:\Users\Anurag shukla\fileorg\nurovault"

# CRITICAL: Override PYTHONPATH to use THIS project's src, not the old workspace-intel install
$env:PYTHONPATH = "$rootDir\src"

Write-Host "Starting NeuronVault backend..." -ForegroundColor Cyan
Write-Host "PYTHONPATH: $env:PYTHONPATH" -ForegroundColor DarkGray

# Kill any stale Python processes on port 8000
$pid8000 = (netstat -ano | Select-String ":8000.*LISTENING").Matches | ForEach-Object { $_.Value.Trim().Split()[-1] }
if ($pid8000) {
    Write-Host "Killing stale process on port 8000 (PID: $pid8000)" -ForegroundColor Yellow
    Stop-Process -Id $pid8000 -Force -ErrorAction SilentlyContinue
    Start-Sleep 1
}

# Start backend
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$rootDir'; `$env:PYTHONPATH='$rootDir\src'; python -m uvicorn neuronvault.main:app --host 127.0.0.1 --port 8000 --reload" -WindowStyle Normal

Start-Sleep 3

# Start frontend
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$rootDir\ui'; npm run dev" -WindowStyle Normal

Write-Host ""
Write-Host "Servers starting..." -ForegroundColor Green
Write-Host "  Backend:  http://127.0.0.1:8000" -ForegroundColor Green
Write-Host "  Frontend: http://localhost:5173" -ForegroundColor Green
Write-Host "  API Docs: http://127.0.0.1:8000/docs" -ForegroundColor Green
