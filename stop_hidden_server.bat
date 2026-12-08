@echo off
chcp 65001 > nul
echo 백그라운드에서 실행 중인 BIM AI 슬랙 및 동기화 서버를 종료합니다...
rem wmic은 최신 Windows에서 빠져 있어 PowerShell로 찾아서 끈다
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*slack_bot.py*' }; if ($p) { $p | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host ('stopped slack_bot.py PID ' + $_.ProcessId) } } else { Write-Host 'slack_bot.py is not running' }"
pause