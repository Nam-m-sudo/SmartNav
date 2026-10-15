@echo off
REM Gives the server a public https address (for mobile data / outdoor use).
REM Start start_server.bat FIRST, then this. Needs cloudflared installed once:
REM     winget install --id Cloudflare.cloudflared
REM Look for the line ending in .trycloudflare.com and open that on the phone.
cloudflared tunnel --url https://localhost:5000 --no-tls-verify
pause
