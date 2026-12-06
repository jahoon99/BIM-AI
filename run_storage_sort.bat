@echo off
chcp 65001 > nul
cd /d "%~dp0"
echo ==================================================================
echo [00_storage 정리] 분류안 만들기 -^> 승인 -^> 이동 -^> BF 파일 분석 ^& 동기화
echo ==================================================================
echo.
echo [1/3] 00_storage 분석 중 (파일은 아직 옮기지 않습니다)...
python data_pipeline\storage_sorter.py plan --open
if errorlevel 1 goto :fail
echo.
echo [2/3] 엑셀로 열린 분류안을 확인하세요.
echo       - '실행' 칸: Y 는 처리, N 은 건너뜀 (노란 행은 확인필요, 기본 N)
echo       - '대상폴더' 칸을 고치면 그 폴더로 옮깁니다
echo       - 고쳤으면 저장하고 엑셀을 닫은 뒤 아무 키나 누르세요. 취소하려면 이 창을 닫으세요.
pause
echo.
echo [3/3] 승인한 분류안대로 이동 후 동기화...
python data_pipeline\storage_sorter.py apply latest
if errorlevel 1 goto :fail
echo.
echo 완료했습니다.
pause
exit /b 0
:fail
echo.
echo 중단했습니다. 위 메시지를 확인하세요.
pause
exit /b 1
