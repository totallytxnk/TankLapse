@echo off
echo Building TankLapse.exe ...
python -m PyInstaller --noconfirm --clean ^
  --name TankLapse ^
  --windowed ^
  --onefile ^
  --icon assets\icon.ico ^
  --add-data "assets\icon.png;assets" ^
  --add-data "assets\icon.ico;assets" ^
  --collect-all mss ^
  --collect-all pystray ^
  --hidden-import=mss ^
  --hidden-import=mss.windows ^
  --hidden-import=mss.linux ^
  --hidden-import=mss.darwin ^
  --hidden-import=PIL ^
  --hidden-import=PIL.Image ^
  --hidden-import=pystray ^
  --hidden-import=keyboard ^
  run.py

echo.
echo Done → dist\TankLapse.exe
pause
