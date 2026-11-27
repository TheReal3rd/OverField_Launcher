@echo off
setlocal
REM Build redir_connect.dll for Windows Winsock connect hook.
REM Requires MinGW gcc (preferred) or cl.exe from MSVC Build Tools.

set ROOT=%~dp0..
set SRC=%ROOT%\redir_connect_win.c
set OUTDIR=%ROOT%\tools
set OUT=%OUTDIR%\redir_connect.dll

if "%OF_HTTP_PORT%"=="" set OF_HTTP_PORT=21000
if "%OF_GAME_PORT%"=="" set OF_GAME_PORT=11033
if "%OF_REDIR_HOST%"=="" set OF_REDIR_HOST=127.0.0.1

where gcc >nul 2>&1
if %ERRORLEVEL%==0 (
  echo Building with MinGW gcc -^> %OUT%
  gcc -shared -O2 -DOF_HTTP_PORT=%OF_HTTP_PORT% -DOF_GAME_PORT=%OF_GAME_PORT% -DOF_REDIR_HOST=\"%OF_REDIR_HOST%\" -o "%OUT%" "%SRC%" -lws2_32 -Wl,--enable-stdcall-fix
  if errorlevel 1 exit /b 1
  echo OK: %OUT%
  exit /b 0
)

where cl >nul 2>&1
if %ERRORLEVEL%==0 (
  echo Building with MSVC cl -^> %OUT%
  pushd "%OUTDIR%"
  cl /nologo /O2 /LD /DOF_HTTP_PORT=%OF_HTTP_PORT% /DOF_GAME_PORT=%OF_GAME_PORT% /DOF_REDIR_HOST=\"%OF_REDIR_HOST%\" "%SRC%" /Fe:redir_connect.dll /link ws2_32.lib
  set ERR=%ERRORLEVEL%
  del /q redir_connect_win.obj 2>nul
  popd
  exit /b %ERR%
)

echo ERROR: neither gcc nor cl found in PATH.
echo Install MinGW-w64 or Visual Studio Build Tools, then re-run.
exit /b 1
