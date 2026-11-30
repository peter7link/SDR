@echo off
setlocal
call "C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat"
if errorlevel 1 exit /b 1
if not exist "E:\SDR\bin" mkdir "E:\SDR\bin"
cl.exe /nologo /O2 /MD /LD /Dmirisdr_EXPORTS ^
  /I"E:\SDR\libmirisdr-6\include" ^
  /I"E:\SDR\libusb\include" ^
  "E:\SDR\libmirisdr-6\src\libmirisdr.c" ^
  /Fo:"E:\SDR\bin\libmirisdr.obj" ^
  /Fe:"E:\SDR\bin\mirisdr.dll" ^
  /link "E:\SDR\libusb\VS2022\MS64\dll\libusb-1.0.lib"
if errorlevel 1 exit /b 1
copy /Y "E:\SDR\libusb\VS2022\MS64\dll\libusb-1.0.dll" "E:\SDR\bin\libusb-1.0.dll" >nul
echo Built E:\SDR\bin\mirisdr.dll successfully!
