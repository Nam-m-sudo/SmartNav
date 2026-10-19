@echo off
REM Gives the server a public https address (for mobile data / outdoor use).
REM Start start_server.bat FIRST, then this. Needs cloudflared installed once:
REM     winget install --id Cloudflare.cloudflared
REM Look for the line ending in .trycloudflare.com and open that on the phone.
REM 127.0.0.1 (not "localhost"): Windows tries IPv6 ::1 first, and the server listens on IPv4
REM --protocol http2: steadier than the default (QUIC/UDP) on mobile data and home routers
cloudflared tunnel --protocol http2 --url https://127.0.0.1:5000 --no-tls-verify
pause
